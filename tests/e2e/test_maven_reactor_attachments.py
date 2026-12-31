"""Reactor attachments consumed by preparation plugins, not Java classpaths."""
import shutil
import subprocess
from urllib.request import urlopen

import anyio
import pytest

from java_support import call_workflow, open_mcp_session, reserve_local_port
from test_java_compile import environment
from test_mcp_runtime_preparation import make_test_project


def _fixture(base, selector, mode):
    port = reserve_local_port()
    app = make_test_project(base, port)
    (base / "pom.xml").write_text("""<project><modelVersion>4.0.0</modelVersion>
<groupId>example</groupId><artifactId>assets</artifactId><version>1</version>
<packaging>pom</packaging><modules><module>project</module></modules>
<build><plugins><plugin><artifactId>maven-assembly-plugin</artifactId><version>3.7.1</version><inherited>false</inherited>
<executions><execution><id>package-data</id><phase>generate-test-resources</phase>
<goals><goal>single</goal></goals>
<configuration><descriptors><descriptor>assets.xml</descriptor></descriptors></configuration>
</execution></executions></plugin></plugins></build></project>""")
    kind = "jar" if mode == "default-type" else "zip"
    files = "<fileSets><fileSet><directory>data</directory><outputDirectory>/</outputDirectory></fileSet></fileSets>"
    if selector:
        files = (f"<moduleSets><moduleSet><includes><include>{selector}</include></includes>"
                 "<excludes><exclude>example:ignore?:jar:*</exclude></excludes>"
                 "<sources><includeModuleDirectory>false</includeModuleDirectory>" + files +
                 "</sources></moduleSet></moduleSets>")
    if selector == "example:*":
        ignored = base / "ignored"
        ignored.mkdir()
        (ignored / "pom.xml").write_text("""<project><modelVersion>4.0.0</modelVersion><groupId>example</groupId>
          <artifactId>ignored</artifactId><version>1</version></project>""")
        root = base / "pom.xml"
        root.write_text(root.read_text().replace("</modules>", "<module>ignored</module></modules>"))
    (base / "assets.xml").write_text(f"""<assembly>
<id>samples</id><formats><format>{kind}</format></formats><includeBaseDirectory>false</includeBaseDirectory>
{files}
</assembly>""")
    data = (app if selector else base) / "data"
    data.mkdir()
    value = data / "value.txt"
    value.write_text("A")
    pom = app / "pom.xml"
    pom.write_text(pom.read_text().replace("</modelVersion>", """</modelVersion>
<parent><groupId>example</groupId><artifactId>assets</artifactId><version>1</version></parent>""").replace("</plugins>", """<plugin>
<artifactId>maven-dependency-plugin</artifactId><version>3.11.0</version>
<executions><execution><id>read-samples</id><phase>generate-test-resources</phase>
<goals><goal>unpack</goal></goals><configuration><artifactItems><artifactItem>
<groupId>example</groupId><artifactId>assets</artifactId><version>1</version>
<classifier>samples</classifier><type>zip</type></artifactItem></artifactItems>
<outputDirectory>${project.build.directory}/samples</outputDirectory>
</configuration></execution></executions></plugin></plugins>"""))
    if mode == "default-type":
        pom.write_text(pom.read_text().replace("<type>zip</type>", ""))
    if mode in ("direct", "managed", "managed-ga", "unmanaged"):
        xml = pom.read_text().replace("<version>1</version>\n<classifier>", "<classifier>")
        if mode == "direct":
            xml = xml.replace("</dependencies>", """<dependency><groupId>example</groupId>
              <artifactId>assets</artifactId><version>1</version><type>pom</type><scope>test</scope>
              </dependency></dependencies>""")
        elif mode != "unmanaged":
            details = "<type>zip</type><classifier>samples</classifier>" if mode == "managed" else ""
            xml = xml.replace("<build>", f"""<dependencyManagement><dependencies><dependency>
                <groupId>example</groupId><artifactId>assets</artifactId><version>1</version>{details}
                </dependency></dependencies></dependencyManagement><build>""")
        pom.write_text(xml)
    (app / "src/test/java/example/ReadyTest.java").write_text("""package example;
public class ReadyTest { @org.junit.Test public void read() throws Exception {
 org.junit.Assert.assertArrayEquals(java.nio.file.Files.readAllBytes(java.nio.file.Paths.get("../data/value.txt")),
                                   java.nio.file.Files.readAllBytes(java.nio.file.Paths.get("target/samples/value.txt")));
}}""".replace("../data/", "data/" if selector else "../data/"))
    return app, port, value


