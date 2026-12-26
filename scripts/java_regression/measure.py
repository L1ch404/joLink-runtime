"""Measure the actual processes of one release case, outside the MCP server."""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager, nullcontext
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree

import psutil
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .cases import ROOT, apply_edit, has_marker


_MAVEN_CLOCK = (" -Dorg.slf4j.simpleLogger.showDateTime=true"
                " -Dorg.slf4j.simpleLogger.dateTimeFormat=yyyy-MM-dd_HH:mm:ss.SSSZ")
_MAVEN_EVENT = re.compile(r"^(\S+) \[INFO\] (?:--- (\S+)|-{20,}|BUILD (?:SUCCESS|FAILURE))")
_GRADLE_WINDOW = re.compile(r"^jolink\.regression\.compile (\d+) (\d+) ")
_GRADLE_PHASE = re.compile(r"gradle\.phase operation=gradle_joint_compile stage=(wrapper_startup|finished)\b")


def native_windows(lines, system):
    """Bound compilation by actual task events, never by the duration of the tests."""
    start = None
    for line in lines:
        if system == "gradle":
            if event := _GRADLE_WINDOW.match(line):
                yield int(event[1]) / 1000, int(event[2]) / 1000
            continue
        if start is not None and ("Nothing to compile" in line or "No sources to compile" in line):
            start = None
        if not (event := _MAVEN_EVENT.match(line)):
            continue
        try:
            stamp = datetime.strptime(event[1], "%Y-%m-%d_%H:%M:%S.%f%z").timestamp()
        except ValueError:
            # A wrapper or project may override the logger format.
            start = None
            continue
        if start is not None:
            yield start, stamp
        goal = (event[2] or "").rsplit(":", 1)[-1]
        start = stamp if goal in {"compile", "testCompile", "test-compile"} else None


class Memory:
    """RSS sums include shared pages. Use the worker log for actual JDT build windows."""
    def __init__(self, pid, interval=0.02):
        self.process = psutil.Process(pid)
        self.interval = interval
        self.samples = []
        self.build_pids = set()
        self.native_compile_pids = set()
        self.seen = set()
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.sample, daemon=True)

    def sample(self):
        while not self.done.is_set():
            try:
                processes = [self.process, *self.process.children(recursive=True)]
            except psutil.Error:
                break
            rss = {}
            for proc in processes:
                try:
                    rss[proc.pid] = proc.memory_info().rss
                    if proc.pid not in self.seen:
                        # Wrappers may exec java under the same PID. Classify the
                        # JVM, not the shell. Never persist process command lines.
                        name = proc.name().lower()
                        if name in {"java", "java.exe", "javac", "javac.exe"}:
                            args = proc.cmdline()
                            cmd = " ".join(args)
                            if "-Djolink.probe.nativeCompile=true" in args or "-Djolink.gradle.nativeCompile=true" in args:
                                self.native_compile_pids.add(proc.pid)
                            if name.startswith("javac") or any(s in cmd for s in (
                                "classworlds.launcher.Launcher", "MavenWrapperMain", "GradleWrapperMain",
                                "org.gradle.launcher.", "GradleWorkerMain",
                            )) and "Gradle Test Executor" not in cmd:
                                self.build_pids.add(proc.pid)
                            self.seen.add(proc.pid)
                except psutil.Error:
                    continue
            self.samples.append((time.time(), rss))
            self.done.wait(self.interval)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.done.set()
        self.thread.join()

    def metrics(self, log="", *, native_log=None, system=None, backend=None):
        peak = max((sum(r.values()) for _, r in self.samples), default=None)
        build_peak = max((sum(r[p] for p in self.build_pids if p in r) for _, r in self.samples), default=0)
        result = {"tree_peak_rss_bytes": peak or None, "build_tool_peak_rss_bytes": build_peak or None,
                  "samples": len(self.samples)}
        starts, builds, windows = {}, [], []
        gradle_start = None
        for line in log.splitlines():
            if backend == "gradle_native" and (phase := _GRADLE_PHASE.search(line)):
                stamp = datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S,%f").timestamp()
                if phase[1] == "wrapper_startup":
                    gradle_start = stamp
                elif gradle_start is not None:
                    windows.append((gradle_start, stamp, None))
                    gradle_start = None
                continue
            m = re.search(r"jdt\.build\.(started|finished) build_id=(\w+)", line)
            if not m:
                continue
            fields = dict(re.findall(r"\b(worker_pid|actual|compiled_sources|main_compiled|test_compiled|errors)=(\w+)", line))
            stamp = datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S,%f").timestamp()
            if m[1] == "started":
                starts[m[2]] = stamp, int(fields["worker_pid"])
            elif m[2] in starts:
                start, pid = starts.pop(m[2])
                window = [rss[pid] for t, rss in self.samples if start <= t <= stamp and pid in rss]
                builds.append(dict(fields, pid=pid, samples=len(window), peak_rss_bytes=max(window, default=None)))
                if fields["errors"] == "0" and backend in (None, "jdt"):
                    windows.append((start, stamp, pid))
        if builds:
            result["builds"] = builds
            result["jdt_peak_rss_bytes"] = max(
                (b["peak_rss_bytes"] for b in builds if b["samples"] and b["errors"] == "0"), default=None)
        if native_log is not None:
            with native_log.open(encoding="utf-8", errors="replace") as lines:
                windows = [(start, end, None) for start, end in native_windows(lines, system)]
            scope = "maven_goal" if system == "maven" else "gradle_task"
        elif backend in ("maven_native", "gradle_native"):
            # joLink launches a dedicated compilation command, separate from Probe and Runner.
            scope = "native_compile_process"
        else:
            scope = "jdt_build"
        selected = []
        for stamp, rss in self.samples:
            if scope == "native_compile_process" and not windows:
                if not self.native_compile_pids.intersection(rss):
                    continue
            elif not any(start <= stamp <= end and (pid is None or pid in rss)
                         for start, end, pid in windows):
                continue
            selected.append(rss)
        result.update(
            compile_scope=scope if windows or selected else None,
            compile_samples=len(selected),
            compile_peak_rss_bytes=max((sum(r.values()) for r in selected if r), default=None),
        )
        return result


