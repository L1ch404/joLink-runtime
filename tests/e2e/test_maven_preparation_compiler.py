"""An early Java compiler is a producer for generation, not the final compiler."""
from urllib.request import urlopen

import anyio
import pytest

from java_support import call_workflow, open_mcp_session, reserve_local_port
from test_java_compile import environment
from test_mcp_runtime_preparation import make_test_project


@pytest.mark.mcp_java_e2e
@pytest.mark.parametrize("producer", ["ant", "dependency"])
def test_only_early_property_producers_supply_test_arguments(tmp_path, producer):
    env = environment(tmp_path)
    project = make_test_project(tmp_path, reserve_local_port())
    pom = project / "pom.xml"
    export = str(producer == "ant").lower()
    producers = f"""<plugin><artifactId>maven-antrun-plugin</artifactId><version>3.1.0</version>
      <executions><execution><id>inputs</id><phase>validate</phase><goals><goal>run</goal></goals>
      <configuration><exportAntProperties>{export}</exportAntProperties>
      <target><property name="flag" value="present"/></target></configuration></execution>
      <execution><id>unrelated</id><phase>initialize</phase><goals><goal>run</goal></goals>
      <configuration><target><fail message="not a property producer"/></target></configuration>
      </execution></executions></plugin>"""
    if producer == "dependency":
        producers += """<plugin><artifactId>maven-dependency-plugin</artifactId><version>3.6.1</version>
          <executions><execution><phase>initialize</phase><goals><goal>properties</goal></goals>
          </execution></executions></plugin>"""
    pom.write_text(pom.read_text().replace("</plugins>", producers + """
      <plugin><artifactId>maven-surefire-plugin</artifactId><version>3.2.5</version>
      <configuration><argLine>-Djar="${junit:junit:jar}" -Dflag=${flag}</argLine></configuration>
      </plugin></plugins>"""))
    test = project / "src/test/java/example/ReadyTest.java"
    test.write_text("""package example; public class ReadyTest {
      @org.junit.Test public void actual() {
        org.junit.Assert.assertTrue(new java.io.File(System.getProperty("jar")).isFile());
        org.junit.Assert.assertEquals(EXPORT, "present".equals(System.getProperty("flag")));
      }
    }""".replace("EXPORT", export))

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as log:
            async with open_mcp_session(log, environment=env) as session:
                r = await call_workflow(session, "java_run_tests",
                                        dict(project_path=str(project), tests=["example.ReadyTest"]))
                assert r.get("passed") and r["environment"]["backend"] == "jdt", r

    anyio.run(scenario)


@pytest.mark.mcp_java_e2e
def test_processing_only_followup_consumes_jdt_output_and_produced_properties(tmp_path):
    env = environment(tmp_path)
    port = reserve_local_port()
    root = make_test_project(tmp_path, port)
    pom = root / "pom.xml"
    pom.write_text(pom.read_text().replace("</plugin></plugins>", """
      <executions><execution><id>index</id><goals><goal>compile</goal><goal>testCompile</goal></goals>
      <configuration><proc>only</proc><annotationProcessors><processor>example.Index</processor>
      </annotationProcessors><compilerArgs><arg>-Avalue=${tag.majorVersion}</arg></compilerArgs>
      </configuration></execution></executions></plugin>
      <plugin><groupId>org.codehaus.mojo</groupId><artifactId>build-helper-maven-plugin</artifactId>
      <version>3.6.1</version><executions><execution><goals><goal>parse-version</goal></goals>
      <configuration><propertyPrefix>tag</propertyPrefix></configuration>
      </execution></executions></plugin></plugins>"""))
    src = root / "src/main/java/example"
    (src / "Index.java").write_text("""package example;
import javax.annotation.processing.*;
import javax.lang.model.element.*;
@SupportedAnnotationTypes("*") @SupportedOptions("value")
public class Index extends AbstractProcessor {
 public boolean process(java.util.Set<? extends TypeElement> types, RoundEnvironment round) {
   for(Element e:round.getRootElements()) {
     try(java.io.Writer w=processingEnv.getFiler().createResource(javax.tools.StandardLocation.CLASS_OUTPUT,
             "", "META-INF/"+e.getSimpleName()+".idx").openWriter()){
       w.write(processingEnv.getOptions().get("value"));
     } catch(Exception x){ throw new RuntimeException(x); }
   }
   return true;
 }
}""")
    app = src / "App.java"
    app.write_text(app.read_text().replace('"42".getBytes("UTF-8")',
        'App.class.getResourceAsStream("/META-INF/App.idx").readAllBytes()'))
    (root / "src/test/java/example/ReadyTest.java").write_text("""package example;
public class ReadyTest { @org.junit.Test public void check() throws Exception {
 for (String name : new String[]{"App","ReadyTest"})
   org.junit.Assert.assertEquals(49, getClass().getResourceAsStream("/META-INF/"+name+".idx").read());
}}""")

    async def scenario():
        with (tmp_path / "log").open("w") as log:
            async with open_mcp_session(log, environment=env) as session:
                async def call(tool, **options):
                    return await call_workflow(session, tool, dict(project_path=str(root), **options))
                selected = dict(tests=["example.ReadyTest"])
                first = await call("java_run_tests", **selected)
                assert first.get("passed") and first["environment"]["backend"] == "jdt", first
                again = await call("java_run_tests", **selected)
                assert again.get("passed") and "post_test" not in again["timing_ms"]
                try:
                    started = await call("java_start_app", main_class="example.App", ready_port=port,
                                         launch_options={"jdwp_port": reserve_local_port()})
                    assert started.get("startup_state") == "ready", started
                    with urlopen(f"http://127.0.0.1:{port}", timeout=4) as response:
                        assert response.read() == b"1"
                finally:
                    await call("java_stop_app")

    anyio.run(scenario)


