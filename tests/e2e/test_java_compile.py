"""Exercise compile-only operations through public MCP, including persisted reuse."""

import json
import os
from pathlib import Path
from urllib.request import urlopen

import anyio
import pytest

from java_support import call_workflow, open_mcp_session, require_real_mcp_java_e2e, reserve_local_port
from test_build_configuration_mcp import project_fixture

pytestmark = pytest.mark.mcp_java_e2e


def environment(tmp_path):
    require_real_mcp_java_e2e()
    java = os.environ.get("JOLINK_TEST_JAVA17_HOME")
    if not java:
        pytest.skip("Requires JOLINK_TEST_JAVA17_HOME")
    cache = str(tmp_path / "cache")
    return dict(os.environ, JAVA_HOME=java, PATH=str(Path(java) / "bin") + os.pathsep + os.environ["PATH"],
                XDG_CACHE_HOME=cache, LOCALAPPDATA=cache, JOLINK_LOG_LEVEL="INFO",
                MAVEN_ARGS="--offline", GRADLE_ARGS="--offline")



@pytest.mark.skipif(os.name == "nt", reason="uses a POSIX PATH dispatcher")
@pytest.mark.parametrize("system", ["maven", "gradle"])
def test_path_dispatcher_resolves_jdk_for_all_entry_points(tmp_path, system):
    import shlex

    env = environment(tmp_path)
    jdk = Path(env.pop("JAVA_HOME")).resolve()
    shim = tmp_path / "shims/java"
    shim.parent.mkdir()
    attempts = tmp_path / "lookups"
    shim.write_text("#!/bin/sh\necho probe >> " + shlex.quote(str(attempts))
                    + "\nexec " + shlex.quote(str(jdk / "bin/java")) + ' "$@"\n')
    shim.chmod(0o755)
    env["PATH"] = str(shim.parent) + os.pathsep + os.environ["PATH"]
    root, _, _, app, port = project_fixture(tmp_path, system, False)
    args = dict(project_path=str(root))

    def value():
        with urlopen(f"http://127.0.0.1:{port}", timeout=5) as response:
            return response.read()

    async def scenario():
        for reopen in (False, True):
            with (tmp_path / "mcp.log").open("a") as log:
                async with open_mcp_session(log, environment=env) as s:
                    async def call(tool, **kw):
                        result = await call_workflow(s, tool, dict(args, **kw))
                        assert result.get("ok"), result
                        return result
                    compiled = await call("java_compile")
                    info = compiled["environment"]
                    assert info["backend"] == "jdt" and info["build_jdk"]["source"] == "PATH", info
                    assert info["build_jdk"]["major"] == info["build_jvm"]["major"] == 17, info
                    world, = (tmp_path / "cache/jolink-runtime/fast-test").glob("*/build-world.json")
                    assert Path(json.loads(world.read_text())["build_jdk"]["home"]).resolve() == jdk
                    if reopen:
                        assert compiled["compiled"] == 0 and info["cache_reason"] == "disk", compiled
                        return
                    assert (await call("java_run_tests", tests=["example.ReadyTest"]))["passed"]
                    count = attempts.read_text()
                    assert (await call("java_compile"))["compiled"] == 0
                    assert attempts.read_text() == count
                    try:
                        await call("java_start_app", main_class="example.App", ready_port=port,
                                   launch_options={"jdwp_port": reserve_local_port()})
                        assert value() == b"A"
                        app.write_text(app.read_text().replace("(char)s.read()", "(char)(s.read()+1)"))
                        assert (await call("java_compile"))["compiled"] == 1
                        assert value() == b"A"
                        for name in ("java_apply_changes", "java_restart_app"):
                            result = await call(name)
                            assert result["compiled"] == 0 and value() == b"B", result
                    finally:
                        await call("java_stop_app")
    anyio.run(scenario)


