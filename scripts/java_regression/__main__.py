"""Run the pinned Java regression suites: python -m scripts.java_regression --help."""
import argparse
import asyncio
import json
import os
import platform
import shutil
import subprocess
import tempfile
import time
import traceback
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from .cases import ROOT, cases, checkout, edit_site, git, java_home
from .measure import run_lane
from .report import classify, report, save


def prepare(case, tree):
    edit_site(case, tree)
    project = tree / case.root
    module = project / case.module
    if not module.is_dir():
        raise ValueError(f"Missing module {case.module}")
    test = case.test.rsplit(".", 1)[-1]
    if not any(path.is_file() and path.suffix in (".java", ".kt", ".groovy") for path in module.rglob(test + ".*")):
        raise ValueError(f"Missing test source: {case.test}")
    if case.build == "maven" and not (project / "pom.xml").is_file():
        raise ValueError("Missing pom.xml")
    if case.build == "gradle" and not list(project.glob("*.gradle*")):
        raise ValueError("Missing Gradle scripts")


def environment(case, home, offline, *, benchmark=False):
    env = {**os.environ, "JAVA_HOME": str(home), "PATH": str(home / "bin") + os.pathsep + os.environ["PATH"]}
    # Test Runner JVM selection is still the project's; build JDK is fixed for both lanes.
    key = "MAVEN_ARGS" if case.build == "maven" else "GRADLE_ARGS"
    env[key] = " ".join([*case.flags, *(["--offline"] if offline else [])])
    if case.build == "gradle":
        env[key] = (os.environ.get(key, "") + " " + env[key]).strip()
        if not benchmark:
            env["GRADLE_OPTS"] = env.get("GRADLE_OPTS", "") + " -Dorg.gradle.caching=false -Dorg.gradle.daemon=false"
    return env


