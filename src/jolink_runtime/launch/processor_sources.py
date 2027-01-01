"""Isolate a failed Eclipse annotation round, never replace application bytecode."""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from .configuration_inputs import preparation_stamps
from .contracts import BuildOperationSpec
from .java_command import argument_file_command
from .jdt_modules import module_name
from .jdt_workspace_store import JdtWorkspaceStore, _atomic_json, _fingerprint, jolink_cache_root
from .processor_file_inputs import _option_files
from .runtime_install import install_lock
from .source_selection import selected_files

logger = logging.getLogger(__name__)


def _uses_source_api(path):
    stat = Path(path).stat()
    return _source_api_references(path, (stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns))


@lru_cache(maxsize=128)
def _source_api_references(path, stamp):
    # Element processing sees declarations. Trees and source-file readers
    # can also depend on implementation bodies, even through a helper JAR.
    try:
        with ZipFile(path) as jar:
            for name in jar.namelist():
                if not name.endswith(".class"):
                    continue
                data = jar.read(name)
                if (b"com/sun/source/" in data or b"com/sun/tools/javac/tree/" in data
                        or b"java/nio/file/Files" in data
                        or (b"javax/tools/StandardLocation" in data and b"SOURCE_PATH" in data)):
                    return True
    except (OSError, BadZipFile):
        return True
    return False


def _processor_failure(diagnostics, name):
    # JDT identifies generated sources and reports a processor exception on
    # its source folder. Don't use translated error text or compiler-specific
    # exception names to decide whether user code is wrong.
    for error in diagnostics:
        if error.get("module") != name:
            continue
        resource = error.get("resource", "").replace("\\", "/")
        if resource.startswith(".apt_generated/") or error.get("processor_error"):
            return True
    return False


def prepare_processors(model, execute, *, diagnostics=None):
    """Use the model's compiler platform for standalone source generators only.

    Probe calls look for an existing decision. A new decision requires a
    located cold Eclipse APT failure, then a successful processing-only pass.
    """
    if not model.get("modules") or model.get("verifiedBackend", "").endswith("_native"):
        return model
    gradle = model.get("backendSystem") == "gradle"
    target = model["projectDirectory"] if gradle else str(model["options"]["target"])
    if diagnostics is not None and not _processor_failure(diagnostics, module_name(target)):
        return model
    if gradle:
        if diagnostics is None and not (jolink_cache_root() / "processor-sources" / _fingerprint(target)).is_dir():
            return model
        from .gradle_module_world import module_world
        _, m, _ = module_world(model, planning=True)
    else:
        modules = model.get("consumers", model["modules"])
        m = next((item for item in modules if item["module_root"] == target), None)
    if not m or not m.get("processor_entries") or m.get("lombok_entries") or m.get("module_name"):
        return model
    if m.get("native_main_compile") or m.get("prepared_source_files") or not m.get("compiler_java_home"):
        return model
    if m.get("processor_cache_files") or m.get("generation_stage") or m.get("native_compile"):
        return model
    options = {key: m.get(key) for key in (
        "processor_entries", "processor_names", "processor_options", "processor_source_roots",
        "compiler_java_home", "source_level", "target_level", "declared_release", "source_encoding",
        "source_patterns", "source_roots", "method_parameters", "classpath")}
    base = jolink_cache_root() / "processor-sources" / _fingerprint(target) / _fingerprint(options)
    index = base / "state.json"
    if diagnostics is None and not index.is_file():
        return model
    # A live reactor class directory is not a stable classpath for a standalone javac.
    if any(not Path(p).is_file() for p in (*m["classpath"], *m["processor_entries"])):
        return model
    full = any(_uses_source_api(p) for p in m["processor_entries"])
    tracking = {"java_content": True} if full else {"java_headers": m["source_encoding"]}
    trees = [dict(m.get("source_patterns", {}), directory=p, **tracking) for p in m["source_roots"]]
    deps = [*m["processor_entries"], *m["classpath"], *m.get("processor_output_roots", ()),
            *map(str, _option_files(m.get("processor_options", {})))]
    with install_lock(base / ".lock", waiting_phase="annotation_processing"):
        output = _source_tree(m, trees, deps, index, execute)
    if not output:
        return model
    replacement = dict(javac_processing=True, processor_entries=[], processor_names=[], processor_options={},
                       processor_output_roots=[], source_roots=[*m["source_roots"], str(output)],
                       preparation_inputs=[*m.get("preparation_inputs", ()), *deps, str(output)],
                       preparation_resource_sets=[*m.get("preparation_resource_sets", ()), *trees])
    return dict(model, javac_processing=replacement)