@pytest.mark.parametrize("system", ["maven", "gradle"])
@pytest.mark.parametrize("first", ["launch", "compile", "test"])
def test_lombok_only_in_tests_keeps_main_and_pending_application_delta(tmp_path, system, first):
    from test_lombok_configuration import _environment, LOMBOK_VERSION

    env, _, jar = _environment(tmp_path)
    root, _, build, app, port = project_fixture(tmp_path, system, False)
    args = dict(project_path=str(root))
    if system == "maven":
        build.write_text(build.read_text().replace("</dependencies>", f"""
          <dependency><groupId>org.projectlombok</groupId><artifactId>lombok</artifactId>
          <version>{LOMBOK_VERSION}</version><scope>test</scope></dependency></dependencies>"""))
    else:
        build.write_text(build.read_text() + f"""
dependencies {{
 testCompileOnly files('{jar.as_posix()}')
 testAnnotationProcessor files('{jar.as_posix()}')
}}
""")
    test = root / "src/test/java/example/ReadyTest.java"
    test.write_text("""package example;
public class ReadyTest {
 @lombok.Data static class Bean { private String label; }
 @org.junit.Test public void read() throws Exception {
   Bean b = new Bean(); b.setLabel(App.value());
   org.junit.Assert.assertEquals(App.value(), b.getLabel());
 }
}""")
    log = tmp_path / "mcp.log"
    def value():
        with urlopen(f"http://127.0.0.1:{port}", timeout=5) as response:
            return response.read()

    async def scenario():
        for step in range(3):
            with log.open("a") as stderr:
                async with open_mcp_session(stderr, environment=env) as session:
                    async def call(tool, **values):
                        r = await call_workflow(session, tool, {**args, **values})
                        assert r.get("ok") and r["environment"]["backend"] == "jdt", r
                        return r

                    async def run_tests(expected):
                        r = await call("java_run_tests", tests=["example.ReadyTest"])
                        assert r.get("passed") and r["compiled"] == expected, r

                    if step == 0 and first == "compile":
                        assert (await call("java_compile"))["compiled"] == 1
                        continue
                    if step == 0 and first == "test":
                        await run_tests(2)
                        continue
                    if step == 1 and first == "compile":
                        await run_tests(1)
                        continue
                    if (step == 2 and first != "compile") or (step == 1 and first == "launch"):
                        await run_tests(0)
                        break
                    try:
                        started = await call("java_start_app", main_class="example.App", ready_port=port,
                                             launch_options={"jdwp_port": reserve_local_port()})
                        assert value() == b"A"
                        app.write_text(app.read_text().replace("(char)s.read()", "(char)(s.read()+1)"))
                        assert (await call("java_compile"))["compiled"] == 1
                        await run_tests(1 if first == "launch" and not step else 0)
                        assert value() == b"A"
                        applied = await call("java_apply_changes")
                        assert applied["pid"] == started["pid"] and applied["compiled"] == 0 and value() == b"B"
                        restarted = await call("java_restart_app")
                        assert restarted["pid"] != started["pid"] and value() == b"B"
                        await run_tests(0)
                    finally:
                        await call_workflow(session, "java_stop_app", args)
        assert log.read_text().count("main_compiled=1 test_compiled=") == 2

    anyio.run(scenario)