def terminate(pid):
    """Only the new runner's own descendants, never a shared build daemon by name."""
    try:
        parent = psutil.Process(pid)
        processes = [*reversed(parent.children(recursive=True)), parent]
    except psutil.Error:
        return
    for proc in processes:
        try:
            proc.terminate()
        except psutil.Error:
            pass
    for proc in psutil.wait_procs(processes, timeout=3)[1]:
        try:
            proc.kill()
        except psutil.Error:
            pass


def daemon_registry(tree):
    # A sibling of the disposable checkout, never a user's Gradle home.
    return tree.with_name(tree.name + "-daemons").resolve()


def native_command(case, tree, offline, *, benchmark=False, operation="test"):
    project = tree / case.root
    maven = case.build == "maven"
    wrapper = ("mvnw" if maven else "gradlew") + ((".cmd" if maven else ".bat") if os.name == "nt" else "")
    tool = next((p / wrapper for p in [project, *project.parents]
                 if p.is_relative_to(tree) and (p / wrapper).is_file()), None)
    command = [str(tool) if tool else ("mvn" if maven else "gradle")]
    if tool and os.name != "nt" and not os.access(tool, os.X_OK):
        command.insert(0, "sh")
    if benchmark and not maven:
        command.append(f"-Dorg.gradle.daemon.registry.base={daemon_registry(tree)}")
        if operation == "stop":
            return [*command, "--stop"]
    if offline:
        command.append("--offline")
    if maven:
        command += ["-B", "-ntp"]
        if case.module != ".":
            command += ["-pl", case.module, "-am"]
            if operation != "compile":
                command.append("-Dsurefire.failIfNoSpecifiedTests=false")
        if operation == "compile":
            return [*command, *case.flags, "compile"]
        selectors = ",".join((*case.native_extra_tests, case.test))
        return [*command, *case.flags, "-Dtest=" + selectors, case.phase]
    task = case.native_task or case.task or (":" + case.module.replace("/", ":") + ":test" if case.module != "." else ":test")
    from jolink_runtime.launch.gradle_probe import gradle_arguments, wrapper_version

    # Wrapper scripts do not interpret GRADLE_ARGS. Give both lanes the same repositories.
    user_args = gradle_arguments(project)
    command += ["--console=plain", "--no-scan"]
    if not benchmark:
        command += ["--no-build-cache", "--no-daemon", "-I", str(Path(__file__).with_name("compile-timing.gradle"))]
    command += [*user_args.argv(), *case.flags]
    if operation == "compile":
        return [*command, task.rpartition(":")[0] + ":classes"]
    if operation == "rerun":
        version = wrapper_version(project)
        if version and tuple(map(int, version.split(".")[:2])) >= (7, 6):
            return [*command, task, "--rerun", "--tests", case.test]
        command += ["-I", str(Path(__file__).with_name("rerun-test.gradle")), "-Djolink.testTask=" + task]
    return [*command, task, "--tests", case.test]


