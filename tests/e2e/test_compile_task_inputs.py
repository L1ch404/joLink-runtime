"""Real MCP: inputs attached to an execution/task, not to the project's default roots."""

import json
import os
import shutil
import subprocess
from urllib.request import ProxyHandler, build_opener

import anyio
import pytest

from java_support import call_workflow, open_mcp_session, reserve_local_port
from test_build_configuration_mcp import project_fixture
from test_java_compile import environment


@pytest.mark.mcp_java_e2e
def test_partitioned_base_and_modular_release_have_distinct_compiler_and_runner_views(tmp_path):
    env = environment(tmp_path)
    root, _, pom, app, _ = project_fixture(tmp_path, "maven", False)
    pom.write_text(pom.read_text().replace("3.13.0</version></plugin>", """3.13.0</version><executions>
<execution><id>default-compile</id><configuration>
<includes><include>**/Api.java</include></includes></configuration></execution>
<execution><id>base</id><phase>compile</phase><goals><goal>compile</goal></goals>
<configuration><release>8</release><excludes><exclude>**/Api.java</exclude></excludes></configuration></execution>
<execution><id>extra</id><phase>compile</phase><goals><goal>compile</goal></goals>
<configuration><release>11</release><multiReleaseOutput>true</multiReleaseOutput>
<compileSourceRoots><root>${project.basedir}/java11</root></compileSourceRoots>
</configuration></execution></executions></plugin>""").replace("3.2.5</version><configuration>",
"""3.2.5</version><configuration><useModulePath>false</useModulePath>
<additionalClasspathElements>
<additionalClasspathElement>${project.build.outputDirectory}/META-INF/versions/11</additionalClasspathElement>
</additionalClasspathElements>"""))
    api = app.with_name("Api.java")
    api.write_text('package example; public class Api { public static String text(){ return "A"; } }')
    app.write_text(app.read_text().replace("Character.toString((char)s.read())", "Api.text()"))
    layer = root / "java11" / "other" / "Layer.java"
    layer.parent.mkdir(parents=True)
    descriptor = root / "java11/module-info.java"
    good = "module layered { exports example; requires java.net.http; }"
    descriptor.write_text(good)
    layer.write_text("""package other;
public class Layer {
 public static String text() throws Exception {
   java.net.http.HttpClient.class.getName();
   return example.App.value() + " upper ".strip();
 }
}""")
    test = root / "src/test/java/example/ReadyTest.java"
    test.write_text(test.read_text().replace('App.value()', 'Class.forName("other.Layer").getMethod("text").invoke(null)')
                    .replace('System.getProperty("expected")', 'Api.text()+"upper"'))
    native = tmp_path / "native"
    shutil.copytree(root, native)
    subprocess.run(["mvn.cmd" if os.name == "nt" else "mvn", "-B", "-ntp", "test"],
                   cwd=native, env=env, check=True)
    params = {"project_path": str(root)}

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as log:
            async with open_mcp_session(log, environment=env) as session:
                async def tests():
                    r = await call_workflow(session, "java_run_tests", dict(params, tests=["example.ReadyTest"]))
                    assert r.get("passed") and r["environment"]["backend"] == "jdt", r
                await tests()
                api.write_text(api.read_text().replace('"A"', '"B"'))
                await tests()
                descriptor.write_text("module layered { exports example; }")
                failed = await call_workflow(session, "java_compile", params)
                assert not failed["ok"] and "java.net.http" in str(failed), failed
                descriptor.write_text(good)
                await tests()
    anyio.run(scenario)


