"""A legacy JAR may overlap a JDK package and still supply required code elsewhere."""
from pathlib import Path
import subprocess
import sys
from urllib.request import urlopen
from zipfile import ZipFile

import anyio
import pytest

from java_support import call_workflow, open_mcp_session, reserve_local_port
from test_build_configuration_mcp import project_fixture
from test_java_compile import environment


def _maven_library(config, target):
    config.write_text(config.read_text().replace(">8</maven.compiler.", f">{target}</maven.compiler.").replace(
        "</dependencies>", """<dependency><groupId>legacy</groupId><artifactId>api</artifactId>
        <version>1</version><scope>system</scope><systemPath>${project.basedir}/legacy.jar</systemPath>
        </dependency></dependencies>"""))


def _legacy_jar(root, javac, package, *, multi_release=False):
    files = []
    for name, text in {
        "LegacyOnly": f"package {package}; public class LegacyOnly {{}}",
        "Library": 'package legacy; public class Library { public static final String VALUE = "A"; }',
    }.items():
        source = root / (name + ".java")
        source.write_text(text)
        files.append(source)
    classes = root / "old-classes"
    subprocess.run([javac, "--release", "8", "-d", classes, *files], check=True)
    with ZipFile(root / "legacy.jar", "w") as archive:
        if multi_release:
            archive.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\r\nMulti-Release: true\r\n\r\n")
        for path in classes.rglob("*.class"):
            name = path.relative_to(classes).as_posix()
            if multi_release and path.stem == "LegacyOnly":
                name = "META-INF/versions/17/" + name
            archive.write(path, name)


@pytest.mark.mcp_java_e2e
@pytest.mark.parametrize("system,package,symbol,mode", [
    ("maven", "org.w3c.dom", "Document", "plain"),
    ("gradle", "org.xml.sax", "ContentHandler", "directory"),
    ("maven", "org.xml.sax", "ContentHandler", "release11"),
    ("maven", "org.w3c.dom", "Document", "exports"),
    ("gradle", "org.w3c.dom", "Document", "exports"),
    ("maven", "org.xml.sax", "ContentHandler", "reads"),
    ("gradle", "org.xml.sax", "ContentHandler", "modules"),
    ("gradle", "org.w3c.dom", "Document", "multi-release"),
])
def test_platform_package_wins_without_dropping_classpath_jar(tmp_path, system, package, symbol, mode):
    env = environment(tmp_path)
    project, _, config, source, port = project_fixture(tmp_path, system, False)
    javac = Path(env["JAVA_HOME"]) / ("bin/javac.exe" if sys.platform == "win32" else "bin/javac")
    _legacy_jar(project, javac, package, multi_release=mode == "multi-release")
    library = "old-classes" if mode == "directory" else "legacy.jar"
    flags = {
        "exports": "--add-exports=java.base/sun.nio.ch=ALL-UNNAMED",
        "reads": "--add-reads=java.xml=ALL-UNNAMED",
        "modules": "--add-modules=java.sql",
    }
    flag = flags.get(mode)
    level = "11" if mode == "multi-release" else "17"
    if system == "maven":
        _maven_library(config, 17)
        if flag:
            config.write_text(config.read_text().replace("3.13.0</version></plugin>",
                f"3.13.0</version><configuration><compilerArgs><arg>{flag}</arg></compilerArgs></configuration></plugin>"))
        if mode == "release11":
            config.write_text(config.read_text().replace("<properties>",
                "<properties><maven.compiler.release>11</maven.compiler.release>"))
    else:
        build = config.read_text().replace("='8'", "='17'").replace("sourceCompatibility='17'", f"sourceCompatibility='{level}'")
        build += f"\ndependencies {{ implementation files('{library}') }}\n"
        if flag:
            build += f"tasks.withType(JavaCompile).configureEach {{ options.compilerArgs.add('{flag}') }}\n"
        config.write_text(build)

    export_use = "private sun.nio.ch.DirectBuffer buffer;" if mode == "exports" else ""

    def program(name, value):
        source.write_text(f"""package example;
import {package}.{name};
public class App {{
 {export_use}
 public static String value() {{
    if (!"java.xml".equals({name}.class.getModule().getName())) throw new AssertionError();
    return {value};
 }}
 public static void main(String[] args) throws Exception {{
    var server = com.sun.net.httpserver.HttpServer.create(new java.net.InetSocketAddress("127.0.0.1", {port}),0);
    server.createContext("/", e -> {{
        byte[] b = value().getBytes(); e.sendResponseHeaders(200, b.length);
        e.getResponseBody().write(b); e.close();
    }}); server.start();
 }}
}}""")

    def native():
        args = ["--release", "11"] if mode == "release11" else ["-source", level, "-target", "17"]
        if flag:
            args.append(flag)
        return subprocess.run([javac, *args, "-d", tmp_path / "control", "-classpath", project / library, source],
                              capture_output=True, text=True)

    def body():
        with urlopen(f"http://127.0.0.1:{port}", timeout=4) as reply:
            return reply.read()

    # A system-scoped Maven JAR is compile/test-only. Its constant must
    # still be visible to the compiler next to the overlapping package.
    program(symbol, "legacy.Library.VALUE")
    result = native()
    assert not result.returncode, result.stderr

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as log:
            async with open_mcp_session(log, environment=env) as mcp:
                async def call(tool, **kw):
                    return await call_workflow(mcp, tool, dict(project_path=str(project), **kw))

                main = await call("java_compile")
                assert main.get("ok") and main["environment"]["backend"] == "jdt", main
                tests = await call("java_run_tests", tests=["example.ReadyTest"])
                assert tests.get("passed") and tests["environment"]["backend"] == "jdt", tests
                try:
                    start = await call("java_start_app", main_class="example.App", ready_port=port,
                                       launch_options={"jdwp_port": reserve_local_port()})
                    assert start["ok"] and start["environment"]["backend"] == "jdt" and body() == b"A", start
                    program(symbol, '"B"')
                    assert (await call("java_compile"))["compiled"] == 1
                    assert body() == b"A"
                    hot = await call("java_apply_changes")
                    assert hot["pid"] == start["pid"] and hot["compiled"] == 0 and body() == b"B", hot
                    restart = await call("java_restart_app")
                    assert restart["pid"] != start["pid"] and body() == b"B", restart
                finally:
                    await call("java_stop_app")
                # A type present only in the shadowed package is not visible to javac.
                program("LegacyOnly", '"B"')
                bad = native()
                assert bad.returncode and "LegacyOnly" in bad.stderr
                failed = await call("java_compile")
                assert not failed["ok"] and "LegacyOnly" in str(failed), failed
    anyio.run(scenario)


