"""Maven main/test separation and binary producers, through the public MCP."""
from pathlib import Path
from urllib.request import urlopen

import anyio
import pytest

from java_support import call_workflow, open_mcp_session, reserve_local_port
from test_java_compile import environment
from test_maven_reactor_plugins import _reactor
from test_mcp_runtime_preparation import make_test_project

pytestmark = pytest.mark.mcp_java_e2e


def test_main_and_launch_do_not_resolve_missing_test_dependencies(tmp_path):
    env = environment(tmp_path)
    port = reserve_local_port()
    root = make_test_project(tmp_path, port)
    pom = root / "pom.xml"
    original = pom.read_text().replace("<artifactId>preparation</artifactId>",
        "<artifactId>preparation-${flavor}</artifactId>").replace("<properties>", "<properties><flavor>one</flavor>")
    pom.write_text(original.replace("</dependencies>", """
      <dependency><groupId>example.invalid</groupId><artifactId>missing-tests</artifactId>
      <version>1</version><scope>test</scope></dependency></dependencies>"""))

    async def scenario():
        for reopen in (False, True):
            with (tmp_path / "mcp.log").open("a") as log:
                async with open_mcp_session(log, environment=env) as mcp:
                    async def call(tool, **kwargs):
                        return await call_workflow(mcp, tool, dict(project_path=str(root), **kwargs))
                    result = await call("java_compile")
                    assert result["ok"] and result["compiled"] == (0 if reopen else 1), result
                    if not reopen:
                        continue
                    failed = await call("java_compile", scope="test")
                    assert not failed["ok"] and "missing-tests" in str(failed), failed
                    try:
                        app = await call("java_start_app", main_class="example.App", ready_port=port,
                                         launch_options={"jdwp_port": reserve_local_port()})
                        assert app.get("startup_state") == "ready", app
                        with urlopen(f"http://127.0.0.1:{port}", timeout=5) as response:
                            assert response.read() == b"42"
                    finally:
                        await call("java_stop_app")
                    pom.write_text(original)
                    passed = await call("java_run_tests", tests=["example.ReadyTest"])
                    assert passed.get("passed") and passed["tests"] == 1, passed

    anyio.run(scenario)


def test_attaching_a_test_only_reactor_module_does_not_rebuild_main(tmp_path):
    env = environment(tmp_path)
    port = reserve_local_port()
    root = make_test_project(tmp_path, port)
    header = "<project><modelVersion>4.0.0</modelVersion><groupId>example</groupId><version>1</version>"
    (tmp_path / "pom.xml").write_text(header + """<artifactId>reactor</artifactId><packaging>pom</packaging>
        <modules><module>support</module><module>project</module></modules></project>""")
    support = tmp_path / "support"
    helper = support / "src/main/java/support/Helper.java"
    helper.parent.mkdir(parents=True)
    helper.write_text("package support; public class Helper { public static int n(){ return 42; } }")
    (support / "pom.xml").write_text(header + """<artifactId>support</artifactId>
        <properties><maven.compiler.release>11</maven.compiler.release></properties><build><plugins>
        <plugin><artifactId>maven-compiler-plugin</artifactId><version>3.13.0</version></plugin>
        </plugins></build></project>""")
    pom = root / "pom.xml"
    pom.write_text(pom.read_text().replace("</dependencies>", """
        <dependency><groupId>example</groupId><artifactId>support</artifactId>
        <version>1</version><scope>test</scope></dependency></dependencies>"""))
    test = root / "src/test/java/example/ReadyTest.java"
    test.write_text(test.read_text().replace("40+2", "support.Helper.n()"))
    app = root / "src/main/java/example/App.java"
    app.write_text(app.read_text().replace("com.sun.net.httpserver.HttpServer s=",
        'try {Class.forName("support.Helper"); throw new AssertionError();}'
        'catch(ClassNotFoundException expected){} com.sun.net.httpserver.HttpServer s='))

    async def scenario():
        for reopen in (False, True):
            with (tmp_path / "mcp.log").open("a") as log:
                async with open_mcp_session(log, environment=env) as mcp:
                    async def call(tool, **kwargs):
                        return await call_workflow(mcp, tool, dict(project_path=str(root), **kwargs))
                    main = await call("java_compile")
                    assert main.get("compiled") == (0 if reopen else 1), main
                    result = await call("java_run_tests", tests=["example.ReadyTest"])
                    assert result.get("passed") and result["compiled"] == (0 if reopen else 2), result
                    if reopen:
                        continue
                    try:
                        started = await call("java_start_app", main_class="example.App", ready_port=port,
                                             launch_options={"jdwp_port": reserve_local_port()})
                        assert started.get("startup_state") == "ready", started
                        original = helper.read_text()
                        helper.write_text(original.replace("42", "43"))
                        assert (await call("java_compile"))["compiled"] == 0
                        changed = await call("java_run_tests", tests=["example.ReadyTest"])
                        assert changed.get("failed") == 1 and changed["compiled"] == 1, changed
                        helper.write_text(original)
                        assert (await call("java_run_tests", tests=["example.ReadyTest"]))["passed"]
                    finally:
                        await call("java_stop_app")

    anyio.run(scenario)