@pytest.mark.mcp_java_e2e
@pytest.mark.parametrize("system", ["maven", "gradle"])
def test_extra_compiler_tree_survives_reopen_and_removal(tmp_path, system):
    env = environment(tmp_path)
    root, _, config, source, port = project_fixture(tmp_path, system, False)
    if system == "maven":
        config.write_text(config.read_text().replace("3.13.0</version></plugin>", """3.13.0</version>
<executions><execution><id>default-compile</id><configuration><release>8</release></configuration></execution>
<execution><id>extra</id><phase>compile</phase><goals><goal>compile</goal></goals>
<configuration><source>11</source><target>11</target>
<compilerArgs><arg>--add-modules=java.sql</arg></compilerArgs><compileSourceRoots>
<compileSourceRoot>${project.basedir}/additional</compileSourceRoot></compileSourceRoots>
<includes><include>**/Extra.java</include></includes></configuration>
</execution></executions></plugin>"""))
    else:
        config.write_text(config.read_text() + """
compileJava.source(fileTree('additional') { include '**/Extra.java' })
compileJava.options.compilerArgs.add('-XDenableSunApiLintControl')
""")
    extra = root / "additional/example/Extra.java"
    extra.parent.mkdir(parents=True)
    source.write_text(source.read_text().replace(
        'try(java.io.InputStream s=App.class.getResourceAsStream("/value.txt")){return Character.toString((char)s.read());}',
        '''try {return (String)Class.forName("example.Extra").getMethod("value").invoke(null);}
  catch(ClassNotFoundException missing) {return "absent";}'''))
    expected = root / "expected.txt"
    expected.write_text("absent")
    test = root / "src/test/java/example/ReadyTest.java"
    test.write_text(test.read_text().replace('System.getProperty("expected")',
        'new String(java.nio.file.Files.readAllBytes(java.nio.file.Paths.get("expected.txt")), "UTF-8")'))
    params = {"project_path": str(root)}
    selected = dict(params, tests=["example.ReadyTest"])
    transcript = tmp_path / "calls.jsonl"

    def observed():
        with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{port}/", timeout=5) as response:
            return response.read().decode()

    async def scenario():
        async def call(tool, **changes):
            args = selected if tool == "java_run_tests" else params if tool in ("java_start_app", "java_compile") else {}
            result = await call_workflow(session, tool, dict(args, **changes), transcript)
            assert result.get("ok"), result
            return result

        with (tmp_path / "mcp.log").open("w") as log:
            async with open_mcp_session(log, environment=env) as session:
                first = await call("java_compile")
                assert first["environment"]["backend"] == system + "_native", first
                assert (await call("java_run_tests"))["passed"]

            # The additional tree had no matching files when we stored the model.
            async with open_mcp_session(log, environment=env) as session:
                extra.with_name("Ignored.java").write_text("not Java")
                warm = await call("java_compile", scope="test")
                assert warm.get("compiled") == 0 and warm["environment"]["probe_cache_reused"], warm
                try:
                    started = await call("java_start_app", launch_name="Preparation", ready_port=port,
                                         launch_options={"jdwp_port": reserve_local_port()})
                    assert started["startup_state"] == "ready" and observed() == "absent"
                    previous = "absent"
                    for value in ("added", "changed", "absent"):
                        if value == "absent":
                            extra.unlink()
                        else:
                            extra.write_text('package example; public class Extra { public static class Nested {} '
                                             'public static String value(){return "' + value + '";} }')
                        expected.write_text(value)
                        built = await call("java_compile", scope="test")
                        assert built["status"] == "compiled" and built["environment"]["probe_cache_reused"], built
                        verified = await call("java_run_tests")
                        assert verified["passed"] and verified["compiled"] == 0 and observed() == previous
                        update = await call("java_apply_changes")
                        assert update["applied"] and observed() == value, update
                        previous = value
                    restarted = await call("java_restart_app")
                    assert restarted["pid"] != update["pid"] and observed() == "absent"
                finally:
                    await call("java_stop_app")

            async with open_mcp_session(log, environment=env) as session:
                warm = await call("java_run_tests")
                assert warm["passed"] and warm["compiled"] == 0 and warm["environment"]["probe_cache_reused"]
                try:
                    reopened = await call("java_start_app", launch_name="Preparation", ready_port=port,
                                          launch_options={"jdwp_port": reserve_local_port()})
                    assert reopened["environment"]["probe_cache_reused"] and observed() == "absent", reopened
                finally:
                    await call("java_stop_app")
        world, = (tmp_path / "cache").glob("jolink-runtime/fast-test/*/build-world.json")
        module, = json.loads(world.read_text())["world"]["modules"]
        tasks = module["compile_tasks"]
        if system == "maven":
            launch, = (tmp_path / "cache").glob("jolink-runtime/project-launch/*/build-world.json")
            app, = json.loads(launch.read_text())["jdt_plan"]["modules"]
            for entries in (tasks, app["compile_tasks"]):
                original, layer = [t for t in entries if t["scope"] == "main"]
                assert original["declared_release"] == 8 and not original["add_modules"]
                assert layer["id"] == "extra" and layer["source_roots"] == [str(extra.parents[1])]
                assert (layer["source_level"], layer["target_level"], layer["declared_release"]) == (11, 11, None)
                assert layer["add_modules"] == ["java.sql"]
        else:
            main, = [t for t in tasks if t["scope"] == "main"]
            assert main["unmapped_arguments"]
            assert any(t["directory"] == str(extra.parents[1]) for t in main["extra_trees"])

    anyio.run(scenario)