@pytest.mark.mcp_java_e2e
def test_java8_classpath_keeps_legacy_package_members(tmp_path):
    env = environment(tmp_path)
    project, _, _, source, _ = project_fixture(tmp_path, "maven", False)
    javac = Path(env["JAVA_HOME"]) / ("bin/javac.exe" if sys.platform == "win32" else "bin/javac")
    _legacy_jar(project, javac, "org.xml.sax")
    _maven_library(project / "pom.xml", 8)
    source.write_text("package example; public class App { org.xml.sax.LegacyOnly fromJar; }")
    subprocess.run([javac, "--release", "8", "-d", tmp_path / "control", "-classpath",
                    project / "legacy.jar", source], check=True)

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as log:
            async with open_mcp_session(log, environment=env) as mcp:
                main = await call_workflow(mcp, "java_compile", {"project_path": str(project)})
                assert main.get("ok") and main["environment"]["backend"] == "jdt", main
    anyio.run(scenario)


@pytest.mark.mcp_java_e2e
def test_upstream_java8_project_cannot_extend_java17_platform_package(tmp_path):
    env = environment(tmp_path)
    root, app, _, source, port = project_fixture(tmp_path, "maven", True)
    legacy = root / "lib/src/main/java/org/w3c/dom/LegacyOnly.java"
    legacy.parent.mkdir(parents=True)
    legacy.write_text("package org.w3c.dom; public class LegacyOnly {}")
    pom = app / "pom.xml"
    pom.write_text(pom.read_text().replace("<dependencies>",
        "<properties><maven.compiler.source>17</maven.compiler.source>"
        "<maven.compiler.target>17</maven.compiler.target></properties><dependencies>"))
    original = source.read_text()

    async def scenario():
        with (tmp_path / "mcp.log").open("w") as log:
            async with open_mcp_session(log, environment=env) as session:
                for name in ("Document", "LegacyOnly", "Document"):
                    source.write_text(original.replace("package example;", f"package example; import org.w3c.dom.{name};")
                        .replace("if(Library.VALUE", f"if({name}.class.getName().isEmpty()) throw new AssertionError(); if(Library.VALUE"))
                    native = subprocess.run(["mvn", "-o", "test-compile"], cwd=root, env=env, capture_output=True)
                    expected = name == "Document"
                    assert (native.returncode == 0) == expected, native.stdout[-1000:]
                    main = await call_workflow(session, "java_compile", {"project_path": str(app)})
                    assert main["ok"] == expected and main["environment"]["backend"] == "jdt", main
                    if not expected:
                        assert "LegacyOnly" in str(main)
                    test = await call_workflow(session, "java_run_tests", {
                        "project_path": str(app), "tests": ["example.ReadyTest"]})
                    assert test.get("passed") if expected else not test["ok"], test
    anyio.run(scenario)