def xml_results(files, test, *, benchmark=False):
    counts = dict(tests=0, passed_count=0, failed_count=0, skipped_count=0)
    reports = set(files)
    for file in reports:
        # TestNG can mirror Surefire's report in junitreports/ for the same run.
        if file.parent.name == "junitreports" and file.parent.parent / file.name in reports:
            continue
        root = ElementTree.parse(file).getroot()
        if benchmark:
            version = root.find("./properties/property[@name='java.version']")
            if version is not None and (match := re.match(r"(?:1\.)?(\d+)", version.get("value", ""))):
                counts["test_jdk"] = int(match[1])
        for row in root.iter("testcase"):
            name = row.get("classname") or root.get("name", "")
            if name.split("$")[0] != test:
                continue
            counts["tests"] += 1
            if row.find("skipped") is not None:
                counts["skipped_count"] += 1
            elif row.find("error") is not None or row.find("failure") is not None:
                counts["failed_count"] += 1
            else:
                counts["passed_count"] += 1
    return counts


def native(case, tree, env, log, options, *, operation="test"):
    project = tree / case.root
    module = project / case.module
    reports = module / ("target/surefire-reports" if case.build == "maven" else "build/test-results")
    def stamps():
        return {p: p.stat().st_mtime_ns for p in reports.rglob("TEST-*.xml")}
    before = stamps()
    benchmark = getattr(options, "benchmark", False)
    cmd = native_command(case, tree, options.offline, benchmark=benchmark, operation=operation)
    if case.build == "maven" and not benchmark:
        env = dict(env, MAVEN_OPTS=env.get("MAVEN_OPTS", "") + _MAVEN_CLOCK)
    with log.open("wb") as out:
        start = time.monotonic()
        process = subprocess.Popen(cmd, cwd=project, env=env, stdout=out, stderr=subprocess.STDOUT)
        try:
            with nullcontext() if benchmark else Memory(process.pid) as memory:
                code = process.wait(options.timeout)
        finally:
            if process.poll() is None:
                terminate(process.pid)
                process.wait()
    elapsed = (time.monotonic() - start) * 1000
    if operation == "compile":
        return dict(exit_code=code, command=cmd, wall_ms=round(elapsed, 2), passed=code == 0)
    counts = xml_results([p for p, t in stamps().items() if before.get(p) != t], case.test, benchmark=benchmark)
    return dict(counts, exit_code=code, command=cmd, wall_ms=round(elapsed, 2),
                passed=code == 0 and counts["passed_count"] > 0 and not counts["failed_count"],
                **(memory.metrics(native_log=log, system=case.build) if memory else {}))


FIELDS = ("status", "test_run_id", "passed", "passed_count", "tests", "failed_count", "skipped_count",
          "bootstrap_ms", "compile_ms", "runner_ms", "test_ms", "total_ms", "compiled_source_count",
          "compile_backend", "compile_backend_reasons", "error_code", "error", "error_type", "message", "source_changes_pending",
          "build_world_changes_pending", "test_task", "gradle_stage", "gradle_timing_ms",
          "gradle_reason", "gradle_task", "gradle_dependency", "gradle_plugin")