@pytest.mark.parametrize("system", ["maven", "gradle"])
def test_compile_reuse_and_runtime_isolation(tmp_path, system):
    env = environment(tmp_path)
    root, _, _, source, port = project_fixture(tmp_path, system, False)
    args = {"project_path": str(root)}
    tests = dict(args, tests=["example.ReadyTest"])
    test = root / "src/test/java/example/ReadyTest.java"
    original = test.read_text()
    log = tmp_path / "mcp.log"

    def body():
        with urlopen(f"http://127.0.0.1:{port}/", timeout=4) as reply:
            return reply.read()

    async def scenario():
        with log.open("w") as stderr:
            async with open_mcp_session(stderr, environment=env) as session:
                submitted = (await session.call_tool("java_compile", dict(args, wait_seconds=0))).structuredContent
                assert submitted["next_action"]["arguments"] == {"compile_id": submitted["compile_id"]}
                for tool, options in (("java_run_tests", tests), ("java_compile", args)):
                    busy = (await session.call_tool(tool, options)).structuredContent
                    assert busy["error_code"] == "COMPILE_ALREADY_RUNNING", busy
                    assert busy["next_action"] == submitted["next_action"] and "test_run_id" not in busy
                first = await call_workflow(session, "java_status", submitted["next_action"]["arguments"])
                assert first["scope"] == "main" and first["compiled"] == 1, first
                assert "passed" not in first and "tests" not in first
                assert not list((tmp_path / "cache").rglob("ReadyTest.class"))
                assert (await call_workflow(session, "java_compile", args))["status"] == "up_to_date"

            async with open_mcp_session(stderr, environment=env) as session:
                async def compile_only(scope="main"):
                    return await call_workflow(session, "java_compile", dict(args, scope=scope))

                assert (await compile_only())["compiled"] == 0
                # First test scope must build exactly the missing test, not main again.
                both = await compile_only("test")
                assert both["ok"] and both["compiled"] == 1, both
                assert (await compile_only("test"))["compiled"] == 0
                passed = await call_workflow(session, "java_run_tests", tests)
                assert passed["passed"] and passed["compiled"] == 0, passed
                test.write_text(original.replace("App.value()", "App.missing()"))
                builds = log.read_text().count("jdt.build.started")
                unchanged = await compile_only()
                assert unchanged["status"] == "up_to_date" and unchanged["compiled"] == 0, unchanged
                assert log.read_text().count("jdt.build.started") == builds
                failed = await compile_only("test")
                assert not failed["ok"] and "missing" in str(failed["diagnostics"]), failed
                assert "backend.retry" not in log.read_text()
                assert (await compile_only())["ok"]
                assert not (await call_workflow(session, "java_run_tests", tests))["ok"]
                test.write_text(original)
                assert (await compile_only("test"))["ok"]
                # A previously compiled test can become invalid without its source changing.
                app = source.read_text()
                source.write_text(app.replace("value()", "renamed()"))
                assert (await compile_only())["ok"]
                stale = await call_workflow(session, "java_run_tests", tests)
                assert not stale["ok"] and "value" in str(stale["diagnostics"]), stale
                source.write_text(app)
                assert (await compile_only("test"))["ok"]
                launched = (await session.call_tool("java_start_app", dict(
                    args, launch_name="Preparation", ready_port=port, wait_seconds=0,
                    launch_options={"jdwp_port": reserve_local_port()}))).structuredContent
                try:
                    other = tmp_path / "other"
                    other.mkdir()
                    rejected = (await session.call_tool("java_start_app", {
                        "project_path": str(other), "main_class": "example.NeverLaunched",
                        "ready_port": reserve_local_port()})).structuredContent
                    assert not rejected["ok"] and rejected["attempt_id"] == launched["attempt_id"], rejected
                    started = await call_workflow(session, "java_status", {"attempt_id": launched["attempt_id"]})
                    assert started.get("startup_state") == "ready" and body() == b"A", started
                    assert not (await call_workflow(session, "java_project_config",
                                                    {"project_path": str(other)}))["config"]
                    source.write_text(source.read_text().replace("(char)s.read()", "(char)(s.read()+1)"))
                    assert (await compile_only())["compiled"] == 1
                    # Still expecting A: prove the Runner sees B without recompiling main.
                    mismatch = await call_workflow(session, "java_run_tests", tests)
                    assert mismatch["compiled"] == 0 and mismatch["failed"] == 1, mismatch
                    assert body() == b"A"
                    test.write_text(original.replace('System.getProperty("expected")', '"B"'))
                    assert (await compile_only("test"))["compiled"] == 1
                    verified = await call_workflow(session, "java_run_tests", tests)
                    assert verified["compiled"] == 0 and verified["passed"], verified
                    assert body() == b"A"
                    update = await call_workflow(session, "java_apply_changes", args)
                    assert update["applied"] and update["pid"] == started["pid"] and body() == b"B", update
                    assert (await compile_only())["compiled"] == 0
                    logs = await call_workflow(session, "java_logs", {"source": "test"})
                    assert logs["test_run_id"] == verified["test_run_id"]
                    restart = await call_workflow(session, "java_restart_app", args)
                    assert restart["pid"] != started["pid"] and body() == b"B", restart
                finally:
                    await call_workflow(session, "java_stop_app", args)

    anyio.run(scenario)