def _native_test_task(config, system):
    if system == "maven":
        config.write_text(config.read_text().replace("3.13.0</version></plugin>", """3.13.0</version>
<executions><execution><id>default-testCompile</id><configuration><testRelease>8</testRelease></configuration></execution>
<execution><id>other-tests</id><phase>test-compile</phase><goals><goal>testCompile</goal></goals>
<configuration><testSource>11</testSource><testTarget>11</testTarget><compileSourceRoots>
<compileSourceRoot>${project.basedir}/additional</compileSourceRoot></compileSourceRoots>
<testIncludes><testInclude>**/Aux.java</testInclude></testIncludes></configuration>
</execution></executions></plugin>"""))
    else:
        config.write_text(config.read_text() + """
compileTestJava.source(fileTree('additional') { include '**/Aux.java' })
compileTestJava.options.compilerArgs.add('-XDenableSunApiLintControl')
""")


@pytest.mark.mcp_java_e2e
@pytest.mark.parametrize("system", ["maven", "gradle"])
@pytest.mark.parametrize("cross_entry", [True, False])
def test_native_test_keeps_live_main_and_both_disk_baselines(tmp_path, system, cross_entry):
    env = environment(tmp_path)
    root, app, config, source, port = project_fixture(tmp_path, system, cross_entry)
    if cross_entry and system == "gradle":
        (root / "settings.gradle").write_text("rootProject.name='configuration'\ninclude 'app'\n")
        config = config.rename(app / "build.gradle")
    _native_test_task(config, system)
    aux = app / "additional/example/Aux.java"
    aux.parent.mkdir(parents=True)
    aux.write_text("package example; public class Aux {}")
    test = app / "src/test/java/example/ReadyTest.java"
    test.write_text(test.read_text().replace('System.getProperty("expected")', '"B"'))

    expected = b"C" if cross_entry else b"B"

    def observed():
        with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{port}", timeout=5) as reply:
            return reply.read()

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as log:
            for reopen in (False, True):
                async with open_mcp_session(log, environment=env) as session:
                    async def call(tool, **kw):
                        entry = app if tool in ("java_compile", "java_run_tests") else root
                        return await call_workflow(session, tool, dict(project_path=str(entry), **kw))

                    try:
                        start = await call("java_start_app", main_class="example.App", ready_port=port,
                                           launch_options={"jdwp_port": reserve_local_port()})
                        assert start["ok"] and observed() == (expected if reopen else b"A"), start
                        if not reopen:
                            source.write_text(source.read_text().replace("(char)s.read()", "(char)(s.read()+1)"))
                        result = await call("java_run_tests", tests=["example.ReadyTest"])
                        assert result.get("passed") and result["environment"]["backend"] == system + "_native", result
                        if reopen:
                            assert result.get("compiled") == 0, result
                        assert observed() == (expected if reopen else b"A")
                        if cross_entry and not reopen:
                            source.write_text(source.read_text().replace("s.read()+1", "s.read()+2"))
                            compiled = await call("java_compile")
                            assert compiled["environment"]["backend"] == "jdt" and compiled["compiled"] == 1, compiled
                        update = await call("java_apply_changes")
                        if cross_entry:
                            assert update["compiled"] == 0, update
                        assert update["pid"] == start["pid"] and observed() == expected, update
                        main = await call("java_compile")
                        assert main["environment"]["backend"] == "jdt" and main["compiled"] == 0, main
                        restart = await call("java_restart_app")
                        assert restart["pid"] != start["pid"] and observed() == expected, restart
                        if cross_entry and not reopen:
                            test.write_text(test.read_text().replace('"B"', '"C"'))
                            assert (await call("java_run_tests", tests=["example.ReadyTest"]))["passed"]
                    finally:
                        await call("java_stop_app")
    anyio.run(scenario)


@pytest.mark.mcp_java_e2e
@pytest.mark.parametrize("system", ["maven", "gradle"])
def test_test_task_tree_does_not_dirty_main(tmp_path, system):
    env = environment(tmp_path)
    root, _, config, _, _ = project_fixture(tmp_path, system, False)
    _native_test_task(config, system)
    aux = root / "additional/example/Aux.java"
    aux.parent.mkdir(parents=True)
    args = {"project_path": str(root)}
    both = dict(args, scope="test")

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as log:
            async with open_mcp_session(log, environment=env) as session:
                result = await call_workflow(session, "java_compile", both)
                assert result["ok"] and result["environment"]["backend"] == system + "_native", result
            aux.write_text("not valid Java")
            async with open_mcp_session(log, environment=env) as session:
                main = await call_workflow(session, "java_compile", args)
                assert main["ok"] and main.get("compiled") == 0, main
                failed = await call_workflow(session, "java_compile", both)
                assert not failed["ok"] and "Aux.java" in str(failed), failed
                aux.write_text("package example; public class Aux {}")
                passed = await call_workflow(session, "java_run_tests", dict(args, tests=["example.ReadyTest"]))
                assert passed["passed"], passed
                assert list((tmp_path / "cache").rglob("Aux.class"))
                if system == "maven":
                    world, = (tmp_path / "cache").glob("jolink-runtime/fast-test/*/build-world.json")
                    module, = json.loads(world.read_text())["world"]["modules"]
                    first, second = [t for t in module["compile_tasks"] if t["scope"] == "test"]
                    assert first["declared_release"] == 8 and second["declared_release"] is None
                    assert second["source_level"] == second["target_level"] == 11
    anyio.run(scenario)