def _require_kotlin():
    kotlin = Path.home() / ".m2/repository/org/jetbrains/kotlin"
    if not all((kotlin / item / "2.2.20" / f"{item}-2.2.20.jar").is_file()
               for item in ("kotlin-maven-plugin", "kotlin-stdlib")):
        pytest.skip("Requires cached Kotlin Maven plugin and stdlib 2.2.20")


def test_java_body_keeps_prepared_compiler_but_inlined_constant_refreshes_it(tmp_path):
    env = environment(tmp_path)
    _require_kotlin()
    project = make_test_project(tmp_path, reserve_local_port())
    pom = project / "pom.xml"
    pom.write_text(pom.read_text().replace("</dependencies>", """<dependency>
      <groupId>org.jetbrains.kotlin</groupId><artifactId>kotlin-stdlib</artifactId><version>2.2.20</version>
      </dependency></dependencies>""").replace("<plugins>", """<plugins>
      <plugin><groupId>org.jetbrains.kotlin</groupId><artifactId>kotlin-maven-plugin</artifactId>
      <version>2.2.20</version><executions><execution><id>mixed</id>
      <phase>process-resources</phase><goals><goal>compile</goal></goals>
      <configuration><sourceDirs><sourceDir>${project.basedir}/src/main/java</sourceDir>
      <sourceDir>${project.basedir}/other</sourceDir></sourceDirs></configuration>
      </execution></executions></plugin>"""))
    java = project / "src/main/java/example/Number.java"
    java.write_text("package example; public class Number { public static final int N=41; "
                    "@SuppressWarnings(value=\"unused\") public static int add() throws RuntimeException {return 1;} }")
    other = project / "other/Const.kt"
    other.parent.mkdir()
    other.write_text("package example\nobject Const { @JvmStatic fun get() = Number.N }")
    test = project / "src/test/java/example/ReadyTest.java"
    test.write_text(test.read_text().replace("40+2", "Const.get()+Number.add()"))
    log = tmp_path / "mcp.log"

    async def scenario():
        with log.open("w") as stderr:
            async with open_mcp_session(stderr, environment=env) as session:
                async def run():
                    return await call_workflow(session, "java_run_tests", dict(
                        project_path=str(project), tests=["example.ReadyTest"]))
                first = await run()
                assert first.get("passed"), first
                java.write_text(java.read_text().replace("return 1", "return 2"))
                changed = await run()
                assert changed.get("failed") == 1, changed
                assert "reason=preparation_stamps_changed" not in log.read_text()
                java.write_text(java.read_text().replace("N=41", "N=40"))
                refreshed = await run()
                assert refreshed.get("passed"), refreshed
                assert "reason=preparation_stamps_changed" in log.read_text()

    anyio.run(scenario)


@pytest.mark.parametrize("source_dir", ["src/test/kotlin", "kt-tests"])
def test_java_test_can_reference_previous_compiler_after_main_and_reopen(tmp_path, source_dir):
    env = environment(tmp_path)
    _require_kotlin()
    project = make_test_project(tmp_path, reserve_local_port())
    pom = project / "pom.xml"
    pom.write_text(pom.read_text().replace("</dependencies>", """<dependency>
      <groupId>org.jetbrains.kotlin</groupId><artifactId>kotlin-stdlib</artifactId><version>2.2.20</version>
      </dependency></dependencies>""").replace("<plugins>", """<plugins>
      <plugin><groupId>org.jetbrains.kotlin</groupId><artifactId>kotlin-maven-plugin</artifactId>
      <version>2.2.20</version><executions><execution><id>test-kotlin</id>
      <phase>process-test-resources</phase><goals><goal>test-compile</goal></goals>
      <configuration><sourceDirs><sourceDir>${project.basedir}/src/test/kotlin</sourceDir></sourceDirs>
      </configuration></execution></executions></plugin>""".replace("src/test/kotlin", source_dir)))
    other = project / source_dir / "example/Value.kt"
    caller = project / "src/test/java/example/ReadyTest.java"

    async def scenario():
        for reopen in (False, True):
            with (tmp_path / "mcp.log").open("a") as log:
                async with open_mcp_session(log, environment=env) as mcp:
                    async def run():
                        return await call_workflow(mcp, "java_run_tests", {
                            "project_path": str(project), "tests": ["example.ReadyTest"]})
                    if not reopen:
                        main = await call_workflow(mcp, "java_compile", {"project_path": str(project)})
                        assert main["ok"] and main["environment"]["backend"] == "jdt", main
                        empty = await run()
                        assert empty.get("passed") and "post_test" not in empty.get("timing_ms", {}), empty
                        caller.write_text(caller.read_text().replace("40+2", "41+1"))
                        warm = await run()
                        assert warm.get("passed") and "post_test" not in warm.get("timing_ms", {}), warm
                        other.parent.mkdir(parents=True)
                        other.write_text("package example\nobject Value { @JvmStatic fun get() = 42 }")
                        caller.write_text(caller.read_text().replace("41+1", "Value.get()"))
                    result = await run()
                    assert result.get("passed") and result["environment"]["backend"] == "maven_native", result
                    if reopen:
                        assert result["compiled"] == 0
                        other.write_text(other.read_text().replace("42", "43"))
                        changed = await run()
                        assert changed.get("failed") == 1, changed
                        other.unlink()
                        removed = await run()
                        assert not removed["ok"] and "Value" in str(removed), removed
                        other.write_text("package example\nobject Value { @JvmStatic fun get() = 42 }")
                        assert (await run()).get("passed")
    anyio.run(scenario)


