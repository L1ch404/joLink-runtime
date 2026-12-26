"""Per-scenario eligibility, paired statistics and a short developer-facing report."""
import csv
import json
import math
from pathlib import Path
from statistics import median


LABELS = {
    "single": "改 1 个生产文件后选测",
    "multi": "改 3 个生产文件后选测",
    "test": "只改测试后选测",
    "cold": "首次选测（含新会话）",
    "repeat": "重复请求（允许缓存）",
    "warm": "无改动，实际重跑测试",
    "reopen": "重开会话并重跑测试",
    "compile": "首次编译生产代码",
    "after_compile": "先编译再选测（合计）",
}


def elapsed(row):
    return row["wall_ms"] + row.get("setup_ms", 0)


def mismatch(a, b, compile_only=False):
    for lane, row in (("native", a), ("jolink", b)):
        if not row:
            return lane + " missing"
        if not row.get("passed"):
            outcome = row.get("task_outcome")
            return lane + " " + (row.get("error_code") or (outcome if outcome and outcome != "EXECUTED" else "failed"))
        if row.get("marker_verified") is False:
            return lane + " stale bytecode"
    if a.get("markers") != b.get("markers"):
        return "different edits"
    if not compile_only:
        if any(a.get(k) != b.get(k) for k in ("tests", "passed_count", "skipped_count")):
            return "test counts differ"
        jvm = b.get("environment", {}).get("test_jvm", {}).get("major")
        if jvm and a.get("test_jdk") and jvm != a["test_jdk"]:
            return "test JVM versions differ"


def evaluate(data, rounds):
    """Keep slow FULL/fallback results. Never splice successful rounds from retries."""
    native, fast, case = data["native"], data["jolink"], data["case"]
    pairs, excluded = {}, {}
    data.update(pairs=pairs, excluded=excluded)
    errors = list(data["errors"])
    data.pop("cumulative_saved_ms", None)
    data.pop("breakeven", None)
    for name in LABELS:
        if name in ("single", "multi", "test"):
            if not data["plan"][name]:
                excluded[name] = "no suitable edit"
                continue
            keys = [f"{name}-{i+1}" for i in range(rounds)]
        elif name in ("compile", "after_compile") and not data["plan"]["single"]:
            excluded[name] = "no production edit"
            continue
        else:
            keys = [name]
        if name != "compile" and (case["native_extra_tests"] or case["phase"] != "test"):
            excluded[name] = "additional native work"
            continue
        values = []
        for key in keys:
            nk = "warm" if key == "repeat" and case["build"] == "maven" else key
            a, b = native.get(nk), fast.get("warm" if key == "repeat" else key)
            reason = mismatch(a, b, key == "compile")
            if not reason and (key == "compile" or name in ("single", "multi", "test")):
                if not all(r.get("marker_verified") and r.get("markers") for r in (a, b)):
                    reason = "missing bytecode evidence"
            if (key == "repeat" and a and b and b["passed"] and a.get("exit_code") == 0
                    and a.get("task_outcome") in ("UP-TO-DATE", "FROM-CACHE")):
                reason = None
            if reason:
                excluded[name] = reason
                errors.append(key + ": " + reason)
                break
            values.append([elapsed(a), elapsed(b)])
        else:
            if name == "after_compile":
                if "compile" not in pairs:
                    excluded[name] = "missing compile"
                    continue
                values = [[a+b for a, b in zip(values[0], pairs["compile"])]]
            pairs[name] = [round(median(v), 2) for v in zip(*values)]

    if "single" in pairs and "cold" in pairs:
        balance = [round(elapsed(native["cold"]) - elapsed(fast["cold"]), 2)]
        for i in range(1, rounds+1):
            key = f"single-{i}"
            balance.append(round(balance[-1] + elapsed(native[key]) - elapsed(fast[key]), 2))
        data["cumulative_saved_ms"] = balance
        data["breakeven"] = next((i for i, value in enumerate(balance) if value >= 0), None)
    return errors


SIZES = {100: "1–100", 500: "101–500", 2000: "501–2000", math.inf: ">2000"}


def size_group(n):
    return next(label for limit, label in SIZES.items() if n <= limit) if n else "未知"


def stats(pairs):
    native, jolink = zip(*pairs)
    def p90(xs):
        return sorted(xs)[math.ceil(len(xs) * .9) - 1] / 1000
    return dict(n=len(pairs), faster=sum(n > j for n, j in pairs),
                slower=sum(n < j for n, j in pairs),
                native=median(native)/1000, jolink=median(jolink)/1000,
                native_p90=p90(native), jolink_p90=p90(jolink),
                saved=median(n-j for n, j in pairs)/1000,
                speedup=median(n/j for n, j in pairs))


