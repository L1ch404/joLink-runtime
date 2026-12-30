import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

from jolink_runtime.launch.jdt_compile_session import (
    JdtCompileError,
    select_target_system_home,
)
from jolink_runtime.launch.maven import MavenBuildSystemAdapter
from jolink_runtime.launch.maven_compile_scope import (
    compiler_parameters,
    compiler_scope,
    probe_compiler_scope,
)


@pytest.mark.parametrize("test", [False, True])
@pytest.mark.parametrize("reverse", [False, True])
def test_compile_tasks_never_take_defaults_from_a_sibling(tmp_path, test, reverse):
    from jolink_runtime.launch.maven_module_world import _compiler_tasks

    # Deliberately different from both executions: the module summary isn't
    # a compiler invocation and must not be used to fill in missing fields.
    settings = dict(declared_release=8, enable_preview=True, processor_entries=["wrong.jar"],
                    processor_names=["wrong.Processor"], lombok_entries=["wrong.jar"],
                    add_exports=["stale"], patch_module="stale", module_path=["old"])
    module = dict(settings, module_root=str(tmp_path), source_roots=[], test_source_roots=[],
                  test_compiler=settings)
    jdk = SimpleNamespace(home=tmp_path, compiler_major_version=17)
    common = dict(generated=None, jdkSource="build_jdk", executable=None, output=str(tmp_path/"out"),
                  roots=[str(tmp_path/"src")])
    flags = dict(common, id="flags", source="17", target="17", release="17",
                 processing={"explicitProcessorNames": ["example.Gen"]},
                 configuration="""<configuration><enablePreview>true</enablePreview><compilerArgs>
<arg>--add-exports=x/a=ALL-UNNAMED</arg><arg>--add-reads=x=y</arg><arg>--add-modules=x</arg>
<arg>--patch-module=x=patch</arg><arg>--module-path=lib</arg></compilerArgs></configuration>""")
    plain = dict(common, id="plain", source="11", target="11", release="", configuration="<configuration/>")
    passes = [plain, flags] if reverse else [flags, plain]
    prefix = "testCompiler" if test else "compiler"
    snapshot = {prefix+"Passes": passes, "defaultSourceEncoding": "UTF-8"}
    _compiler_tasks(module, snapshot, ET.fromstring("<project/>"), jdk, set())
    tasks = {task["id"]: task for task in module["compile_tasks"]}
    assert list(tasks) == [p["id"] for p in passes]
    rich, simple = tasks["flags"], tasks["plain"]
    assert rich["declared_release"] == 17 and rich["enable_preview"]
    assert rich["processor_names"] == ["example.Gen"]
    assert rich["add_modules"] == ["x"] and rich["add_reads"] == ["x=y"]
    assert rich["add_exports"] == ["x/a=ALL-UNNAMED"]
    assert rich["patch_module"] == "x" and rich["patch_paths"] == [str(tmp_path/"patch")]
    assert rich["module_path"] == [str(tmp_path/"lib")]
    assert simple["declared_release"] is None and not simple["enable_preview"]
    assert simple["source_level"] == simple["target_level"] == 11
    assert simple["patch_module"] is None
    for field in ("module_path", "patch_paths", "add_exports", "add_reads", "add_modules",
                  "lombok_entries", "processor_entries", "processor_names"):
        assert simple[field] == []


@pytest.mark.parametrize(("source", "target", "native"), [(6, 6, True), (7, 8, True), (8, 8, False)])
def test_maven_levels_are_not_replaced_to_fit_ecj(source, target, native):
    project = ET.fromstring(f"<project><properties><maven.compiler.source>1.{source}</maven.compiler.source>"
                            f"<maven.compiler.target>1.{target}</maven.compiler.target></properties></project>")
    jdk = SimpleNamespace(compiler_major_version=8, major_version=8)
    model = MavenBuildSystemAdapter()._compiler_model(project, build_jdk=jdk, runtime_jdk=jdk)
    assert (model["source_level"], model["target_level"], model["native_legacy"]) == (source, target, native)