@pytest.mark.parametrize("system", ["maven", "gradle"])
def test_compile_module_candidates_and_library_without_tests(tmp_path, system):
    env = environment(tmp_path)
    root, _, _, _, _ = project_fixture(tmp_path, system, system == "maven")
    if system == "gradle":
        (root / "settings.gradle").write_text("include 'lib', 'app'")
        (root / "build.gradle").write_text("subprojects { apply plugin:'java' }")
        (root / "app").mkdir()
        (root / "src").rename(root / "app/src")
        src = root / "lib/src/main/java/example/Library.java"
        src.parent.mkdir(parents=True)
        src.write_text("package example; public class Library {}")
    lib = root / "lib"
    src = lib / "src/main/java/example/Library.java"

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as stderr:
            async with open_mcp_session(stderr, environment=env) as session:
                choice = await call_workflow(session, "java_compile", {"project_path": str(root)})
                assert not choice["ok"] and choice["issues"][0]["tool"] == "java_compile", choice
                assert {Path(c["value"]) for c in choice["issues"][0]["candidates"]} == {lib, root / "app"}
                args = {"project_path": str(lib)}
                original = src.read_text()
                src.write_text(original.replace("class Library", "class Library extends Missing"))
                cold = await call_workflow(session, "java_compile", args)
                assert cold["error_code"] == "JDT_FULL_COMPILE_FAILED" and "Missing" in str(cold["diagnostics"]), cold
                src.write_text(original)
                result = await call_workflow(session, "java_compile", args)
                assert result["ok"] and result["compiled"] == 1, result
                assert (await call_workflow(session, "java_compile", args))["compiled"] == 0
                src.write_text(original.replace("class Library", "class Library extends Missing"))
                failed = await call_workflow(session, "java_compile", args)
                assert not failed["ok"] and "Missing" in str(failed["diagnostics"]), failed
                assert failed["error_code"] == "JDT_COMPILE_FAILED"
                src.write_text(original)
                assert (await call_workflow(session, "java_compile", args))["ok"]
                first_test = lib / "src/test/java/example/FirstTest.java"
                first_test.parent.mkdir(parents=True)
                first_test.write_text("package example; public class FirstTest { Missing field; }")
                failed = await call_workflow(session, "java_compile", dict(args, scope="test"))
                assert not failed["ok"] and "Missing" in str(failed["diagnostics"]), failed

    anyio.run(scenario)


@pytest.mark.parametrize("system", ["maven", "gradle"])
def test_compile_native_scope_and_reuse(tmp_path, system):
    env = environment(tmp_path)
    root, _, config, _, _ = project_fixture(tmp_path, system, False)
    if system == "maven":
        config.write_text(config.read_text().replace("</version></plugin>",
            "</version><configuration><implicit>none</implicit></configuration></plugin>", 1))
    else:
        config.write_text(config.read_text() + "\napply plugin:'groovy'\ndependencies { implementation localGroovy() }\n")
        other = root / "src/main/groovy/example/Other.groovy"
        other.parent.mkdir(parents=True)
        other.write_text("package example; class Other {}")
    test = root / "src/test/java/example/ReadyTest.java"
    original = test.read_text()
    test.write_text(original.replace("App.value()", "App.missing()"))
    args = {"project_path": str(root)}

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as stderr:
            async with open_mcp_session(stderr, environment=env) as session:
                main = await call_workflow(session, "java_compile", args)
                assert main["ok"] and main["environment"]["backend"] == system + "_native", main
                assert "compiled" not in main
                assert (await call_workflow(session, "java_compile", args))["compiled"] == 0
                failed = await call_workflow(session, "java_compile", dict(args, scope="test"))
                assert not failed["ok"] and failed["error_code"] == system.upper() + "_NATIVE_COMPILE_FAILED", failed
                assert (await call_workflow(session, "java_compile", args))["ok"]
                test.write_text(original)
                both = await call_workflow(session, "java_compile", dict(args, scope="test"))
                assert both["status"] == "compiled" and both["ok"], both
                passed = await call_workflow(session, "java_run_tests", dict(args, tests=["example.ReadyTest"]))
                assert passed["passed"] and passed["compiled"] == 0, passed

    anyio.run(scenario)


