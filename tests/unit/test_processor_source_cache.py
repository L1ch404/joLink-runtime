"""Only isolated source generators may replace Eclipse annotation processing."""
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from jolink_runtime.launch import processor_sources as sources
from jolink_runtime.launch.jdt_modules import module_name


def _model(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "jolink_cache_root", lambda: tmp_path / "cache")
    root = tmp_path / "src"
    root.mkdir()
    (root / "A.java").write_text("class A { int n(){return 1;} }")
    jar = tmp_path / "tools.jar"
    with ZipFile(jar, "w") as archive:
        archive.writestr("tool/Generator.class", b"javax/lang/model/element/TypeElement")
    output = tmp_path / "resources"
    output.mkdir()
    (output / "metadata").write_text("original")
    target = dict(module_root=str(tmp_path), processor_entries=[str(jar)], classpath=[],
                  source_roots=[str(root)], source_encoding="UTF-8", compiler_java_home=str(tmp_path),
                  source_level=8, target_level=8, processor_output_roots=[str(output)])
    return dict(modules=[target], options=dict(target=tmp_path), backendSystem="maven")


def test_uses_diagnostic_origin_and_reuses_generated_tree(tmp_path, monkeypatch):
    model = _model(tmp_path, monkeypatch)
    calls = []

    def generate(op):
        directory = Path(op.output_capture).parent
        assert (directory / "classes/metadata").read_text() == "original"
        (directory / "generated/Bean.java").write_text("class Bean {}")
        calls.append(op)
        return SimpleNamespace(succeeded=True)

    def prepare(*diagnostics):
        return sources.prepare_processors(model, generate, diagnostics=diagnostics or None)

    module = module_name(tmp_path)
    assert prepare() is model
    assert prepare(dict(module="another", processor_error=True)) is model
    assert prepare(dict(module=module, resource="src/A.java")) is model
    assert not calls
    result = prepare(dict(module=module, resource=".apt_generated/Bean.java"))
    path = Path(result["javac_processing"]["source_roots"][-1])
    assert (path / "Bean.java").is_file()
    old = path.stat().st_mtime_ns
    source = tmp_path / "src/A.java"
    source.write_text("class A { int n(){return 999;} }")
    assert prepare() == result and len(calls) == 1
    source.write_text("class A { int size(){return 999;} }")
    assert prepare() == result and len(calls) == 2
    assert path.stat().st_mtime_ns == old
    (path / "Obsolete.java").touch()
    assert prepare() == result and len(calls) == 3
    assert not (path / "Obsolete.java").exists()
    assert model["modules"][0]["processor_entries"]


def test_body_reader_in_processor_dependency_tracks_replacement(tmp_path):
    path = tmp_path / "processor-helper.jar"
    for api, expected in (("javax/lang/model/element/Element", False),
                          ("com/sun/source/util/Trees", True),
                          ("javax/tools/StandardLocation.SOURCE_PATH", True),
                          ("javax/lang/model/type/TypeMirror", False)):
        with ZipFile(path, "w") as jar:
            jar.writestr("pkg/Helper.class", api.encode())
        assert sources._uses_source_api(path) is expected


@pytest.mark.parametrize("product", ["classes/Bean.class", "classes/metadata", "generated/info.txt", None])
def test_rejects_partial_or_mixed_outputs(tmp_path, monkeypatch, product):
    model = _model(tmp_path, monkeypatch)

    def generate(op):
        directory = Path(op.output_capture).parent
        (directory / "generated/Bean.java").write_text("class Bean {}")
        if product:
            (directory / product).write_text("new")
        return SimpleNamespace(succeeded=bool(product))

    failure = [dict(module=module_name(tmp_path), processor_error=True)]
    assert sources.prepare_processors(model, generate, diagnostics=failure) is model
    assert sources.prepare_processors(model, generate) is model
    assert (tmp_path / "resources/metadata").read_text() == "original"
