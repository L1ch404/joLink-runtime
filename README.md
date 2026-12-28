# joLink Runtime

<!-- mcp-name: io.github.L1ch404/jolink-runtime -->

English | [简体中文](README.zh-CN.md)

**joLink is a lightweight MCP server that lets AI coding agents compile, test, run, and debug Java projects locally without opening an IDE.**

After an edit, your agent can run the relevant tests and apply the change to a running service. If an endpoint still returns the wrong result, the agent can set a breakpoint and inspect the values that sent the request down the wrong branch.

**After a one-file Java edit, joLink delivered a median 2.84× speedup when rerunning selected tests.** It beat the project's Maven or Gradle command in 93 of 107 comparable open-source projects.

**The median speedup reached 8.3× for the 28 projects where the native command took over 5 seconds.** joLink was faster in 26 of them.

[Install](#install) · [Benchmarks](#benchmarks) · [Example](#what-it-can-do) · [Usage guide](docs/usage.md)

## Benchmarks

We tried **133 open-source projects at pinned commits**. For each project we made the same edits, selected the same tests, and timed both joLink and the project's Maven or Gradle command until the final result arrived.

### How long do your tests usually take?

We grouped projects by the time Maven or Gradle took to run the selected tests after a one-file production edit. We calculated speedup for each project (native time ÷ joLink time), then took the median.

| Native time | Projects | Native median | joLink median | Median speedup | Faster with joLink |
|---|---:|---:|---:|---:|---:|
| Under 3 s | 47 | 1.82 s | 0.64 s | 2.31× | 41/47 |
| 3 to under 5 s | 32 | 3.92 s | 0.98 s | 3.78× | 26/32 |
| 5 to under 10 s | 23 | 6.77 s | 0.75 s | 8.16× | 22/23 |
| 10 s and up | 5 | 17.87 s | 2.58 s | 23.14× | 4/5 |

All 28 projects above 5 seconds used JDT, and 23 were Maven projects. Only five projects took 10 seconds or more. This sample cannot predict performance on large codebases in general.

<details>
<summary>See one-file edit timings for four open-source projects</summary>

Each comparison uses the same selected tests after editing one production file, not the project's full test suite.

| Project | Native | joLink |
|---|---:|---:|
| Apache Commons Lang | 15.77 s | 0.49 s |
| Apache Commons IO | 11.01 s | 0.48 s |
| JFreeChart | 7.67 s | 0.57 s |
| Caffeine | 92.81 s | 2.58 s |

</details>

### How long do other development tasks take?

| Task | Paired projects | Maven / Gradle | joLink |
|---|---:|---:|---:|
| Compile production code for the first time | 120 | **3.70 s** | 5.01 s |
| Run selected tests for the first time | 108 | **6.89 s** | 7.37 s |
| Rerun tests without edits, forcing execution | 111 | 2.25 s | **0.69 s** |
| Edit one production file and test | 107 | 3.16 s | **0.79 s** |
| Edit three production files and test | 91 | 3.18 s | **0.75 s** |
| Edit test code only and rerun | 100 | 2.98 s | **0.79 s** |

**When does the initial setup pay off?** Of 104 projects with complete five-edit runs, 53 broke even by the first edit. Including the first test run and five edit–test cycles, 82 finished sooner with joLink. Median time saved was **7.09 seconds**.

After a one-file edit, joLink was faster on 64 of 66 Maven projects, with a median per-project speedup of **5.57×**. Against native Gradle with a warm Daemon, joLink was faster on 29 of 41 projects, with a median speedup of **1.88×**.

Times are medians. Of 133 projects, 100 passed all applicable checks. The other 33 had at least one failure or missing comparison. Each row includes only comparable results for that task. We did not time application startup or HotSwap in this run.

[Full report and reproduction steps](docs/benchmarks/java-133/README.md) · [Per-project data](docs/benchmarks/java-133/results.csv)

## Lightweight by design

joLink runs locally with the coding agent you already use, without opening a desktop IDE.

Projects share one cached compiler installation. Connecting to MCP doesn't start a Java compiler process. joLink starts it when a project needs compilation.

| Resource | What to expect |
|---|---|
| Download | The `0.1.0a15` wheel is about 1.1 MiB. A fresh installation downloads another 59–71 MiB of shared compiler and runtime assets by default, excluding Python and project dependencies. |
| Idle memory | About 61 MiB RSS for the MCP server alone on macOS arm64. The separate compiler process used about 276 MiB after the first build in an earlier PetClinic test. |
| Context | 12 MCP tools. With the DeepSeek V4 Flash tokenizer, the full tool definitions take 2,108 tokens, or 169 for just the test tool. Actual overhead depends on the client. |

[Measurement notes](docs/benchmarks/java-133/README.md#footprint) · [Compiler memory measurements (Chinese)](docs/jdt-worker-jre-evaluation.zh-CN.md)

## Install

You'll need your project's JDK and [uv](https://docs.astral.sh/uv/). You usually don't need to install Python separately.

**Open a new chat in your coding agent, copy the entire prompt below, and send it:**

```text
Install joLink MCP following this guide and enable the local Java discovery hook if supported.
https://github.com/L1ch404/jolink-runtime/blob/main/INSTALL.md
```

> [!NOTE]
> The discovery hook checks the local project directory and reminds your agent about joLink on prompts 1, 6, 11, … or at session start.
> It doesn't store or send conversations or run tests. MCP works without the hook.

If prompted, review the hook and reconnect MCP or restart your client. **Open a new chat in your Java project to verify the installation:**

```text
Call joLink MCP's java_status({}) once to verify the connection. If the hook is installed, check the client's hook logs.
Don't reinstall or write scripts. If anything is unclear, report it and stop.
```

The [installation guide](https://github.com/L1ch404/jolink-runtime/blob/main/INSTALL.md) covers Codex, Claude Code, Cursor, VS Code/Copilot, CodeBuddy, Gemini CLI, and other clients. The client starts the server with `uvx jolink-runtime@latest`.

The English guide uses official download sources. The [Chinese guide](https://github.com/L1ch404/jolink-runtime/blob/main/INSTALL.zh-CN.md) defaults to regional mirrors. The joLink mirror logs download requests and source IPs.

## What it can do

Ask your agent to investigate a concrete problem. For example:

> A score of 80 should be high risk, but the API says medium. Find out why, fix it, add boundary tests, and verify the same request again.

### How it works

joLink reads the build configuration from Maven or Gradle. Eclipse JDT keeps compilation state on disk so it can rebuild affected sources and reuse compatible outputs across compile, test, and launch requests. Tests run in a separate JVM. **Running a test does not silently update the code in a running application.**

When the agent calls `java_apply_changes`, joLink prefers JVM HotSwap for compatible changes to loaded classes and can restart the application when needed. For live debugging, the agent can use JDWP to inspect breakpoints, exceptions, stack frames, and variables.

Upgrading from the old four-tool API? Reconnect MCP to load the V2 tools. See the [usage guide and tool examples](docs/usage.md) and [technical documentation (Chinese)](docs/README.md).

## When to use it

[See compatibility results for 133 open-source projects](docs/verified-compatibility.md). The 117 projects that passed the first selected test run span 13 Maven and 29 Gradle versions. Check the [per-project CSV](docs/benchmarks/java-133/compatibility.csv) for JDKs, modules, and test classes.

- **Repeated edits benefit most.** For one quick test, a native command may be faster. Custom build steps, mixed languages, and annotation processors may require native compilation. All six comparable projects using joLink's native Gradle compiler backend were slower than direct Gradle after a one-file edit.
- **Keep your project's JDK.** Tested configurations include JDK 8, 11, 17, 21, and 25. The JDT compiler process uses a separate Temurin 21 JRE by default.
- **Lombok and Jackson.** Projects using Lombok 1.18.16–1.18.38 may rely on automatic copying of field annotations such as `@JsonProperty` to generated getters or setters. joLink's JDT builds can behave differently. Verify JSON contracts with your native build and the application's `ObjectMapper`. [See an example](docs/benchmarks/java-133/README.md#lombok-and-jackson).
- **HotSwap doesn't rerun initialization.** Method-body edits often work in place. Structural changes may require a restart. For changes to Spring beans, routing, or startup configuration, use `java_restart_app` and check the actual response.
- **Use only in trusted local development environments.** Don't expose JDWP to the public internet or use it for production debugging. Selected tests only cover what ran. Keep the project's Maven or Gradle workflow for full CI, packaging, and releases.

[Downloads and caching (Chinese)](docs/runtime-download-mirror.zh-CN.md) · [Compatibility notes (Chinese)](docs/java-compatibility-followup-2026-12.md) · [Development and testing](docs/usage.md#development)

## License

joLink's own code is [MIT-licensed](LICENSE). Downloaded Eclipse/Temurin runtimes
and installed Python dependencies retain their own licenses. See
[third-party notices and corresponding sources](THIRD_PARTY_NOTICES.md).
Offline runtime kits must be accompanied by the matching source kit and notices.