def project_row(data, rounds):
    case = data["case"]
    native, fast = data["native"], data["jolink"]
    count = data.get("plan", {}).get("main_files")
    pid = native.get("cold", {}).get("daemon_pid")
    test_builds = fast.get("after_compile", {}).get("builds", [])
    row = dict(suite=case["suite"], repo=case["repo"], commit=case["commit"], build=case["build"],
               jdk=case["jdk"], files=count, size=size_group(count), status=data["status"],
               native_ok=native.get("cold", {}).get("passed", False),
               jolink_ok=fast.get("cold", {}).get("passed", False),
               backend=fast.get("cold", {}).get("compile_backend"),
               repeat=native.get("repeat", {}).get("task_outcome"),
               test_daemon_pid=pid, compile_daemon_pid=native.get("compile", {}).get("daemon_pid"),
               daemon_reused=all(native.get(f"single-{n+1}", {}).get("daemon_pid") == pid
                                 for n in range(rounds)) if pid and "single-1" in native else None,
               full_edits=sum(b.get("actual") == "FULL" for k, v in fast.items()
                              if k.startswith(("single-", "multi-", "test-")) for b in v.get("builds", [])),
               recompiled_main=sum(int(b["main_compiled"]) for b in test_builds)
               if test_builds and all("main_compiled" in b for b in test_builds) else None,
               breakeven=data.get("breakeven"),
               cumulative_saved_ms=(data.get("cumulative_saved_ms") or [None])[-1],
               reason="; ".join(data["problems"]))
    for name in LABELS:
        n, j = data.get("pairs", {}).get(name, (None, None))
        row[name+"_native_ms"] = n
        row[name+"_jolink_ms"] = j
        row[name+"_excluded"] = data.get("excluded", {}).get(name)
    return row