@pytest.mark.mcp_java_e2e
@pytest.mark.parametrize("selector,mode", [
    ("example:preparation:jar", "explicit"), ("example:preparatio?", "explicit"),
    ("example:preparation:jar:1", "managed"), ("example:preparation", "managed-ga"),
    ("example:*", "explicit"), ("", "default-type"), ("", "direct"), ("", "explicit"), ("", "unmanaged"),
])
def test_reactor_attachment_is_prepared_only_for_its_consumer(tmp_path, selector, mode):
    env = environment(tmp_path)
    control, _, _ = _fixture(tmp_path / "control", selector, mode)
    native = subprocess.run([shutil.which("mvn"), "-o", "generate-test-resources"], cwd=control.parent,
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if mode == "unmanaged":
        assert native.returncode and b"Unable to find artifact version" in native.stdout
    elif native.returncode:
        pytest.fail(native.stdout.decode(errors="replace")[-1700:])
    else:
        assert (control / "target/samples/value.txt").read_text() == "A"
    app, port, value = _fixture(tmp_path / "subject", selector, mode)

    def body():
        with urlopen(f"http://127.0.0.1:{port}", timeout=5) as response:
            return response.read()

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as log:
            async with open_mcp_session(log, environment=env) as session:
                async def call(tool, **kw):
                    return await call_workflow(session, tool, dict(project_path=str(app), **kw))

                assert (await call("java_compile"))["ok"]
                assert not (app / "target/samples/value.txt").exists()
                result = await call("java_run_tests", tests=["example.ReadyTest"])
                if mode == "unmanaged":
                    assert not result["ok"] and "Unable to find artifact version" in str(result), result
                    assert not (app.parent / "target/assets-1-samples.zip").exists()
                    return
                assert result.get("passed"), result
                archive = app.parent / ("target/assets-1-samples.jar" if mode == "default-type" else "target/assets-1-samples.zip")
                before = archive.stat().st_mtime_ns
                if selector == "example:*":
                    excluded = app.parent / "ignored/data"
                    excluded.mkdir()
                    (excluded / "note.txt").write_text("not part of the assembly")
                again = await call("java_run_tests", tests=["example.ReadyTest"])
                assert again.get("passed") and again["compiled"] == 0, again
                assert archive.stat().st_mtime_ns == before
                value.write_text("changed")
                changed = await call("java_run_tests", tests=["example.ReadyTest"])
                assert changed.get("passed"), changed
                assert (app / "target/samples/value.txt").read_text() == "changed"
                latest = archive.stat().st_mtime_ns
                try:
                    start = await call("java_start_app", main_class="example.App", ready_port=port,
                                       launch_options={"jdwp_port": reserve_local_port()})
                    assert start["ok"] and body() == b"42", start
                    source = app / "src/main/java/example/App.java"
                    source.write_text(source.read_text().replace('"42"', '"43"'))
                    assert (await call("java_run_tests", tests=["example.ReadyTest"]))["passed"]
                    assert body() == b"42"
                    hot = await call("java_apply_changes")
                    assert hot.get("pid") == start["pid"] and body() == b"43", hot
                    restart = await call("java_restart_app")
                    assert restart["pid"] != start["pid"] and body() == b"43", restart
                finally:
                    await call("java_stop_app")
            async with open_mcp_session(log, environment=env) as session:
                reused = await call("java_run_tests", tests=["example.ReadyTest"])
                assert reused.get("passed") and reused["compiled"] == 0, reused
                assert archive.stat().st_mtime_ns == latest

    anyio.run(scenario)