async def fast_test(session, case, tree, home, process, log, options, *, jdt_edit=False, operation="test"):
    async def call(tool, **args):
        result = await session.call_tool(tool, {**args, "detail":True})
        if not result.structuredContent:
            raise ValueError(f"MCP returned no structured {tool} result: {str(result.content)[:300]}")
        return result.structuredContent

    offset = log.stat().st_size
    # A small incremental build can finish in less than one normal sampling interval.
    benchmark = getattr(options, "benchmark", False)
    memory = Memory(process.pid, interval=0.005 if jdt_edit else 0.02)
    with nullcontext() if benchmark else memory:
        start = time.monotonic()
        try:
            async with asyncio.timeout(options.timeout):
                if operation == "compile":
                    result = await call("java_compile", project_path=str(tree / case.root / case.module), scope="main")
                else:
                    result = await call("java_run_tests", project_path=str(tree / case.root), tests=[case.test],
                                        **({"gradle_test_task": case.task} if case.task else {}))
                key = "compile_id" if operation == "compile" else "test_run_id"
                while result.get("status") == "running":
                    result = await call("java_status", **{key:result[key]})
        except TimeoutError:
            result = {"status": "failed", "error_code": "REGRESSION_CALL_TIMEOUT"}
        elapsed = (time.monotonic() - start) * 1000
    with log.open("rb") as stream:
        stream.seek(offset)
        trace = stream.read().decode("utf-8", errors="replace")
    # Keep historical report columns stable across the V2 response change.
    env_info = result.get("environment", {})
    row = {k: result[k] for k in FIELDS if k in result}
    row.update({key + "_ms": value for key, value in result.get("timing_ms", {}).items()
                if key + "_ms" in FIELDS})
    for column, field in (("total_ms", "elapsed_ms"), ("compiled_source_count","compiled"),
                          ("skipped_count","skipped"), ("failed_count","failed")):
        if field in result:
            row[column] = result[field]
    if env_info.get("backend"):
        row["compile_backend"] = env_info["backend"]
    if env_info.get("backend_reasons"):
        row["compile_backend_reasons"] = env_info["backend_reasons"]
    if row.get("error_code") == "REGRESSION_CALL_TIMEOUT":
        stages = re.findall(r"gradle\.phase operation=(\w+) stage=(\w+)", trace)
        if stages and stages[-1][1] != "finished":
            row["gradle_operation"], row["gradle_stage"] = stages[-1]
    metrics = memory.metrics(trace, backend=row.get("compile_backend"))
    if benchmark:
        metrics = {"builds": metrics.get("builds", []), "environment": env_info}
    row.update(wall_ms=round(elapsed, 2), **metrics)
    if row.get("builds") and not row.get("compile_backend"):
        row["compile_backend"] = "jdt"
    success = (result.get("ok") and result.get("status") in ("compiled", "up_to_date")
               if operation == "compile" else result.get("passed") and result.get("passed_count"))
    row["passed"] = bool(success and not result.get("source_changes_pending") and not result.get("build_world_changes_pending"))
    return row


async def run_lane(case, tree, home, env, directory, lane, options, rounds):
    """One MCP session across cold, warm and all edits. Never share project outputs."""
    async def sequence(run, outputs):
        for label, number in [("cold", 0), ("warm", 0), *[(f"edit-{n}", n) for n in range(1, options.rounds+1)]]:
            if label == "warm" and lane == "native":
                continue
            marker = apply_edit(case, tree, number) if number else None
            row = await run(label)
            if marker:
                row["marker"] = marker
                row["marker_verified"] = has_marker(outputs, case, marker)
            rounds[label] = row
            peak = row["compile_peak_rss_bytes"]
            memory = f" compile RSS {peak / 1048576:.1f} MiB (n={row['compile_samples']})" if peak else ""
            print(f"  {lane} {label}: {row.get('error_code') or row.get('passed')} {row['wall_ms']}ms{memory}", flush=True)
            if not row["passed"] and not row.get("tests"):
                break

    if lane == "native":
        async def build(label):
            return native(case, tree, env, directory / f"native-{label}.log", options)
        await sequence(build, tree / case.root / case.module)
        return

    async with mcp_session(case, tree, home, env, directory / "mcp.log", options) as (run, outputs):
        async def test(label):
            jdt_edit = label.startswith("edit-") and rounds["cold"].get("compile_backend") == "jdt"
            return await run(jdt_edit=jdt_edit)
        await sequence(test, outputs)


@asynccontextmanager
async def mcp_session(case, tree, home, env, log, options):
    cache = tree.parent / ("cache-" + tree.name if getattr(options, "benchmark", False) else "cache")
    env = dict(env, XDG_CACHE_HOME=str(cache), JOLINK_LOG_LEVEL="INFO", PYTHONPATH=str(ROOT / "src"))
    if os.name == "nt":
        env["LOCALAPPDATA"] = str(cache)
    params = StdioServerParameters(command=sys.executable, args=["-m", "jolink_runtime.transport.stdio"],
                                    env=env, cwd=ROOT)
    parent = psutil.Process()
    previous = set(parent.children())
    with log.open("w", encoding="utf-8") as output:
        async with stdio_client(params, errlog=output) as (reader, writer):
            process, = set(parent.children()) - previous
            async with ClientSession(reader, writer) as session:
                async with asyncio.timeout(options.timeout):
                    await session.initialize()
                    config = await session.call_tool("java_project_config", {
                        "project_path":str(tree / case.root), "scope":"session",
                        "build_system":case.build, "build_jdk_home":str(home),
                    })
                    if config.isError:
                        raise ValueError(str(config.structuredContent))

                async def test(operation="test", *, jdt_edit=False):
                    return await fast_test(session, case, tree, home, process, log, options,
                                           jdt_edit=jdt_edit, operation=operation)
                yield test, cache / "jolink-runtime" / "fast-test"