def benchmark_report(directory):
    results = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(directory.glob("*/*/*/result.json"))]
    config = json.loads((directory / "run.json").read_text(encoding="utf-8"))["config"]
    rounds = config["rounds"]
    rows = [project_row(data, rounds) for data in results]
    if not rows:
        return
    with (directory / "summary.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    edits = [r for r in rows if r["single_native_ms"] is not None]
    savings = [r for r in edits if r["cumulative_saved_ms"] is not None]
    lines = [f"# joLink 开发反馈 · {len(rows)}/{len(config['cases'])} 个项目", ""]
    if edits:
        s = stats([(r["single_native_ms"], r["single_jolink_ms"]) for r in edits])
        lines += [
            f"**改一个 Java 文件后，选测等待时间：{s['native']:.2f} 秒 → {s['jolink']:.2f} 秒。** "
            f"joLink 在 {s['faster']}/{s['n']} 个可比项目上更快。",
            "",
        ]
    if savings:
        lines += [
            f"算上首次选测，连续改 {rounds} 轮，"
            f"{sum(r['cumulative_saved_ms'] >= 0 for r in savings)}/{len(savings)} 个项目累计用时不超过原生。",
            "",
        ]
    lines += ["| 场景 | 可比项目 | Maven / Gradle | joLink |", "|---|---:|---:|---:|"]
    for name in ("cold", "single", "multi", "test"):
        pairs = [r["pairs"][name] for r in results if name in r.get("pairs", {})]
        if pairs:
            s = stats(pairs)
            lines.append(f"| {LABELS[name]} | {s['n']} | {s['native']:.2f}s | {s['jolink']:.2f}s |")
    lines += ["", "每个项目等权，展示耗时中位数。含原生回退和全量重编。",
              "", "[全部场景、分组与未配对原因](details.md) · [逐项目 CSV](summary.csv)"]
    (directory / "index.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
    details(directory, rows, config, savings)
    if config.get("compare"):
        compare(directory, Path(config["compare"]), results)


def compare(directory, baseline, results):
    """Match the same developer workflow. Missing or lost pairs stay visible."""
    with (directory / "changes.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["repo", "scenario", "status", "old_native_ms", "native_ms",
                         "old_jolink_ms", "jolink_ms", "jolink_delta_ms"])
        for result in results:
            case = result["case"]
            path = baseline / case["suite"] / case["repo"] / "result.json"
            old = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
            if not old or any(old.get(k) != result.get(k) for k in ("case", "java_version", "plan", "order")):
                writer.writerow([case["repo"], "", "missing baseline or different inputs"])
                continue
            for name in LABELS:
                before, after = (r.get("pairs", {}).get(name) for r in (old, result))
                if before and after:
                    writer.writerow([case["repo"], name, "paired", before[0], after[0], before[1], after[1],
                                     round(after[1] - before[1], 2)])
                elif before or after:
                    writer.writerow([case["repo"], name, "lost pair" if before else "new pair"])


def difference(seconds):
    if abs(seconds) < .005:
        return "基本持平"
    return ("少等" if seconds > 0 else "多等") + f" {abs(seconds):.2f} 秒"


def details(directory, rows, config, savings):
    rounds = config["rounds"]
    lines = ["# 测量明细", "",
             f"joLink `{config['jolink'][:12]}`，工作区有改动：{config['dirty']}，{config['platform']}，"
             f"离线：{config['offline']}。串行、交替顺序，每种编辑 {rounds} 轮，不采 RSS。",
             "首次选测、独立编译各用新工作区和独立的原生 Gradle Daemon，组内保留热进程。"
             "首次及重开含 MCP 初始化与配置，不计基准清理时间。",
             "规模按目标模块 src/main/java 文件数估算，不含依赖、生成源码或其他语言。时间为秒。", "",
             "## 每个项目仅一票", "",
             "| 场景 | 有效 | 原生 P50 / P90 | joLink P50 / P90 | 逐项目差额中位数 | 配对倍数 | 快 / 慢 |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    if config.get("compare"):
        lines.insert(2, "[与上轮逐项对照](changes.csv) · 正值为本轮等待更久。")

    def line(name, title, group):
        pairs = [(r[name+"_native_ms"], r[name+"_jolink_ms"]) for r in group if r[name+"_native_ms"] is not None]
        if pairs:
            s = stats(pairs)
            lines.append(("| " + title + " | {n} | {native:.2f} / {native_p90:.2f} | {jolink:.2f} / "
                          "{jolink_p90:.2f} | {delta} | {speedup:.2f}× | {faster} / {slower} |")
                         .format(**s, delta=difference(s["saved"])))

    for name, label in LABELS.items():
        line(name, label, rows)
    for field in ("build", "size", "backend"):
        groups = [*SIZES.values(), "未知"] if field == "size" else dict.fromkeys(r[field] for r in rows)
        for value in groups:
            line("single", f"单文件 · {value or '未识别'}", [r for r in rows if r[field] == value])
    if savings:
        lines += ["", "首次累计等待不超过原生（第 0 轮为首次选测）：",
                  "；".join(f"第 {i} 轮：{sum(r['breakeven'] == i for r in savings)} 项"
                           for i in range(rounds+1)) + f"；尚未回本：{sum(r['breakeven'] is None for r in savings)} 项。"]
    lines += ["", "## 首次选测及逐项目证据", "",
              f"已记录 {len(rows)} 项；原生通过 {sum(r['native_ok'] for r in rows)}，"
              f"joLink 通过 {sum(r['jolink_ok'] for r in rows)}，其中 JDT "
              f"{sum(r['jolink_ok'] and r['backend']=='jdt' for r in rows)}，原生后端 "
              f"{sum(r['jolink_ok'] and r['backend'] in ('maven_native','gradle_native') for r in rows)}。",
              "重复请求允许 Gradle 缓存命中；实际重跑只强制目标 Test 任务。"
              "同一项目的选测和独立编译应使用不同的原生 Gradle Daemon。单文件编辑复用首次选测 PID 为“是”，未确认记 —。", "",
              "| 项目 | 源码 | 后端 | 选测 / 编译 PID | 热复用 | 编辑 FULL | 首次回本轮次 | 说明 |",
              "|---|---:|---|---|---|---:|---:|---|"]
    for row in rows:
        notes = row["reason"] or "；".join(f"{title}: {row[k+'_excluded']}" for k, title in LABELS.items()
                                         if row[k+"_excluded"])
        link = f"[{row['repo']}]({row['suite']}/{row['repo']}/result.json)"
        daemon = {True: "是", False: "否", None: "—"}[row["daemon_reused"]]
        turn = row["breakeven"]
        if turn is None:
            turn = "未回本" if row["cumulative_saved_ms"] is not None else "—"
        pids = f"{row['test_daemon_pid'] or '—'} / {row['compile_daemon_pid'] or '—'}"
        lines.append(f"| {link} | {row['files'] or '—'} | {row['backend'] or '—'} | {pids} | {daemon} | "
                     f"{row['full_edits']} | {turn} | {notes or '—'} |")
    (directory / "details.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
