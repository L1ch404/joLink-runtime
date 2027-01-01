"""Native resource tasks own their outputs; input edits still reach both consumers."""
from urllib.request import urlopen

import anyio
import pytest

from java_support import call_workflow, open_mcp_session, reserve_local_port
from test_build_configuration_mcp import project_fixture
from test_java_compile import environment


@pytest.mark.mcp_java_e2e
def test_generated_resource_does_not_invalidate_its_own_build_world(tmp_path):
    env = environment(tmp_path)
    root, _, build, app, port = project_fixture(tmp_path, "gradle", False)
    build.write_text(build.read_text() + """
def metadata = layout.buildDirectory.dir("generated-info")
def input = file("src/main/java/example/App.java")
tasks.register("writeInfo") {
    inputs.file(input)
    outputs.file(metadata.map { it.file("stamp.txt") })
    doLast { new File(metadata.get().asFile,"stamp.txt").text = input.text.contains("rev2") ? "2" : "1" }
}
sourceSets.main.resources.srcDir(metadata)
processResources.dependsOn writeInfo
compileJava.doLast { file("events").append("x") }
""")
    app.write_text(app.read_text().replace("return Character.toString((char)s.read());",
        'try (java.io.InputStream i=App.class.getResourceAsStream("/stamp.txt")) {'
        'return (s==null?"missing":Character.toString((char)s.read()))+(char)i.read();}'))
    test = root / "src/test/java/example/ReadyTest.java"
    test.write_text(test.read_text().replace('System.getProperty("expected")',
                    'new String(java.nio.file.Files.readAllBytes(java.nio.file.Paths.get("expected.txt")),"UTF-8")'))
    expected = root / "expected.txt"
    expected.write_text("A1")

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as log:
            async def call(name, **args):
                r = await call_workflow(session, name, dict(project_path=str(root), **args))
                assert r.get("ok"), r
                return r

            async def check():
                r = await call("java_run_tests", tests=["example.ReadyTest"])
                assert r["passed"] and r["environment"]["backend"] == "gradle_native", r
                return r

            def current():
                with urlopen(f"http://127.0.0.1:{port}", timeout=4) as response:
                    return response.read().decode()

            async with open_mcp_session(log, environment=env) as session:
                await check()
                assert (await check())["compiled"] == 0
                try:
                    await call("java_start_app", main_class="example.App", ready_port=port,
                               launch_options={"jdwp_port": reserve_local_port()})
                    assert current() == "A1"
                    app.write_text(app.read_text() + "\n// rev2\n")
                    expected.write_text("A2")
                    await check()
                    warm = await check()
                    assert warm["compiled"] == 0 and warm["environment"]["cache_reason"] == "memory", warm
                    assert current() == "A1"
                    await call("java_apply_changes")
                    assert current() == "A2"
                    resource = root / "resourcesA/value.txt"
                    resource.unlink()
                    expected.write_text("missing2")
                    await check()
                    assert current() == "A2"
                    resource.write_text("B")
                    expected.write_text("B2")
                    await check()
                    assert current() == "A2"
                    await call("java_restart_app")
                    assert current() == "B2"
                finally:
                    await call("java_stop_app")
            async with open_mcp_session(log, environment=env) as session:
                warm = await check()
                assert warm["compiled"] == 0 and warm["environment"]["cache_reason"] == "disk", warm
                assert (await call("java_compile"))["compiled"] == 0
        events = (tmp_path / "mcp.log").read_text()
        for entry in ("gradle_fast_test_bootstrap", "gradle_runtime_bootstrap"):
            assert events.count(f"operation={entry} stage=wrapper_startup") == 1
    anyio.run(scenario)


@pytest.mark.mcp_java_e2e
@pytest.mark.parametrize("native", [False, True])
def test_template_behind_resource_producers_updates_app_and_tests(tmp_path, native):
    env = environment(tmp_path)
    root, _, build, _, port = project_fixture(tmp_path, "gradle", False)
    template = root / "templates/value.txt"
    template.parent.mkdir()
    template.write_text("A")
    build.write_text(build.read_text() + """
def prepare = tasks.register('stageTemplate', Sync) {
    from 'templates'
    into layout.buildDirectory.dir("intermediate")
}
def generated = layout.buildDirectory.dir("final-resources")
tasks.register('publishInfo', Copy) {
    from prepare
    into generated
}
sourceSets.main.resources.setSrcDirs([generated])
processResources.dependsOn publishInfo
""" + ("compileJava.doLast { file('native').append('x') }\n" if native else ""))
    test = root / "src/test/java/example/ReadyTest.java"
    test.write_text(test.read_text().replace('System.getProperty("expected")',
                    'new String(java.nio.file.Files.readAllBytes(java.nio.file.Paths.get("templates/value.txt")))'))
    backend = "gradle_native" if native else "jdt"

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as log:
            async with open_mcp_session(log, environment=env) as session:
                async def call(tool, **kw):
                    r = await call_workflow(session, tool, dict(project_path=str(root), **kw))
                    assert r.get("ok"), r
                    return r

                def value():
                    with urlopen(f"http://127.0.0.1:{port}", timeout=5) as response:
                        return response.read().decode()

                async def run():
                    r = await call("java_run_tests", tests=["example.ReadyTest"])
                    assert r["passed"] and r["environment"]["backend"] == backend, r
                    return r

                try:
                    await call("java_compile")
                    await call("java_start_app", main_class="example.App", ready_port=port,
                               launch_options={"jdwp_port": reserve_local_port()})
                    assert value() == "A"
                    template.write_text("B")
                    await call("java_apply_changes")
                    assert value() == "B"
                    await run()
                    template.write_text("C")
                    await run()
                    assert (await run())["compiled"] == 0
                    assert value() == "B"
                    await call("java_restart_app")
                    assert value() == "C"
                finally:
                    await call("java_stop_app")

    anyio.run(scenario)
