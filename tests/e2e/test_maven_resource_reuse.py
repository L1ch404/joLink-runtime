"""Unchanged native resource preparation must not invalidate another consumer."""

from java_support import fixture_call
import json
import os

import anyio
import pytest
from java_support import (
    open_mcp_session,
    require_real_mcp_java_e2e,
    reserve_local_port,
    temporary_stderr,
)
from test_build_configuration_mcp import project_fixture
from test_fast_test_environment_resources import finished
from test_review_model_cache import response


@pytest.mark.mcp_java_e2e
@pytest.mark.parametrize("multi,first,overlap", [
    (False, "test", False), (True, "test", False),
    (False, "launch", False), (True, "launch", False),
    pytest.param(False, "test", True, id="ordered-overwrite"),
])
def test_launch_and_test_preserve_unchanged_resource_outputs(tmp_path, multi, first, overlap):
    require_real_mcp_java_e2e()
    root, app, _, _, port = project_fixture(tmp_path, "maven", multi)
    resource_cache = tmp_path / "prepared resources"
    env = {**os.environ, "MAVEN_ARGS": "--offline", "XDG_CACHE_HOME": str(tmp_path / "cache"),
           "JAVA_TOOL_OPTIONS": f'-Djolink.probe.resourceCache="{resource_cache.as_posix()}"'}
    if os.name == "nt":
        env["LOCALAPPDATA"] = str(tmp_path / "cache")
    oracle = app / "expected.txt"
    oracle.write_text("A")
    if overlap:
        oracle.write_text("B")
        extra = app / "override"
        extra.mkdir()
        (extra / "value.txt").write_text("B")
        pom = app / "pom.xml"
        pom.write_text(pom.read_text().replace("<plugins>", '''<plugins>
<plugin><artifactId>maven-resources-plugin</artifactId><version>3.3.1</version><executions><execution>
<id>override</id><phase>process-resources</phase><goals><goal>copy-resources</goal></goals><configuration>
<outputDirectory>${project.build.outputDirectory}</outputDirectory><overwrite>true</overwrite>
<resources><resource><directory>override</directory></resource></resources>
</configuration></execution></executions></plugin>'''))
    test = app / "src/test/java/example/ReadyTest.java"
    test.write_text('''package example; public class ReadyTest {
 @org.junit.Test public void resource() throws Exception {
  String expected=new String(java.nio.file.Files.readAllBytes(java.nio.file.Paths.get(ORACLE)),"UTF-8");
  org.junit.Assert.assertEquals(expected,App.value());
  org.junit.Assert.assertEquals(expected,new String(java.nio.file.Files.readAllBytes(java.nio.file.Paths.get(NATIVE)),"UTF-8"));
 }
}'''.replace("ORACLE", json.dumps(oracle.as_posix())).replace("NATIVE", json.dumps((app / "target/classes/value.txt").as_posix())))
    # Include binary and legitimately named .class resources as well.
    binary = app / "resourcesA/payload.bin"
    binary.write_bytes(bytes(range(256)) * 65 + b"tail")
    (app / "resourcesA/empty.dat").touch()
    (app / "resourcesA/data.class").write_bytes(b"resource, not compiled Java")

    def outputs():
        files = list(resource_cache.rglob("value.txt")) + list(resource_cache.rglob("payload.bin"))
        files += list(resource_cache.rglob("data.class"))
        files += list(resource_cache.rglob("empty.dat"))
        files += list((app / "target/classes").glob("*"))
        return {str(p): (p.read_bytes(), p.stat().st_mtime_ns) for p in files if p.is_file()}

    async def scenario():
        baseline = None
        for cycle in range(2):
            with temporary_stderr() as log:
                async with open_mcp_session(log, environment=env) as session:
                    async def call(tool, **args):
                        return dict((await fixture_call(session, tool, args)).structuredContent)

                    async def launch():
                        value = await call("app", action="launch", project_path=str(root),
                                           main_class="example.App", ready_port=port, jdwp_port=reserve_local_port())
                        with anyio.fail_after(120):
                            while value.get("launch_phase") not in {"runtime_active", "failed"} and value.get("ok", True):
                                await anyio.sleep(.2)
                                value = (await call("java_status", action="status", details=True))["app"]
                        assert value.get("startup_state") == "ready", json.dumps(value)
                        assert response(port) == oracle.read_text()
                        return value

                    try:
                        if first == "test":
                            await finished(session, root)
                        else:
                            await launch()
                        before = outputs()
                        assert before
                        if cycle:
                            assert before == baseline, "Reopening must not rewrite resources"
                        if first == "test":
                            await launch()
                        else:
                            await finished(session, root)
                        after = outputs()
                        assert after == before, "A cold second consumer changed identical resource files"
                        for _ in range(3):
                            warm = await finished(session, root)
                            assert "bootstrap" not in warm.get("timing_ms", {}) and warm["compiled"] == 0, warm
                            await call("app", action="stop")
                            assert (await launch()).get("environment",{}).get("probe_cache_reused") is True
                            assert outputs() == before
                        if not cycle:
                            # Source timestamp changes legitimately cause preparation,
                            # but identical outputs must keep their own timestamps.
                            binary.write_bytes(binary.read_bytes())
                            await finished(session, root)
                            await call("app", action="stop")
                            await launch()
                            assert outputs() == before
                            # Real content change, including same-size replacement,
                            # must still reach native output and the running program.
                            (app / "resourcesA/value.txt").write_text("B")
                            binary.write_bytes(binary.read_bytes()[:-1] + b"!")
                            oracle.write_text("B")
                            await finished(session, root)
                            await call("app", action="stop")
                            await launch()
                            assert response(port) == "B"
                            changed = outputs()
                            for path, old in before.items():
                                if path.endswith("payload.bin"):
                                    assert changed[path][0] == old[0][:-1] + b"!"
                                elif not path.endswith("value.txt"):
                                    assert changed[path] == old
                            assert "bootstrap" not in (await finished(session, root)).get("timing_ms", {})
                        baseline = outputs()
                        assert not list(resource_cache.glob("resources-*")), "Preparation scratch directories must be removed"
                    finally:
                        await call("app", action="stop")
    anyio.run(scenario)