def test_rejected_run_cannot_claim_another_projects_success(tmp_path):
    env = environment(tmp_path)
    a, b = (project_fixture(tmp_path / name, "gradle", False)[0] for name in ("a", "b"))
    tests = {"tests": ["example.ReadyTest"]}

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as stderr:
            async with open_mcp_session(stderr, environment=env) as session:
                started = (await session.call_tool("java_run_tests", dict(
                    tests, project_path=str(a), wait_seconds=0, gradle_test_task=":test"))).structuredContent
                rejected = (await session.call_tool("java_run_tests", dict(
                    tests, project_path=str(b), gradle_test_task=":neverRan"))).structuredContent
                assert rejected["error_code"] == "TEST_ALREADY_RUNNING", rejected
                assert rejected["next_action"] == started["next_action"]
                result = await call_workflow(session, "java_status", rejected["next_action"]["arguments"])
                assert result["passed"] and result["config"]["gradle_test_task"] == ":test", result
            async with open_mcp_session(stderr, environment=env) as session:
                for root, task in ((a, ":test"), (b, None)):
                    saved = await call_workflow(session, "java_project_config", {"project_path": str(root)})
                    assert saved["config"].get("gradle_test_task") == task, saved
                plain = await call_workflow(session, "java_run_tests", dict(tests, project_path=str(b)))
                assert plain["passed"], plain

    anyio.run(scenario)


def test_main_compilation_defers_ambiguous_gradle_runner(tmp_path):
    env = environment(tmp_path)
    root, _, config, _, _ = project_fixture(tmp_path, "gradle", False)
    config.write_text(config.read_text() + """
test.enabled = false
['one', 'two'].each { label -> tasks.register(label, Test) {
    testClassesDirs = sourceSets.test.output.classesDirs
    classpath = sourceSets.test.runtimeClasspath
    systemProperty 'expected', 'A'
} }
""")
    args = {"project_path": str(root)}
    tests = dict(args, tests=["example.ReadyTest"])

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as stderr:
            async with open_mcp_session(stderr, environment=env) as session:
                main = await call_workflow(session, "java_compile", args)
                assert main["ok"] and main["compiled"] == 1, main
                assert "gradle_test_task" not in (await call_workflow(session, "java_project_config", args))["config"]
            async with open_mcp_session(stderr, environment=env) as session:
                assert (await call_workflow(session, "java_compile", args))["compiled"] == 0
                unresolved = await call_workflow(session, "java_run_tests", tests)
                assert unresolved["error_code"] == "GRADLE_TEST_TASK_AMBIGUOUS", unresolved
                assert set(unresolved["test_task_candidates"]) == {":one", ":two"}
                run = await call_workflow(session, "java_run_tests", dict(tests, gradle_test_task=":two"))
                assert run["passed"] and run["test_task"] == ":two" and run["compiled"] == 1, run
                assert (await call_workflow(session, "java_compile", args))["compiled"] == 0

    anyio.run(scenario)


@pytest.mark.parametrize("system", ["maven", "gradle"])
@pytest.mark.parametrize("reopen", [False, True])
def test_first_attached_test_graph_is_verified_once(tmp_path, system, reopen):
    env = environment(tmp_path)
    root, _, config, _, _ = project_fixture(tmp_path, system, False)
    config.write_text(config.read_text().replace(">8</maven.compiler.", ">17</maven.compiler.").replace("='8'", "='17'"))
    test = root / "src/test/java/example/ReadyTest.java"
    # javac accepts target typing of this raw implementation; ECJ 3.46
    # infers List<Raw> instead of the requested List<Item<?>>.
    test.write_text("""package example;
import java.util.List;
public class ReadyTest {
  interface Item<T> {}
  static final class Raw implements Item {}
  static void accept(List<Item<?>> values) { org.junit.Assert.assertEquals(2, values.size()); }
  @org.junit.Test public void check() {
    var x = new Raw();
    var y = new Raw();
    accept(List.of(x, y));
  }
}""")
    args = {"project_path": str(root)}

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as log:
            async def run(session):
                return await call_workflow(session, "java_run_tests", dict(args, tests=["example.ReadyTest"]))
            async with open_mcp_session(log, environment=env) as session:
                main = await call_workflow(session, "java_compile", args)
                assert main["ok"] and main["environment"]["backend"] == "jdt", main
                if not reopen:
                    first = await run(session)
                    assert first.get("passed"), first
            async with open_mcp_session(log, environment=env) as session:
                result = await run(session)
                assert result.get("passed") and result["tests"] == 1, result
                assert result["environment"]["backend"] == system + "_native", result
                assert (await run(session))["compiled"] == 0
                assert (tmp_path / "mcp.log").read_text().count("backend.retry") == 1
    anyio.run(scenario)