def execute(case, location, opts):
    data = dict(case=asdict(case), native={}, jolink={}, errors={})
    stage = "checkout"
    destination = location / case.key
    destination.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="run-", dir=location, ignore_cleanup_errors=True) as scratch:
        tree = Path(scratch) / "project"
        try:
            checkout(case, tree, opts.sources)
            stage = "fixture"
            prepare(case, tree)
            stage = "environment"
            home = java_home(case.jdk)
            data["java_home"] = str(home)
            data["java_version"] = subprocess.check_output(
                [str(home / "bin/java"), "-version"], text=True, stderr=subprocess.STDOUT, timeout=15
            ).splitlines()[0]
            env = environment(case, home, opts.offline, benchmark=opts.benchmark)
            other = tree.parent / "other"
            shutil.copytree(tree, other, symlinks=True)
            lanes = [("native", tree), ("jolink", other)]
            if opts.benchmark:
                from .benchmark import edit_plan, run_benchmark
                data["plan"] = edit_plan(case, tree)
                if opts.reverse:
                    lanes.reverse()
                data["order"] = [name for name, _ in lanes]
                if data["plan"]["single"]:
                    for _, copy in lanes:
                        shutil.copytree(tree, copy.with_name(copy.name + "-compile"), symlinks=True)
        except Exception as exc:
            data["errors"][stage] = traceback.format_exc()
            if isinstance(exc, subprocess.CalledProcessError):
                data["errors"][stage] += str(exc.stderr)
            data.update(status="blocked", problems=[stage])
            return data
        for lane, source in lanes:
            try:
                if opts.benchmark:
                    asyncio.run(run_benchmark(case, source, home, env, destination, lane, opts, data))
                else:
                    asyncio.run(run_lane(case, source, home, env, destination, lane, opts, data[lane]))
            except Exception:
                data["errors"][lane] = traceback.format_exc()
    if opts.benchmark:
        from .benchmark_report import evaluate
        problems = evaluate(data, opts.rounds)
    else:
        problems = classify(data, opts.rounds)
    data.update(status="failed" if problems else "pass", problems=problems)
    return data


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true", help="Validate manifests and show selection without fetching")
    mode.add_argument("--run-release", action="store_true",
                      help="Run expensive project builds and tests for a release or major change")
    p.add_argument("--suite", action="append", default=[], help="Suite file stem, repeatable (default: all)")
    p.add_argument("--project", action="append", default=[], help="owner/repo, repeatable")
    p.add_argument("--benchmark", action="store_true", help="Serial paired developer workflows (requires --run-release)")
    p.add_argument("--compare", type=Path, help="Previous benchmark directory for a matched version comparison")
    p.add_argument("--rounds", type=int, help="Edits per scenario (release: 3, benchmark: 5)")
    p.add_argument("--timeout", type=int, default=900, help="Seconds per build/test call")
    p.add_argument("--offline", action="store_true", help="Use local dependencies; requires --sources")
    p.add_argument("--sources", type=Path, help="Git clones or bare mirrors under OWNER/NAME")
    p.add_argument("--out", type=Path, help="New output directory, or a previous one with --resume")
    p.add_argument("--resume", action="store_true", help="Continue an interrupted run with the same selection")
    p.add_argument("--retry-failed", action="store_true", help="With --resume, retry failed or blocked cases")
    opts = p.parse_args(argv)
    if opts.rounds is None:
        opts.rounds = 5 if opts.benchmark else 3
    if opts.compare and not opts.benchmark:
        p.error("--compare requires --benchmark")
    if min(opts.rounds, opts.timeout) < 1:
        p.error("rounds and timeout must be positive")
    try:
        selected = cases(suites=opts.suite, projects=opts.project)
    except ValueError as e:
        p.error(str(e))
    if opts.list:
        for case in selected:
            info = f" [reference only: {case.reference_only}]" if case.reference_only else ""
            print(case.key, case.commit, case.build, case.jdk, case.test + info)
        print(f"{len(selected)} cases")
        return 0
    for case in selected:
        if case.reference_only:
            print(f"Skipping {case.key}: {case.reference_only}", flush=True)
    selected = [case for case in selected if not case.reference_only]
    if not selected:
        p.error("selection contains only reference cases")
    if opts.offline and not opts.sources:
        p.error("offline runs require --sources")
    if opts.retry_failed and not opts.resume or opts.resume and not opts.out:
        p.error("use --out PATH --resume [--retry-failed]")
    now = datetime.now(timezone.utc)
    location = (opts.out or Path.home() / "jolink-regressions" / now.strftime("%Y%m%dT%H%M%SZ")).resolve()
    config = dict(jolink=git(ROOT, "rev-parse", "HEAD"), platform=platform.platform(),
                  dirty=bool(git(ROOT, "status", "--porcelain")), rounds=opts.rounds, offline=opts.offline,
                  cases=[asdict(case) for case in selected])
    if opts.benchmark:
        config.update(benchmark=True, protocol=2, timeout=opts.timeout, machine=platform.machine(), cpus=os.cpu_count())
        if opts.compare:
            baseline = opts.compare / "run.json"
            if not baseline.is_file():
                p.error("--compare needs a benchmark directory with run.json")
            old = json.loads(baseline.read_text(encoding="utf-8"))["config"]
            if old.get("protocol") != config["protocol"]:
                p.error("benchmark protocol differs (daemon isolation or edits); start a fresh baseline")
            if any(old.get(k) != config[k] for k in ("benchmark", "platform", "cpus", "rounds", "offline", "timeout")):
                p.error("use a benchmark with matching platform, CPU count, rounds, offline mode and timeout")
            config["compare"] = str(opts.compare.resolve())
        from .benchmark_report import benchmark_report as write_report
    else:
        write_report = report
    run = location / "run.json"
    if opts.resume:
        previous = json.loads(run.read_text(encoding="utf-8"))
        if previous["config"] != json.loads(json.dumps(config)):
            p.error("selection, sources or run configuration changed; use a fresh output directory")
    else:
        location.mkdir(parents=True, exist_ok=True)
        if any(location.iterdir()):
            p.error("output directory is not empty")
        save(run, dict(started=now.isoformat(), config=config))
    print(location, flush=True)
    failed = 0
    for index, case in enumerate(selected, 1):
        path = location / case.key / "result.json"
        print(f"[{index}/{len(selected)}] {case.key}", flush=True)
        result = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        if not result or (opts.retry_failed and result["status"] != "pass"):
            if path.parent.exists():
                archive = location / "previous" / str(time.time_ns()) / case.key
                archive.parent.mkdir(parents=True)
                path.parent.rename(archive)
            opts.reverse = index % 2 == 0
            result = execute(case, location, opts)
            save(path, result)
            write_report(location)
        failed += result["status"] != "pass"
        print(result["status"], *result["problems"], flush=True)
    write_report(location)
    print(f"{len(selected)-failed}/{len(selected)} passed. {location / 'index.md'}")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