@pytest.mark.mcp_java_e2e
def test_maven_multirelease_keeps_versions_separate_when_editing_same_binary_name(tmp_path):
    env = environment(tmp_path)
    root, _, config, app, port = project_fixture(tmp_path, "maven", False)
    config.write_text(config.read_text().replace("3.13.0</version></plugin>", """3.13.0</version>
<configuration><useIncrementalCompilation>false</useIncrementalCompilation></configuration>
<executions><execution><id>versioned</id><phase>compile</phase><goals><goal>compile</goal></goals>
<configuration><release>11</release><multiReleaseOutput>true</multiReleaseOutput>
<compileSourceRoots><root>${project.basedir}/alternate</root></compileSourceRoots>
</configuration></execution></executions></plugin>"""))
    source = "package example; public class Mode { public String text() { return \"BASE\"; } }"
    (root / "src/main/java/example/Mode.java").write_text(source)
    overlay = root / "alternate/example/Mode.java"
    overlay.parent.mkdir(parents=True)
    overlay.write_text(source.replace("BASE", "OVERLAY"))
    app.write_text(app.read_text().replace("return Character.toString((char)s.read());", """
       java.net.URL layer = App.class.getResource("/META-INF/versions/11/example/Mode.class");
       String content = layer == null ? "" : new String(java.nio.file.Files.readAllBytes(
           java.nio.file.Paths.get(layer.toURI())), "ISO-8859-1");
       return new Mode().text()+":"+(layer == null ? "absent" : content.contains("EDITED") ? "new" : "old");"""))
    test = root / "src/test/java/example/ReadyTest.java"
    test.write_text(test.read_text().replace('System.getProperty("expected")', '"BASE:new"'))
    args = {"project_path": str(root)}

    def observed():
        with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{port}/", timeout=5) as response:
            return response.read().decode()

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as log:
            async with open_mcp_session(log, environment=env) as s:
                first = await call_workflow(s, "java_compile", args)
                assert first["ok"] and first["environment"]["backend"] == "jdt", first
                layer, = (tmp_path / "cache").rglob("bin/META-INF/versions/11/example/Mode.class")
                output = layer.parents[4]
                base = output / "example/Mode.class"
                original = base.read_bytes()
                assert b"BASE" in original and int.from_bytes(original[6:8], "big") == 52
                assert b"OVERLAY" in layer.read_bytes()
            async with open_mcp_session(log, environment=env) as s:
                try:
                    start = await call_workflow(s, "java_start_app", dict(args, main_class="example.App",
                                                ready_port=port, launch_options={"jdwp_port": reserve_local_port()}))
                    assert start.get("startup_state") == "ready" and observed() == "BASE:old", start
                    overlay.write_text(source.replace("BASE", "EDITED"))
                    result = await call_workflow(s, "java_run_tests", dict(args, tests=["example.ReadyTest"]))
                    assert result.get("passed") and result["environment"]["backend"] == "jdt", result
                    assert observed() == "BASE:old"
                    for tool in ("java_apply_changes", "java_restart_app"):
                        changed = await call_workflow(s, tool, {})
                        assert changed.get("ok") and changed["compiled"] == 0, changed
                        assert observed() == "BASE:new"
                finally:
                    await call_workflow(s, "java_stop_app", {})
            async with open_mcp_session(log, environment=env) as s:
                edited = await call_workflow(s, "java_compile", args)
                assert edited["ok"] and edited["environment"]["probe_cache_reused"], edited
                assert edited["compiled"] == 0
                assert b"EDITED" in layer.read_bytes() and int.from_bytes(layer.read_bytes()[6:8], "big") == 55
                overlay.unlink()
                deleted = await call_workflow(s, "java_compile", args)
                assert deleted["ok"] and not layer.exists() and base.read_bytes() == original, deleted
                overlay.write_text(source.replace("BASE", "RESTORED"))
                added = await call_workflow(s, "java_compile", args)
                assert added["compiled"] == 1 and b"RESTORED" in layer.read_bytes() and base.read_bytes() == original
                assert (await call_workflow(s, "java_compile", args))["compiled"] == 0
    anyio.run(scenario)