@pytest.mark.parametrize("phase", ["process-resources", "compile"])
def test_maven_compiler_before_javac_owns_only_its_classes(tmp_path, phase):
    env = environment(tmp_path)
    root = tmp_path / "reactor"
    _, plugin, app, expected = _reactor(root, False)
    plugin.write_text("""package tools;
import org.apache.maven.plugin.AbstractMojo;
import org.apache.maven.plugin.MojoExecutionException;
import org.apache.maven.plugins.annotations.*;
@Mojo(name="compile")
public class Generate extends AbstractMojo {
 @Parameter(defaultValue="${project.build.outputDirectory}") java.io.File outputDir;
 @Parameter(defaultValue="${project.basedir}/model.txt") java.io.File model;
 public void execute() throws MojoExecutionException {
  try {
   if (!model.isFile()) return;
   String value=java.nio.file.Files.readString(model.toPath());
   java.nio.file.Path source=java.nio.file.Files.createTempDirectory("model").resolve("Generated.java");
   try {
    java.nio.file.Files.writeString(source,"package fixture; public class Generated {public static int get(){return "+value+";}}"
      + " class Late {static int get(){return "+value+";}}");
    int code=javax.tools.ToolProvider.getSystemJavaCompiler().run(null,null,null,
        "--release","11","-d",outputDir.toString(),source.toString());
    if(code!=0) throw new Exception("compile failed");
    java.nio.file.Files.writeString(outputDir.toPath().resolve("compiler.index"), value);
   } finally { java.nio.file.Files.delete(source); java.nio.file.Files.delete(source.getParent()); }
  } catch(Exception e){throw new MojoExecutionException("model failed",e);}
 }
}""")
    module = root / "app"
    pom = module / "pom.xml"
    pom.write_text(pom.read_text().replace("<goals><goal>emit</goal>",
        f"<phase>{phase}</phase><goals><goal>compile</goal>").replace("</plugins>", """
        <plugin><artifactId>maven-compiler-plugin</artifactId><executions>
        <execution><id>default-compile</id><phase>none</phase></execution>
        <execution><id>java-pass</id><phase>compile</phase><goals><goal>compile</goal></goals></execution>
        </executions></plugin></plugins>"""))
    model = module / "model.txt"
    model.write_text("11")
    resource = module / "src/main/resources/ordinary.txt"
    resource.parent.mkdir(parents=True, exist_ok=True)
    resource.write_text("resource")
    app.write_text(app.read_text().replace("String.valueOf(value())",
        'String.valueOf(e.getRequestURI().getPath().equals("/late") ? Late.get() : value())'))
    port = reserve_local_port()

    def observe(route=""):
        with urlopen(f"http://127.0.0.1:{port}/{route}", timeout=5) as response:
            return response.read().decode()

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as log:
            async with open_mcp_session(log, environment=env) as mcp:
                async def call(tool, **kwargs):
                    return await call_workflow(mcp, tool, dict(project_path=str(module), **kwargs))
                ready = await call("java_compile")
                assert ready.get("ok") and ready["environment"]["backend"] == "jdt", ready
                assert (await call("java_compile"))["compiled"] == 0
                assert (await call("java_run_tests", tests=["fixture.AppTest"])).get("passed")
                try:
                    start = await call("java_start_app", main_class="fixture.App", ready_port=port,
                        launch_options={"app_args": [str(port)], "jdwp_port": reserve_local_port()})
                    assert start.get("ok") and observe() == "11", start
                    # Native builds can rewrite the compiler's metadata. Only
                    # the private compiler output and regular resources matter.
                    classes = module / "target/classes"
                    (classes / "compiler.index").write_text("rewritten by native tools")
                    app.write_text(app.read_text().replace("+ 0;", "+ 1;"))
                    delta = await call("java_apply_changes")
                    assert delta.get("applied") and observe() == "12", delta
                    assert "reason=preparation_stamps_changed" not in (tmp_path / "mcp.log").read_text()
                    (classes / "ordinary.txt").unlink()
                    assert (await call("java_compile"))["ok"]
                    assert (classes / "ordinary.txt").read_text() == "resource"
                    model.write_text("18")
                    expected.write_text("19")
                    changed = await call("java_run_tests", tests=["fixture.AppTest"])
                    assert changed.get("passed"), changed
                    assert observe("late") == "11"
                    restart = await call("java_restart_app")
                    assert restart.get("ok") and observe() == "19" and observe("late") == "18", restart
                finally:
                    await call("java_stop_app")
                model.unlink()
                failed = await call("java_compile")
                assert not failed.get("ok") and "Generated" in str(failed), failed

    anyio.run(scenario)
