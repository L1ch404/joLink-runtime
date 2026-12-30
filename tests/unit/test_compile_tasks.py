from pathlib import Path

from jolink_runtime.launch.compile_tasks import task_selects
from jolink_runtime.launch.gradle_native_session import GradleNativeSession
from jolink_runtime.launch.source_selection import selected_files


def test_shared_tree_scanned_once_with_union_and_future_files(tmp_path, monkeypatch):
    src = tmp_path / "shared"
    src.mkdir()
    tasks = [dict(source_roots=[str(src)], source_patterns={"includes": [pattern]})
             for pattern in ("**/One.java", "**/Two.java")]
    module = dict(module_root=str(tmp_path), source_roots=[str(src), str(src)], test_source_roots=[],
                  compile_tasks=tasks, output_directory=str(tmp_path / "classes"),
                  test_output_directory=str(tmp_path / "tests"),
                  native_compile=dict(build_root=str(tmp_path), outputs=[str(tmp_path / "classes")],
                                      resource_inputs=[]))
    session = GradleNativeSession(tmp_path / "private", (module,), tmp_path, tmp_path / "jdk")
    visits = []
    original = Path.rglob

    def count(path, *args, **kwargs):
        if path == src:
            visits.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "rglob", count)
    try:
        session.stamps = session._inputs()
        for name in ("One.java", "Two.java", "Skip.java", "Sibling.groovy"):
            (src / name).touch()
        visits.clear()
        assert {p.name for p in session.workspace_source_changes()} == {"One.java", "Two.java", "Sibling.groovy"}
        assert visits == [src]
        assert task_selects(tasks[1], [src / "Two.java"])
        assert not task_selects(tasks[0], [src / "Two.java"])
    finally:
        session.close()


def test_nested_file_tree_filters_intersect_even_when_initially_empty(tmp_path):
    spec = {"includes": ["generated/**"], "intersection": {
        "includes": ["**/*.JAVA"], "caseSensitive": False,
        "intersection": {"excludes": ["**/Excluded.java"]}}}
    assert not list(selected_files(tmp_path, spec))
    for name in ("generated/Included.java", "Other.java", "generated/Excluded.java", "generated/Other.kt"):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.touch()
    assert list(selected_files(tmp_path, spec)) == [tmp_path / "generated/Included.java"]
