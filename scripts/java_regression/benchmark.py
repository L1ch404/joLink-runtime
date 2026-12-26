"""Serial, paired developer workflows. Only ever edit disposable checkouts."""
from __future__ import annotations

import re
import subprocess
import time
from contextlib import asynccontextmanager
from dataclasses import replace

import psutil

from .cases import apply_edit, has_marker
from .measure import daemon_registry, mcp_session, native, native_command


# Only plain methods with a standalone opening line. No constructors or initializers.
_MODIFIERS = re.compile(rb"^\s*(?:(?:public|private|protected|static|final|synchronized|strictfp)\s+)*")
_METHOD = re.compile(
    rb"(?!return\b|new\b|else\b|switch\b|case\b)\w[\w.$<>?,\[\]]*\s+\w+\([^()]*\)"
    rb"(?:\s+throws\s+[\w., ]+)?\s*\{\s*$"
)


def anchor(tree, path):
    if path and path.resolve().is_relative_to(tree.resolve()):
        for number, line in enumerate(path.read_bytes().splitlines(), 1):
            if _METHOD.match(_MODIFIERS.sub(b"", line)):
                return f"{path.relative_to(tree).as_posix()}:{number}"


def edit_plan(case, tree):
    module = tree / case.root / case.module
    main = sorted((module / "src/main/java").rglob("*.java"))
    path = tree / case.edit.rsplit(":", 1)[0]
    is_test = "/test/java/" in "/" + case.edit
    test_path = case.test.replace(".", "/") + ".java"
    test = case.edit if is_test else anchor(tree, next(module.rglob(test_path), None))
    sites = [] if is_test else [case.edit]
    for source in main:
        if len(sites) == 3:
            break
        if source != path and (site := anchor(tree, source)):
            sites.append(site)
    return dict(main_files=len(main), single=sites[:1], multi=sites if len(sites) == 3 else [],
                test=[test] if test else [])


def gradle_outcome(log, command):
    i = command.index("--tests")
    task = command[i-2] if command[i-1] == "--rerun" else command[i-1]
    for line in log.read_text(errors="replace").splitlines():
        if line.startswith("> Task "):
            name, _, outcome = line[7:].partition(" ")
            if name == task or (":" not in task and name.endswith(":" + task)):
                return outcome or "EXECUTED"


def _log_pid(path):
    return int(path.name.removeprefix("daemon-").removesuffix(".out.log"))


def daemon_pid(root, tree, started):
    # A warm Daemon is not a child of gradlew. Match the invocation directory
    # in its own log rather than guessing from unrelated Java processes.
    for path in root.glob("*/daemon-*.out.log"):
        try:
            stat = path.stat()
            if stat.st_mtime_ns < started:
                continue
            with path.open("rb") as stream:
                stream.seek(max(0, stat.st_size - 65536))
                if str(tree).encode() in stream.read():
                    return _log_pid(path)
        except (OSError, ValueError):
            continue


@asynccontextmanager
async def session(case, tree, home, env, directory, lane, opts, label):
    if lane == "jolink":
        async with mcp_session(case, tree, home, env, directory / f"{label}.log", opts) as (call, outputs):
            async def submit(key, operation):
                return await call(operation)
            yield submit, outputs
        return

    async def run(key, operation="test"):
        log = directory / f"native-{key}.log"
        started = time.time_ns()
        row = native(case, tree, env, log, opts, operation=operation)
        if case.build == "gradle":
            row["daemon_pid"] = daemon_pid(daemon_registry(tree), tree, started)
            if operation != "compile":
                row["task_outcome"] = gradle_outcome(log, row["command"])
                if row["task_outcome"] in ("UP-TO-DATE", "FROM-CACHE", "SKIPPED", "NO-SOURCE"):
                    row["passed"] = False
        return row
    registry = daemon_registry(tree) if case.build == "gradle" else None
    if registry:
        registry.mkdir()
    try:
        yield run, tree / case.root / case.module
    finally:
        if registry and any(registry.glob("*/daemon-*.out.log")):
            stop_daemons(case, tree, env, directory / f"stop-{label}.log")


def stop_daemons(case, tree, env, log):
    # Stop through the same wrapper and private registry, never by PID or globally.
    processes = []
    for file in daemon_registry(tree).glob("*/daemon-*.out.log"):
        try:
            processes.append(psutil.Process(_log_pid(file)))
        except (psutil.NoSuchProcess, ValueError):
            pass
    cmd = native_command(case, tree, False, benchmark=True, operation="stop")
    with log.open("wb") as output:
        subprocess.run(cmd, cwd=tree / case.root, env=env, stdout=output,
                       stderr=subprocess.STDOUT, check=True, timeout=30)
    _, alive = psutil.wait_procs(processes, timeout=15)
    if alive:
        raise RuntimeError(f"Benchmark Daemon did not exit: {[p.pid for p in alive]}")


async def run_benchmark(case, tree, home, env, directory, lane, opts, data):
    rows, plan = data[lane], data["plan"]

    async def step(key, operation="test", edits=(), number=1, tag=""):
        markers = []
        for i, site in enumerate(edits):
            target = replace(case, edit=site)
            # The three-file edit continues the first file's edit sequence.
            continued = tag == "multi" and i == 0
            marker = apply_edit(target, source, number + (opts.rounds if continued else 0),
                                tag=("single" if continued else tag)+str(i)+"_", vary_size=True)
            markers.append((target, marker))
        row = await run(key, operation)
        if markers:
            row["markers"] = [marker for _, marker in markers]
            row["marker_verified"] = all(has_marker(outputs, target, marker) for target, marker in markers)
        rows[key] = row
        print(f"  {lane} {key}: {row.get('error_code') or row.get('task_outcome') or row['passed']} "
              f"{row['wall_ms']}ms", flush=True)
        # A cached test is not a fresh execution. Exclude its pair, but a verified
        # class update still leaves a valid checkout for the next distinct edit.
        cached = row.get("exit_code") == 0 and row.get("task_outcome") in ("UP-TO-DATE", "FROM-CACHE")
        return (row["passed"] or cached) and row.get("marker_verified", True)

    source = tree
    started = time.monotonic()
    async with session(case, tree, home, env, directory, lane, opts, "mcp") as (run, outputs):
        setup = (time.monotonic() - started) * 1000
        valid = await step("cold")
        rows["cold"]["setup_ms"] = round(setup, 2)
        if valid:
            for group in ("single", "multi", "test"):
                if plan[group]:
                    for n in range(1, opts.rounds+1):
                        if not await step(f"{group}-{n}", edits=plan[group], number=n, tag=group):
                            valid = False
                            break
                if not valid:
                    break
                if group == "single":
                    if lane == "native" and case.build == "gradle":
                        await step("repeat")
                    await step("warm", "rerun")
        if valid and lane == "native":
            # A fresh CLI process, but retain the developer's warm build daemon.
            await step("reopen", "rerun")
    if valid and lane == "jolink":
        started = time.monotonic()
        async with session(case, tree, home, env, directory, lane, opts, "reopen") as (run, outputs):
            setup = (time.monotonic() - started) * 1000
            await step("reopen", "rerun")
            rows["reopen"]["setup_ms"] = round(setup, 2)

    if plan["single"]:
        source = tree.with_name(tree.name + "-compile")
        started = time.monotonic()
        async with session(case, source, home, env, directory, lane, opts, "compile") as (run, outputs):
            setup = (time.monotonic() - started) * 1000
            compiled = await step("compile", "compile", plan["single"], tag="compile")
            rows["compile"]["setup_ms"] = round(setup, 2)
            if compiled:
                await step("after_compile")
