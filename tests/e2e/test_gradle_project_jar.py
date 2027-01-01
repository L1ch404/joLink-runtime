"""An outgoing project variant backed by a non-default archive task."""
import os
import shutil
import subprocess
from urllib.request import urlopen

import anyio
import pytest
from java_support import call_workflow, open_mcp_session, reserve_local_port
from test_build_configuration_mcp import project_fixture
from test_java_compile import environment


@pytest.mark.mcp_java_e2e
@pytest.mark.parametrize("dynamic_name", [False, True])
def test_custom_project_archive_keeps_its_bytes_and_refreshes(tmp_path, dynamic_name):
    env = environment(tmp_path)
    root, _, config, _, port = project_fixture(tmp_path, "gradle", False)
    (root / "settings.gradle").write_text("rootProject.name='client'\ninclude 'producer'\n")
    config.write_text(config.read_text() + """
dependencies { implementation project(path: ':producer', configuration: 'delivery') }
""")
    producer = root / "producer"
    source = producer / "src/main/java/producer/Key.java"
    source.parent.mkdir(parents=True)
    source.write_text("""package producer; public class Key {
 public static String read() throws Exception {
  if(!Key.class.getProtectionDomain().getCodeSource().getLocation().getPath().endsWith(".jar"))
    throw new AssertionError("expected an archive");
  return new String(Key.class.getResourceAsStream("/payload").readAllBytes(), "UTF-8");
 }
}""")
    payload = producer / "data.txt"
    payload.write_text("A")
    (producer / "build.gradle").write_text("""
plugins { id 'java-library' }
configurations { delivery { canBeResolved = false; canBeConsumed = true } }
def custom = tasks.register('deliver', Jar) {
    archiveClassifier = 'special'
    from sourceSets.main.output
    from('data.txt') { rename { 'payload' } }
    doLast { rootProject.file("deliveries").append("x") }
}
artifacts { delivery custom }
tasks.named('jar') { doLast { throw new GradleException("wrong producer") } }
""")
    if dynamic_name:
        # A native consumer keeps the model across edits. Both archive names
        # remain on disk: only the exact producer task knows which is current.
        config.write_text(config.read_text() + '\ncompileJava.doLast { file("native").append("x") }\n')
        gradle = producer / "build.gradle"
        gradle.write_text(gradle.read_text().replace("archiveClassifier = 'special'",
            "archiveFileName = 'delivery-' + file('data.txt').text.trim() + '.jar'"))
    backend = "gradle_native" if dynamic_name else "jdt"
    test = root / "src/test/java/example/ReadyTest.java"
    original = test.read_text()
    app = root / "src/main/java/example/App.java"
    app.write_text(app.read_text().replace("return Character.toString((char)s.read());", "return producer.Key.read();"))
    control = tmp_path / "native"
    shutil.copytree(root, control)
    command = [str(control / ("gradlew.bat" if os.name == "nt" else "gradlew")),
               "--offline", "--no-daemon", "test", "--tests", "example.ReadyTest"]
    result = subprocess.run(command, cwd=control, env=env, capture_output=True, text=True, timeout=180)
    assert not result.returncode, result.stdout + result.stderr

    async def scenario():
        for reopened in (False, True):
            with (tmp_path / "mcp.log").open("a") as log:
                async with open_mcp_session(log, environment=env) as s:
                    async def call(name, **kw):
                        return await call_workflow(s, name, dict(project_path=str(root), **kw))
                    async def check(value):
                        expected = original.replace('System.getProperty("expected")', '"' + value + '"')
                        if test.read_text() != expected:
                            test.write_text(expected)
                        result = await call("java_run_tests", tests=["example.ReadyTest"])
                        assert result.get("passed") and result["environment"]["backend"] == backend, result
                        return result
                    if not reopened:
                        first = await call("java_compile")
                        assert first.get("ok") and first["environment"]["backend"] == backend, first
                    checked = await check("A")
                    if reopened or not dynamic_name:
                        assert checked["compiled"] == (0 if reopened else 1)
                    count = root / "deliveries"
                    assert count.read_text() == "x"
                    if not reopened:
                        continue
                    try:
                        started = await call("java_start_app", main_class="example.App", ready_port=port,
                                             launch_options={"jdwp_port": reserve_local_port()})
                        assert started.get("startup_state") == "ready", started
                        with urlopen(f"http://127.0.0.1:{port}", timeout=5) as r:
                            assert r.read() == b"A"
                        assert count.read_text() == "x"
                        payload.write_text("B")
                        await check("B")
                        assert (await check("B"))["compiled"] == 0
                        assert count.read_text() == "xx"
                        with urlopen(f"http://127.0.0.1:{port}", timeout=5) as r:
                            assert r.read() == b"A"
                        for tool in ("java_apply_changes", "java_restart_app"):
                            updated = await call(tool)
                            assert updated.get("ok") and updated["environment"]["backend"] == backend, updated
                            with urlopen(f"http://127.0.0.1:{port}", timeout=5) as r:
                                assert r.read() == b"B"
                        assert count.read_text() == "xx"
                    finally:
                        await call("java_stop_app")
    anyio.run(scenario)