def _source_tree(m, trees, deps, index, execute):
    base = index.parent
    inputs = preparation_stamps(deps, resource_sets=trees)
    key = _fingerprint({p: v["sha256"] if isinstance(v, dict) else v for p, v in inputs.items()})
    saved = JdtWorkspaceStore._read_json(index)
    output = base / "generated"
    if (saved.get("key") != key or not output.is_dir()
            or saved.get("stamps") != preparation_stamps([output])):
        with TemporaryDirectory(dir=base) as temp:
            directory = Path(temp)
            if not _generate(m, trees, directory, execute):
                return None
            if preparation_stamps(deps, resource_sets=trees, baseline=inputs) != inputs:
                return None
            generated = directory / "generated"
            files = _contents(generated)
            if not files and not saved:
                return None
            # This is a source root, not a runtime classpath. Keep its identity
            # across rounds so JavaBuilder sees only added/changed/deleted files.
            if not output.exists():
                generated.rename(output)
            else:
                previous = _contents(output)
                for name in previous.keys() - files.keys():
                    (output / name).unlink()
                for name, digest in files.items():
                    if previous.get(name) != digest:
                        (output / name).parent.mkdir(parents=True, exist_ok=True)
                        (generated / name).replace(output / name)
            _atomic_json(index, dict(key=key, stamps=preparation_stamps([output])))
        logger.info("javac.processing.generated module=%s", m["module_root"])
    return output


def _contents(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


def _generate(module, trees, directory, execute):
    home = Path(module["compiler_java_home"])
    generated = directory / "generated"
    generated.mkdir()
    binary = directory / "classes"
    binary.mkdir()
    sources = [str(p) for tree in trees for p in selected_files(Path(tree["directory"]), tree)
               if p.suffix == ".java"]
    if not sources:
        return True
    # Processors may read filtered resources through Filer.CLASS_OUTPUT.
    # Never point javac at a live output directory or accept its stale classes.
    for root in module.get("processor_output_roots", ()):
        if Path(root).is_dir():
            shutil.copytree(root, binary, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.class"))
    resources = preparation_stamps([binary])
    args = [str(home / "bin" / ("javac.exe" if os.name == "nt" else "javac")),
            "-proc:only", "-s", str(generated), "-d", str(binary), "-encoding", module["source_encoding"],
            "-classpath", os.pathsep.join(module["classpath"]) or str(directory / "empty"),
            "-processorpath", os.pathsep.join(module["processor_entries"])]
    if source_path := module.get("processor_source_roots"):
        args.extend(["-sourcepath", os.pathsep.join(source_path)])
    if module.get("declared_release"):
        args.extend(["--release", str(module["declared_release"])])
    else:
        args.extend(["-source", str(module["source_level"]), "-target", str(module["target_level"])])
    if module.get("method_parameters"):
        args.append("-parameters")
    if module.get("processor_names"):
        args.extend(["-processor", ",".join(module["processor_names"])])
    args.extend("-A" + k + ("=" + v if v is not None else "") for k, v in module.get("processor_options", {}).items())
    result = execute(BuildOperationSpec(
        argv=argument_file_command([*args, *sources], directory / "processor.args"),
        cwd=Path(module["module_root"]), environment={"JAVA_HOME": str(home)},
        output_capture=directory / "javac.log", operation_name="javac_annotation_processing",
        timeout_seconds=900, max_output_bytes=16 * 1024 * 1024))
    # Sources only. Generators that also own runtime files stay on the original
    # build workflow instead of silently discarding their outputs.
    return (result.succeeded and preparation_stamps([binary]) == resources
            and all(p.suffix == ".java" for p in generated.rglob("*") if p.is_file()))
