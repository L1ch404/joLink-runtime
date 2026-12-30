"""Per-invocation compiler facts shared by Maven and Gradle build worlds."""
from pathlib import Path

from .source_selection import SourceSelection


def compiler_task(identity, scope, roots, patterns, output, settings, *, arguments_id, profile):
    # Keep the module's ordered dependency paths in one place. Only additional
    # SourceSets need their own classpath. Never persist raw private arguments.
    return {
        "id": identity, "scope": scope,
        "source_roots": list(dict.fromkeys(roots)), "source_patterns": patterns,
        "output_directory": output,
        "arguments_id": arguments_id,
        "argument_categories": list(dict.fromkeys(d.category for d in profile.decisions)),
        "unmapped_arguments": bool(profile.unresolved_arguments),
        "compiler_plugins": any(d.argument.startswith("-Xplugin:") for d in profile.decisions),
        "checks": list(profile.skipped_checks),
        "processor_option_names": list(profile.processor_options),
        **{k: settings[k] for k in (
            "source_level", "target_level", "declared_release", "source_encoding",
            "compiler_java_home", "compiler_jdk_source", "compiler_jdk_major", "method_parameters",
            "generated_source_directory", "processor_entries", "lombok_entries",
            "processor_names", "module_descriptor", "module_name", "module_path", "enable_preview", "patch_module",
            "patch_paths", "add_reads", "add_exports", "add_modules",
        ) if k in settings},
    }


def source_filters(modules):
    """Compile selectors once. Overlapping executions select a union, not an intersection."""
    roots = {}
    for module in modules:
        for task in module.get("compile_tasks", ()):
            patterns = task["source_patterns"]
            for source in task["source_roots"]:
                group = roots.setdefault(Path(source), [])
                if patterns not in group:
                    group.append(patterns)
    return {root: tuple(SourceSelection(p) for p in patterns)
            for root, patterns in roots.items() if {} not in patterns}


def task_selects(task, files):
    if any(str(p) in task.get("extra_files", ()) for p in files):
        return True
    for tree in task.get("extra_trees", ()):
        root = Path(tree["directory"])
        selector = SourceSelection(tree)
        if any(p.is_relative_to(root) and selector.accepts(p.relative_to(root).as_posix()) for p in files):
            return True
    selection = SourceSelection(task["source_patterns"])
    for root in map(Path, task["source_roots"]):
        if any(p.is_relative_to(root) and selection.accepts(p.relative_to(root).as_posix()) for p in files):
            return True
    return False