@pytest.mark.mcp_java_e2e
def test_ordered_copy_reads_the_previous_resource_goal_before_overwrite(tmp_path):
    import shutil
    import subprocess
    from java_support import call_workflow
    from test_java_compile import environment

    env = environment(tmp_path)
    root, _, pom, app, port = project_fixture(tmp_path, "maven", False)
    extra = root / "last"
    extra.mkdir()
    (extra / "value.txt").write_text("Z")
    pom.write_text(pom.read_text().replace("<plugins>", """<plugins>
<plugin><artifactId>maven-resources-plugin</artifactId><version>3.3.1</version><executions>
<execution><id>read-first</id><phase>process-resources</phase><goals><goal>copy-resources</goal></goals>
<configuration><outputDirectory>${project.build.outputDirectory}/read</outputDirectory><resources>
<resource><directory>${project.build.outputDirectory}</directory><includes><include>value.txt</include></includes>
</resource></resources></configuration></execution>
<execution><id>write-last</id><phase>process-resources</phase><goals><goal>copy-resources</goal></goals>
<configuration><outputDirectory>${project.build.outputDirectory}</outputDirectory><overwrite>true</overwrite>
<resources><resource><directory>last</directory></resource></resources></configuration></execution>
</executions></plugin>"""))
    app.write_text(app.read_text().replace("return Character.toString((char)s.read());",
                   'try (java.io.InputStream r=App.class.getResourceAsStream("/read/value.txt")) {'
                   'return ""+(char)r.read()+(char)s.read();}'))
    test = root / "src/test/java/example/ReadyTest.java"
    test.write_text(test.read_text().replace('System.getProperty("expected")', '"AZ"'))
    native = tmp_path / "native"
    shutil.copytree(root, native)
    subprocess.run([shutil.which("mvn"), "-ntp", "-B", "test"], env=env, cwd=native, check=True)

    async def scenario():
        with temporary_stderr() as log:
            async with open_mcp_session(log, environment=env) as session:
                async def call(name, **args):
                    result = await call_workflow(session, name, dict(project_path=str(root), **args))
                    assert result["ok"], result
                    return result
                await call("java_compile")
                assert (await call("java_run_tests", tests=["example.ReadyTest"]))["passed"]
                try:
                    await call("java_start_app", main_class="example.App", ready_port=port,
                               launch_options={"jdwp_port": reserve_local_port()})
                    assert response(port) == "AZ"
                    (root / "resourcesA/value.txt").write_text("B")
                    await call("java_apply_changes")
                    assert response(port) == "BZ"
                    await call("java_restart_app")
                    assert response(port) == "BZ"
                finally:
                    await call("java_stop_app")
    anyio.run(scenario)


@pytest.mark.mcp_java_e2e
def test_early_property_producers_feed_resources_before_both_consumers(tmp_path):
    import shutil
    import subprocess
    from urllib.request import urlopen
    from java_support import call_workflow
    from test_java_compile import environment

    env = environment(tmp_path)
    root, _, pom, app, port = project_fixture(tmp_path, "maven", False)
    pom.write_text(pom.read_text()
        .replace("<resource>", "<resource><filtering>true</filtering>")
        .replace("<plugins>", """<plugins><plugin><groupId>org.codehaus.mojo</groupId>
        <artifactId>build-helper-maven-plugin</artifactId><version>3.6.1</version><executions>
        <execution><id>version</id><goals><goal>parse-version</goal></goals>
          <configuration><propertyPrefix>sdk</propertyPrefix><versionString>7.2.3</versionString></configuration>
        </execution><execution><id>short</id><phase>initialize</phase><goals><goal>regex-property</goal></goals>
          <configuration><name>selected</name><value>${sdk.majorVersion}</value>
          <regex>7</regex><replacement>A</replacement></configuration>
        </execution></executions></plugin>"""))
    (root / "resourcesA/value.txt").write_text("${selected}")
    oracle = tmp_path / "oracle"
    shutil.copytree(root, oracle)
    subprocess.run(["mvn", "-q", "-o", "test"], cwd=oracle, env=env, check=True)
    assert (oracle / "target/classes/value.txt").read_text() == "A"

    def body():
        with urlopen(f"http://127.0.0.1:{port}/", timeout=5) as reply:
            return reply.read()

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as log:
            async with open_mcp_session(log, environment=env) as session:
                async def call(tool, **kw):
                    return await call_workflow(session, tool, dict(project_path=str(root), **kw))
                compiled = await call("java_compile")
                assert compiled["ok"], compiled
                tested = await call("java_run_tests", tests=["example.ReadyTest"])
                assert tested.get("passed"), tested
                try:
                    start = await call("java_start_app", main_class="example.App", ready_port=port,
                                       launch_options={"jdwp_port": reserve_local_port()})
                    assert start["ok"] and body() == b"A"
                    app.write_text(app.read_text().replace("(char)s.read()", "(char)(s.read()+1)"))
                    hot = await call("java_apply_changes")
                    assert hot["pid"] == start["pid"] and body() == b"B", hot
                    assert (await call("java_restart_app"))["ok"] and body() == b"B"
                finally:
                    await call("java_stop_app")
    anyio.run(scenario)