def test_scope_preserves_main_and_applies_test_execution_and_properties():
    project = ET.fromstring("""<project><properties>
<maven.compiler.release>8</maven.compiler.release>
<maven.compiler.testRelease>11</maven.compiler.testRelease>
<project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
</properties><build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId>
<configuration><parameters>false</parameters><encoding>ISO-8859-1</encoding></configuration>
<executions><execution><id>default-testCompile</id><configuration>
<encoding>UTF-8</encoding><parameters>true</parameters>
</configuration></execution></executions>
</plugin></plugins></build></project>""")
    original = ET.tostring(project)
    maven = MavenBuildSystemAdapter()
    jdk = SimpleNamespace(compiler_major_version=11, major_version=11)
    main = compiler_scope(project)
    test = compiler_scope(project, test=True, configuration="""<configuration>
<encoding>UTF-8</encoding><parameters>true</parameters></configuration>""")
    assert (
        maven._compiler_model(main, build_jdk=jdk, runtime_jdk=jdk)["target_level"] == 8
    )
    assert (
        maven._compiler_model(test, build_jdk=jdk, runtime_jdk=jdk)["target_level"]
        == 11
    )
    assert maven._source_encoding(main) == "ISO-8859-1"
    assert maven._source_encoding(test) == "UTF-8"
    assert compiler_parameters(main) is False
    assert compiler_parameters(test) is True
    assert ET.tostring(project) == original


@pytest.mark.parametrize("namespaced", [False, True])
def test_selected_execution_does_not_merge_disabled_or_other_execution_fields(namespaced):
    namespace = ' xmlns="http://maven.apache.org/POM/4.0.0"' if namespaced else ""
    project = ET.fromstring(f'''<project{namespace}><properties>
<maven.compiler.source>8</maven.compiler.source><maven.compiler.target>8</maven.compiler.target>
<project.build.sourceEncoding>UTF-8</project.build.sourceEncoding></properties>
<build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId>
<configuration><parameters>false</parameters></configuration>
<executions><execution><id>default-compile</id><phase>none</phase>
<configuration><release>17</release><encoding>ISO-8859-1</encoding><parameters>true</parameters>
<compilerArgs><arg>-Xplugin:Disabled</arg></compilerArgs></configuration></execution>
<execution><id>chosen</id><goals><goal>compile</goal></goals><phase>compile</phase>
<configuration><source>8</source><target>8</target></configuration></execution>
<execution><id>later</id><goals><goal>compile</goal></goals><phase>package</phase>
<configuration><release>21</release></configuration></execution></executions>
</plugin></plugins></build></project>''')
    original = ET.tostring(project)
    maven = MavenBuildSystemAdapter()
    jdk = SimpleNamespace(compiler_major_version=17, major_version=17)
    # Explicit input is the complete selected config exported by Maven, not a
    # patch to merge with every declaration bearing the same goal.
    selected = '<configuration><source>8</source><target>8</target><parameters>false</parameters></configuration>'
    for configuration in (selected, None):
        scoped = compiler_scope(project, configuration=configuration)
        model = maven._compiler_model(scoped, build_jdk=jdk, runtime_jdk=jdk)
        assert model["source_level"] == model["target_level"] == 8
        assert compiler_parameters(scoped) is False
        assert maven._source_encoding(scoped) == "UTF-8"
        plugin = maven._find_build_plugin(scoped, "maven-compiler-plugin")
        assert plugin.find("{*}executions") is None
        assert not maven._compiler_argument_profile(maven._compiler_configurations(plugin)).decisions
    assert ET.tostring(project) == original


def test_test_release_configuration_precedes_property():
    project = ET.fromstring("""<project><properties><maven.compiler.testRelease>8</maven.compiler.testRelease></properties>
<build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId><configuration>
<release>8</release><testRelease>11</testRelease></configuration></plugin></plugins></build></project>""")
    scoped = compiler_scope(project, test=True)
    assert (
        scoped.findtext("./{*}build/{*}plugins/{*}plugin/{*}configuration/{*}release")
        == "11"
    )


def test_java_level_beyond_compiler_range_is_not_a_missing_jdk(tmp_path):
    with pytest.raises(JdtCompileError) as error:
        select_target_system_home((tmp_path,), 27)
    assert error.value.error_code == "JDT_TARGET_PLATFORM_UNSUPPORTED"


@pytest.mark.parametrize(("properties", "expected_main", "expected_test"), [
    ("", "GBK", "UTF-16"),
    ("<project.build.sourceEncoding>ISO-8859-1</project.build.sourceEncoding>",
     "ISO-8859-1", "UTF-16"),
])
def test_probe_platform_encoding_is_a_default_not_an_override(properties, expected_main, expected_test):
    pom = ET.fromstring(f"<project><properties>{properties}</properties></project>")
    snapshot = {"defaultSourceEncoding": "GBK", "compilerConfiguration": "<configuration/>",
                "testCompilerConfiguration": "<configuration><testEncoding>UTF-16</testEncoding></configuration>"}
    adapter = MavenBuildSystemAdapter()
    for test, expected in ((False, expected_main), (True, expected_test)):
        assert adapter._source_encoding(probe_compiler_scope(pom, snapshot, test=test)) == expected