@pytest.mark.mcp_java_e2e
def test_filtered_generator_then_normal_compilation(tmp_path):
    env = environment(tmp_path)
    port = reserve_local_port()
    project = make_test_project(tmp_path, port)
    pom = project / "pom.xml"
    pom.write_text(pom.read_text().replace("</plugin></plugins>", """
      <executions><execution><id>tools</id><phase>process-sources</phase>
      <goals><goal>compile</goal></goals><configuration>
      <includes><include>**/Emitter.java</include></includes></configuration></execution>
      </executions></plugin>
      <plugin><groupId>org.codehaus.mojo</groupId><artifactId>exec-maven-plugin</artifactId>
      <version>3.8.0</version><executions><execution><phase>generate-resources</phase>
      <goals><goal>java</goal></goals><configuration><mainClass>example.Emitter</mainClass>
      <arguments><argument>${project.build.directory}/generated</argument></arguments>
      </configuration></execution></executions></plugin>
      <plugin><groupId>org.codehaus.mojo</groupId><artifactId>build-helper-maven-plugin</artifactId>
      <version>3.6.1</version><executions><execution><phase>generate-resources</phase>
      <goals><goal>add-source</goal></goals><configuration><sources>
      <source>${project.build.directory}/generated</source></sources></configuration>
      </execution></executions></plugin></plugins>"""))
    src = project / "src/main/java/example"
    tool = src / "Emitter.java"
    tool.write_text("""package example; import java.nio.file.*;
public class Emitter {
 public static void main(String[] args) throws Exception {
  Path root=Files.createDirectories(Paths.get(args[0]));
  Files.write(root.resolve("Generated.java"),
   "package example; class Generated {static int value(){return 42;}}".getBytes("UTF-8"));
 }
}""")
    app = src / "App.java"
    app.write_text(app.read_text().replace('"42".getBytes', 'String.valueOf(Generated.value()).getBytes'))
    test = project / "src/test/java/example/ReadyTest.java"
    test.write_text(test.read_text().replace("40+2", "Generated.value()"))

    def body():
        with urlopen(f"http://127.0.0.1:{port}", timeout=4) as response:
            return response.read()

    async def scenario():
        with (tmp_path / "log").open("w") as stderr:
            async with open_mcp_session(stderr, environment=env) as session:
                async def call(name, **options):
                    return await call_workflow(session, name, dict(project_path=str(project), **options))
                first = await call("java_compile")
                assert first.get("ok") and first["environment"]["backend"] == "jdt", first
                app.write_text(app.read_text().replace("Generated.value()", "Generated.value()+0"))
                edit = await call("java_compile")
                assert edit["compiled"] == 1 and edit["environment"]["probe_cache_reused"], edit
                selected = dict(tests=["example.ReadyTest"])
                check = await call("java_run_tests", **selected)
                assert check.get("passed") and check["environment"]["backend"] == "jdt", check
                try:
                    start = await call("java_start_app", main_class="example.App", ready_port=port,
                                       launch_options={"jdwp_port": reserve_local_port()})
                    assert start["startup_state"] == "ready" and body() == b"42", start
                    tool.write_text(tool.read_text().replace("return 42", "return 43"))
                    changed = await call("java_run_tests", **selected)
                    assert changed.get("failed") == 1 and body() == b"42", changed
                    restart = await call("java_restart_app")
                    assert restart["ok"] and body() == b"43", restart
                finally:
                    await call("java_stop_app")

    anyio.run(scenario)
