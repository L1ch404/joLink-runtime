"""Isolate a processor with a real javac dependency without losing JavaBuilder."""
import os
import subprocess
import zipfile
from pathlib import Path
from urllib.request import urlopen

import anyio
import pytest
from java_support import call_workflow, open_mcp_session, reserve_local_port
from test_java_compile import environment
from test_build_configuration_mcp import project_fixture


@pytest.mark.mcp_java_e2e
@pytest.mark.parametrize("system", ["maven", "gradle"])
@pytest.mark.parametrize("uses_trees", [False, True])
def test_javac_only_source_generator_reuses_and_retires_outputs(tmp_path, system, uses_trees):
    env = environment(tmp_path)
    tool = tmp_path / "Names.java"
    tool.write_text("""import java.util.Set;
import javax.annotation.processing.*;
import javax.lang.model.element.*;
@SupportedAnnotationTypes("*")
public class Names extends AbstractProcessor {
 public boolean process(Set<? extends TypeElement> annotations, RoundEnvironment round) {
  for (Element e : round.getRootElements()) {
   if(!e.getSimpleName().toString().startsWith("Input")) continue;
   if(!processingEnv.getClass().getName().startsWith("com.sun.tools.javac."))
    throw new IllegalStateException("requires javac");
   int v = 42;
   String name = "From" + e.getSimpleName();
   try (java.io.Writer w = processingEnv.getFiler().createSourceFile("example."+name).openWriter()) {
    w.write("package example; public class "+name+" { public static int n(){return "+v+";} }");
   } catch (Exception error) { throw new RuntimeException(error); }
  }
  return false;
 }
}""")
    if uses_trees:
        tool.write_text(tool.read_text().replace("int v = 42;", """
   String tree = com.sun.source.util.Trees.instance(processingEnv).getTree(e).toString();
   int v = tree.contains("return 39;") ? 39 : 42;"""))
    subprocess.run([Path(env["JAVA_HOME"]) / "bin" / ("javac.exe" if os.name == "nt" else "javac"),
                    "-proc:none", tool], check=True)
    jar = tmp_path / "names.jar"
    with zipfile.ZipFile(jar, "w") as archive:
        archive.write(tool.with_suffix(".class"), "Names.class")
        archive.writestr("META-INF/services/javax.annotation.processing.Processor", "Names\n")
    project, _, build, app, port = project_fixture(tmp_path, system, False)
    if system == "maven":
        build.write_text(build.read_text().replace("</dependencies>", f"""
        <dependency><groupId>tools</groupId><artifactId>names</artifactId><version>1</version>
        <scope>system</scope><systemPath>{jar.as_posix()}</systemPath></dependency></dependencies>"""))
    else:
        build.write_text(build.read_text()+f"\ndependencies {{ annotationProcessor files('{jar.as_posix()}') }}\n")
    src = project / "src/main/java/example"
    (src / "InputA.java").write_text("package example; class InputA {}")
    second = src / "InputB.java"
    second.write_text("package example; class InputB { int k(){return 42;} }")
    app.write_text(app.read_text().replace("Character.toString((char)s.read())", "String.valueOf(FromInputA.n())"))
    test = project / "src/test/java/example/ReadyTest.java"
    test.write_text(test.read_text().replace('System.getProperty("expected"),App.value()', "42,FromInputB.n()"))
    log = tmp_path / "mcp.log"
    async def scenario():
        for reopen in (False, True):
            with log.open("a") as stderr:
                async with open_mcp_session(stderr, environment=env) as session:
                    async def call(tool, **options):
                        return await call_workflow(session, tool, dict(project_path=str(project), **options))
                    selected = dict(tests=["example.ReadyTest"])
                    if system == "gradle" and not reopen:
                        try:
                            first = await call("java_start_app", main_class="example.App", ready_port=port,
                                               launch_options={"jdwp_port": reserve_local_port()})
                            assert first.get("startup_state") == "ready", first
                            assert first["environment"]["backend"] == "jdt", first
                        finally:
                            await call("java_stop_app")
                    result = await call("java_run_tests", **selected)
                    assert result.get("passed") and result["environment"]["backend"] == "jdt", result
                    assert log.read_text().count("javac.processing.generated") == 1
                    if not reopen:
                        continue
                    assert result["compiled"] == 0
                    if uses_trees:
                        second.write_text(second.read_text().replace("return 42;", "return 39;"))
                        changed = await call("java_run_tests", **selected)
                        assert changed.get("failed") == 1 and "39" in str(changed), changed
                        assert changed["compiled"] == 2, changed  # InputB and FromInputB, not a new workspace
                        second.write_text(second.read_text().replace("return 39;", "return 42;"))
                        restored = await call("java_run_tests", **selected)
                        assert restored["passed"] and restored["compiled"] == 2, restored
                        assert (await call("java_run_tests", **selected))["compiled"] == 0
                    try:
                        started = await call("java_start_app", main_class="example.App", ready_port=port,
                                             launch_options={"jdwp_port": reserve_local_port()})
                        assert started.get("startup_state") == "ready", started
                        app.write_text(app.read_text().replace("FromInputA.n()", "FromInputA.n()+1"))
                        assert (await call("java_compile"))["compiled"] == 1
                        assert log.read_text().count("javac.processing.generated") == (4 if uses_trees else 1)
                        for tool_name in ("java_apply_changes", "java_restart_app"):
                            updated = await call(tool_name)
                            assert updated["compiled"] == 0 and updated["environment"]["backend"] == "jdt", updated
                            with urlopen(f"http://127.0.0.1:{port}", timeout=4) as response:
                                assert response.read() == b"43"
                    finally:
                        await call("java_stop_app")
                    second.unlink()
                    removed = await call("java_run_tests", **selected)
                    assert not removed["ok"] and "FromInputB" in str(removed), removed
                    assert "runner" not in removed.get("timing_ms", {})
                    (src / "InputC.java").write_text("package example; class InputC {}")
                    test.write_text(test.read_text().replace("FromInputB", "FromInputC"))
                    restored = await call("java_run_tests", **selected)
                    assert restored.get("passed") and restored["environment"]["backend"] == "jdt", restored

    anyio.run(scenario)
