"""Offline tests of the opt-in benchmark, never build real projects from pytest."""
import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.java_regression import __main__ as cli, benchmark
from scripts.java_regression.benchmark_report import benchmark_report, compare, evaluate, stats
from scripts.java_regression.cases import Case, apply_edit
from scripts.java_regression.measure import daemon_registry, fast_test, native_command, xml_results
from scripts.java_regression.report import save


def case(**kwargs):
    return Case(**{"suite": "local", "repo": "org/lib", "build": "maven", "commit": "7"*40,
                   "test": "example.CountTest", "edit": "src/main/java/Count.java:2", "jdk": 17, **kwargs})


def test_requires_release_opt_in_and_preserves_existing_cli(tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        cli.main(["--benchmark", "--out", str(tmp_path)])
    assert not list(tmp_path.iterdir())
    monkeypatch.setenv("GRADLE_OPTS", "-Dorg.gradle.workers.max=3")
    c = case(build="gradle")
    assert cli.environment(c, tmp_path, False, benchmark=True)["GRADLE_OPTS"] == os.environ["GRADLE_OPTS"]
    assert "-Dorg.gradle.daemon=false" in cli.environment(c, tmp_path, False)["GRADLE_OPTS"]


def test_legacy_warm_daemon_results_are_not_a_cold_baseline(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "git", lambda *args: "revision")
    monkeypatch.setattr(cli, "cases", lambda **kw: [case()])
    monkeypatch.setattr(cli, "execute", lambda *args: pytest.fail("must not execute a project"))
    save(tmp_path / "run.json", {"config":{"benchmark":True}})
    with pytest.raises(SystemExit) as exc:
        cli.main(["--run-release","--benchmark","--compare",str(tmp_path)])
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        cli.main(["--run-release","--benchmark","--resume","--out",str(tmp_path)])
    assert exc.value.code == 2


@pytest.mark.parametrize("version", ["4.10.2", "7.6", "8.14.2"])
def test_gradle_real_rerun_does_not_force_dependencies(tmp_path, monkeypatch, version):
    monkeypatch.delenv("GRADLE_ARGS", raising=False)
    props = tmp_path / "gradle/wrapper/gradle-wrapper.properties"
    props.parent.mkdir(parents=True)
    props.write_text(f"distributionUrl=https://example.test/gradle-{version}-bin.zip")
    c = case(build="gradle", module="api", native_task=":server:api:test")
    def cmd(op):
        return native_command(c, tmp_path, True, operation=op, benchmark=True)
    assert cmd("compile")[-1] == ":server:api:classes"
    assert cmd("test")[-3:] == [c.native_task, "--tests", c.test]
    assert "--no-daemon" in native_command(c, tmp_path, True)
    rerun = cmd("rerun")
    assert not {"--no-daemon", "--no-build-cache", "--rerun-tasks"}.intersection(rerun)
    assert ("--rerun" in rerun) == (version != "4.10.2")
    assert ("-Djolink.testTask=:server:api:test" in rerun) == (version == "4.10.2")
    log = tmp_path / "native.log"
    log.write_text("> Task :other:test FROM-CACHE\n> Task :server:api:test UP-TO-DATE\n")
    assert benchmark.gradle_outcome(log, rerun) == "UP-TO-DATE"


def test_maven_compile_targets_selected_module(tmp_path):
    command = native_command(case(module="api"), tmp_path, True, benchmark=True, operation="compile")
    assert command[-4:] == ["-pl", "api", "-am", "compile"]
    assert not any("test" in arg for arg in command)


def test_no_constructors_in_automatic_edit_plan(tmp_path):
    main = tmp_path / "src/main/java"
    main.mkdir(parents=True)
    (main / "Count.java").touch()
    (main / "B.java").write_text("class B {\n public B() {\n super();\n }\n int get() {\n return 1;\n }\n}\n")
    (main / "C.java").write_text("class C {\n private C(int c) {\n this();\n }\n}\n")
    test = tmp_path / "src/test/java/example/CountTest.java"
    test.parent.mkdir(parents=True)
    test.write_text("class CountTest {\n @Test\n void check() {\n }\n}\n")
    plan = benchmark.edit_plan(case(), tmp_path)
    assert plan["main_files"] == 3 and plan["multi"] == []
    assert plan["test"] == ["src/test/java/example/CountTest.java:3"]
    (main / "D.java").write_text("class D {\n public static int example() {\n return 2;\n }\n}\n")
    assert benchmark.edit_plan(case(), tmp_path)["multi"] == [
        case().edit, "src/main/java/B.java:5", "src/main/java/D.java:2"]


def test_compile_waits_by_compile_id(tmp_path):
    calls = []
    log = tmp_path / "mcp.log"
    log.touch()
    class Session:
        async def call_tool(self, name, args):
            calls.append((name, args))
            return SimpleNamespace(structuredContent=(
                {"status":"running", "compile_id":"compile_123"} if len(calls) == 1 else
                {"ok":True, "status":"compiled", "compiled":9, "environment":{"backend":"jdt"}}))
    row = asyncio.run(fast_test(Session(), case(module="api"), tmp_path, tmp_path,
                                SimpleNamespace(pid=os.getpid()), log, SimpleNamespace(timeout=5, benchmark=True),
                                operation="compile"))
    assert calls == [("java_compile", {"project_path":str(tmp_path / "api"), "scope":"main", "detail":True}),
                     ("java_status", {"compile_id":"compile_123", "detail":True})]
    assert row["passed"] and row["compiled_source_count"] == 9 and row["compile_backend"] == "jdt"
    assert "compile_peak_rss_bytes" not in row


def completed(**kwargs):
    item = case(**kwargs)
    data = dict(case=asdict(item), plan=dict(single=[item.edit], multi=[], test=[], main_files=1),
                errors={}, problems=[], status="pass")
    for lane in ("native", "jolink"):
        def passed(ms):
            return dict(passed=True, tests=4, passed_count=3, skipped_count=1, wall_ms=ms)
        data[lane] = {
            "cold":dict(passed(1000), setup_ms=1000 if lane == "jolink" else 0),
            "single-1":dict(passed(200 if lane == "jolink" else 800), marker_verified=True, markers=["1"]),
            "single-2":dict(passed(200 if lane == "jolink" else 900), marker_verified=True, markers=["2"]),
            "warm":passed(120), "reopen":dict(passed(200), setup_ms=15),
            "compile":dict(passed=True, wall_ms=100, setup_ms=10, marker_verified=True, markers=["compile"]),
            "after_compile":passed(40),
        }
    return data


def test_slow_but_correct_rebuilds_and_fallback_remain_in_pairs():
    data = completed()
    data["jolink"]["single-1"].update(builds=[{"actual":"FULL"}], compile_backend="maven_native")
    assert not evaluate(data, 2)
    assert data["pairs"]["single"] == [850, 200]
    assert data["pairs"]["after_compile"] == [150, 150]
    assert data["pairs"]["reopen"] == [215, 215]
    assert data["cumulative_saved_ms"] == [-1000, -400, 300]
    assert data["breakeven"] == 2
    data["jolink"]["single-1"]["wall_ms"] = 2000
    assert not evaluate(data, 2)
    assert data["breakeven"] is None
    assert data["pairs"]["single"] == [850, 1100]


@pytest.mark.parametrize("change", [dict(passed=False), dict(marker_verified=False), dict(tests=8),
                                    dict(skipped_count=0), dict(markers=["wrong source"])])
def test_mismatch_excludes_the_whole_scenario_but_preserves_other_pairs(change):
    data = completed()
    data["native"]["single-2"].update(change)
    assert evaluate(data, 2)
    assert "single" not in data["pairs"] and "single" in data["excluded"]
    assert "cold" in data["pairs"] and "breakeven" not in data


@pytest.mark.parametrize("status", ["UP-TO-DATE", "FROM-CACHE"])
def test_cached_command_time_is_not_execution_time(status):
    data = completed(build="gradle")
    data["native"]["repeat"] = dict(passed=False, task_outcome=status, exit_code=0, wall_ms=20)
    assert not evaluate(data, 2)
    assert data["pairs"]["repeat"] == [20,120]
    assert data["pairs"]["warm"] == [120,120]
    data["native"]["warm"] = data["native"]["repeat"]
    assert evaluate(data, 2)
    assert "warm" not in data["pairs"]


def test_same_test_but_different_native_scope_not_in_headline():
    for data in (completed(phase="package"), completed(native_extra_tests=["other.Test"])):
        assert not evaluate(data, 2)
        assert list(data["pairs"]) == ["compile"]


def test_known_test_jvm_mismatch_is_not_a_speed_pair(tmp_path):
    xml = tmp_path / "test.xml"
    xml.write_text('<testsuite><properties><property name="java.version" value="1.8.0_451"/>'
                   '</properties><testcase classname="example.CountTest"/></testsuite>')
    row = xml_results([xml], case().test, benchmark=True)
    assert row["test_jdk"] == 8
    data = completed()
    data["native"]["cold"].update(test_jdk=8)
    data["jolink"]["cold"]["environment"] = {"test_jvm":{"major":17}}
    assert evaluate(data, 2)
    assert "test JVM" in data["excluded"]["cold"]


def test_missing_evidence_never_counts_as_verified():
    data = completed()
    data["native"]["single-2"].pop("marker_verified")
    assert evaluate(data, 2)
    assert "single" not in data["pairs"]


def test_cached_edit_does_not_prevent_later_scenarios(tmp_path, monkeypatch):
    import shutil
    c = case(build="gradle")
    tree = tmp_path / "native"
    path = tree / "src/main/java/Count.java"
    path.parent.mkdir(parents=True)
    path.write_text("class Count {\n  void get() {\n  }\n}\n")
    shutil.copytree(tree, tmp_path / "native-compile")
    data = dict(plan=benchmark.edit_plan(c, tree), native={})

    def simulate(case, source, env, log, opts, operation):
        (source / "Count.class").write_text((source / "src/main/java/Count.java").read_text())
        cached = log.name == "native-single-1.log"
        log.write_text("> Task :test" + (" UP-TO-DATE" if cached else ""))
        return dict(command=[":test","--tests",c.test], exit_code=0, passed=not cached, wall_ms=40)

    monkeypatch.setattr(benchmark, "native", simulate)
    asyncio.run(benchmark.run_benchmark(c, tree, None, {"GRADLE_USER_HOME":str(tmp_path)}, tmp_path,
                                       "native", SimpleNamespace(rounds=2), data))
    assert not data["native"]["single-1"]["passed"]
    assert data["native"]["single-2"]["marker_verified"]
    assert data["native"]["reopen"]["passed"]


def test_paired_medians_not_ratio_of_population_medians():
    s = stats([(1000,2000), (2000,1000), (20000,10000)])
    assert s["speedup"] == 2 and s["saved"] == 1
    assert s["native"] == s["jolink"] == 2
    assert s["native_p90"] == 20 and s["faster"] == 2 and s["slower"] == 1


def test_report_keeps_blocked_cases_and_signed_savings(tmp_path):
    data = completed()
    data["jolink"]["single-2"]["wall_ms"] = 4000
    evaluate(data, 2)
    blocked = dict(case=asdict(case(repo="org/missing")), native={}, jolink={}, status="blocked",
                   errors={"checkout":"failed"}, problems=["checkout"])
    for record in (data, blocked):
        directory = tmp_path / "local" / record["case"]["repo"]
        directory.mkdir(parents=True)
        save(directory / "result.json", record)
    save(tmp_path / "run.json", {"config": {"rounds":2, "cases":[data["case"], blocked["case"]],
                                           "platform":"test", "offline":True, "dirty":True, "jolink":"abcdef"}})
    benchmark_report(tmp_path)
    summary = (tmp_path / "index.md").read_text()
    assert "2/2" in summary and "0.85 秒 → 2.10 秒" in summary and "0/1" in summary
    details = (tmp_path / "details.md").read_text()
    assert "org/missing" in details and "多等 1.25 秒" in details
    assert "checkout" in (tmp_path / "summary.csv").read_text()


def test_only_the_project_daemon_is_counted(tmp_path):
    directory = tmp_path / "8.12"
    directory.mkdir()
    daemon = directory / "daemon-127.out.log"
    daemon.write_text(f"Executing build currentDir={tmp_path}/other")
    assert benchmark.daemon_pid(tmp_path, tmp_path / "project", 0) is None
    daemon.write_text(f"Executing build currentDir={tmp_path}/project")
    assert benchmark.daemon_pid(tmp_path, tmp_path / "project", 0) == 127
    assert benchmark.daemon_pid(tmp_path, tmp_path / "project", daemon.stat().st_mtime_ns+1) is None


def test_size_groups_are_numeric_and_daemon_boundaries_are_visible(tmp_path):
    rows = []
    for i, count in enumerate((501, 2001, 101, 0, 100)):
        data = completed(build="gradle", repo=f"org/repo{i}")
        data["plan"]["main_files"] = count
        for key, row in data["native"].items():
            row["daemon_pid"] = 200 if key in ("compile", "after_compile") else 100
        data["native"]["repeat"] = data["native"]["warm"]
        assert not evaluate(data, 2)
        path = tmp_path / "local" / data["case"]["repo"]
        path.mkdir(parents=True)
        save(path / "result.json", data)
        rows.append(data["case"])
    save(tmp_path / "run.json", {"config":{"rounds":2, "cases":rows, "platform":"test", "offline":True,
                                          "jolink":"abc", "dirty":False}})
    benchmark_report(tmp_path)
    details = (tmp_path / "details.md").read_text()
    order = [details.index("单文件 · "+label) for label in ("1–100", "101–500", "501–2000", ">2000", "未知")]
    assert order == sorted(order)
    assert "100 / 200 | 是" in details


def test_markers_grow_only_for_the_benchmark(tmp_path):
    c = case(edit="Count.java:2")
    source = tmp_path / "Count.java"
    for vary in (False, True):
        source.write_text("class Count {\n    void f() {\n    }\n}\n")
        sizes = []
        for n in range(1, 6):
            marker = apply_edit(c, tmp_path, n, vary_size=vary)
            sizes.append(source.stat().st_size)
            assert source.read_text().count("jolink_") == 1 and marker in source.read_text()
        assert sizes == [sizes[0] + (n if vary else 0) for n in range(5)]


def test_gradle_private_registries_are_disjoint_and_stop_only_their_own_group(tmp_path):
    c = case(build="gradle")
    tree = tmp_path / "test project"
    compile_tree = tmp_path / "compile project"
    for root in (tree, compile_tree):
        root.mkdir()
        expected = f"-Dorg.gradle.daemon.registry.base={daemon_registry(root)}"
        for operation in ("test", "compile", "rerun", "stop"):
            cmd = native_command(c, root, False, benchmark=True, operation=operation)
            assert expected in cmd and ("--stop" in cmd) == (operation == "stop")
        assert expected not in native_command(c, root, False)
    assert daemon_registry(tree) != daemon_registry(compile_tree)


@pytest.mark.parametrize("created", [True, False])
def test_failure_only_stops_daemons_in_fresh_registry(tmp_path, monkeypatch, created):
    tree = tmp_path / "native"
    tree.mkdir()
    user = tmp_path / "user-home"
    external = user / "daemon/8.5/daemon-100.out.log"
    external.parent.mkdir(parents=True)
    external.touch()
    calls = []
    monkeypatch.setattr(benchmark.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(benchmark.psutil, "Process", lambda pid: pid)
    seen = []
    monkeypatch.setattr(benchmark.psutil, "wait_procs", lambda procs, **kw: (seen.extend(procs), []))

    async def fail():
        async with benchmark.session(case(build="gradle"), tree, None, {"GRADLE_USER_HOME":str(user)},
                                     tmp_path, "native", SimpleNamespace(), "test"):
            if created:
                private = daemon_registry(tree) / "8.5/daemon-123.out.log"
                private.parent.mkdir()
                private.touch()
            raise TimeoutError("interrupted")
    with pytest.raises(TimeoutError):
        asyncio.run(fail())
    assert external.exists()
    assert seen == ([123] if created else [])
    assert len(calls) == int(created)
    if created:
        assert calls[0][-2:] == [f"-Dorg.gradle.daemon.registry.base={daemon_registry(tree)}", "--stop"]


def test_history_tracks_lost_pairs_without_comparing_different_commits(tmp_path):
    import csv
    previous = tmp_path / "old" / case().key
    previous.mkdir(parents=True)
    before, after = completed(), completed()
    after = json.loads(json.dumps(after))
    after["jolink"]["single-2"]["wall_ms"] += 100
    after["native"]["reopen"]["passed"] = False
    evaluate(before, 2)
    evaluate(after, 2)
    save(previous / "result.json", before)
    compare(tmp_path, tmp_path / "old", [after])
    with (tmp_path / "changes.csv").open(encoding="utf-8-sig") as stream:
        rows = {r["scenario"]:r for r in csv.DictReader(stream)}
    assert float(rows["single"]["jolink_delta_ms"]) == 50
    assert rows["reopen"]["status"] == "lost pair"
    after["case"]["commit"] = "3"*40
    compare(tmp_path, tmp_path / "old", [after])
    assert "different inputs" in (tmp_path / "changes.csv").read_text()


def test_workflows_edit_identical_files_reopen_and_keep_first_compile_cold(tmp_path, monkeypatch):
    import shutil
    c = case()
    original = tmp_path / "original"
    for name in ("main/java/Count", "main/java/B", "main/java/C", "test/java/example/CountTest"):
        path = original / "src" / (name + ".java")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("class " + path.stem + " {\n  void foo() {\n  }\n}\n")
    data = dict(plan=benchmark.edit_plan(c, original), native={}, jolink={})
    sessions = []
    snapshots = {}

    @asynccontextmanager
    async def session(project, tree, home, env, directory, lane, opts, label):
        sessions.append((lane, label, tree))
        async def run(key, operation):
            edits = {p.stem: p.read_text() for p in tree.rglob("*.java")}
            snapshots[lane, key] = edits
            for stem, text in edits.items():
                (tree / (stem + ".class")).write_text(text)
            return {"passed":True, "wall_ms":42}
        yield run, tree

    monkeypatch.setattr(benchmark, "session", session)
    for lane in ("native", "jolink"):
        for suffix in ("", "-compile"):
            shutil.copytree(original, tmp_path / (lane+suffix))
        asyncio.run(benchmark.run_benchmark(c, tmp_path / lane, None, {}, tmp_path, lane,
                                           SimpleNamespace(rounds=2), data))
        lane_trees = [tree for name, _, tree in sessions if name == lane]
        assert lane_trees == [tmp_path / lane] * (2 if lane == "jolink" else 1) + [tmp_path / (lane+"-compile")]
        assert len(snapshots[lane, "multi-2"]["Count"]) > len(snapshots[lane, "single-2"]["Count"])
        assert snapshots[lane, "reopen"] == snapshots[lane, "test-2"]
        assert snapshots[lane, "compile"] == snapshots[lane, "after_compile"]
        assert "jolink_" not in snapshots[lane, "compile"]["CountTest"]
        assert snapshots[lane, "multi-2"]["Count"].count("jolink_") == 1
    assert list(data["native"]) == ["cold", "single-1", "single-2", "warm", "multi-1", "multi-2",
                                     "test-1", "test-2", "reopen", "compile", "after_compile"]
    for key in data["native"]:
        assert snapshots["native", key] == snapshots["jolink", key]
