# Java development benchmark: 133 open-source projects

[简体中文](README.zh-CN.md) · [Project overview](../../../README.md) · [Per-project CSV](results.csv) · [Compatibility matrix](../../verified-compatibility.md)

December 27, 2026 · macOS 15.7.7 arm64 · joLink [eeead06](https://github.com/L1ch404/jolink-runtime/commit/eeead06a047fef3be9e260bc4743677d5498795b).
We measured **elapsed time to a compile or selected test result**. This excludes model inference, full test suites, application startup, HotSwap, and first-time installation.

## Results

After a one-file edit, joLink was faster on 93 of 107 comparable projects and slower on 14. The median per-project saving was 1.68 seconds. For the first test run, the native command was faster on 80 of 108 projects.

| Scenario | Pairs | Native | joLink | Paired speedup | Faster with joLink |
|---|---:|---:|---:|---:|---:|
| First production compile | 120 | 3.70 s | 5.01 s | 0.67× | 15 |
| First test run (new session) | 108 | 6.89 s | 7.37 s | 0.75× | 28 |
| Edit one production file | 107 | 3.16 s | 0.79 s | 2.84× | 93 |
| Edit three production files | 91 | 3.18 s | 0.75 s | 3.93× | 82 |
| Edit test code only | 100 | 2.98 s | 0.79 s | 2.70× | 87 |
| Repeat request (cache allowed) | 111 | 1.98 s | 0.69 s | 2.97× | 87 |
| Rerun without edits | 111 | 2.25 s | 0.69 s | 3.03× | 104 |
| Reopen and rerun | 103 | 2.31 s | 1.83 s | 1.12× | 61 |
| Compile, then test (total) | 105 | 8.37 s | 7.47 s | 0.89× | 33 |

Each project gets one vote. For repeated edits, take the median of five runs per project and per tool. Then compute each project's difference and ratio (native ÷ joLink) before taking the median across projects. A ratio above 1 favors joLink. **Dividing the two overall medians gives a different statistic.** For example, the median joLink time for “compile, then test” is lower, but only 33 of 105 individual projects were faster with joLink.

### Results by native test time

**Of 28 projects where native tests took over 5 seconds, 26 were faster with joLink. The median speedup was 8.30×.** The median per-project saving was 5.42 seconds per one-file edit and 28.60 seconds over the first test run and five edits combined.

We grouped projects by the median of five native runs after editing one production file (`single_native_ms` in the CSV). These are selected tests, not full builds. Groups with longer native waits saw larger median speedups, but that pattern does not predict an individual project's result.

| Native time | Projects | Native median | joLink median | Median speedup | Faster with joLink |
|---|---:|---:|---:|---:|---:|
| Under 3 s | 47 | 1.82 s | 0.64 s | 2.31× | 41/47 |
| 3 to under 5 s | 32 | 3.92 s | 0.98 s | 3.78× | 26/32 |
| 5 to under 10 s | 23 | 6.77 s | 0.75 s | 8.16× | 22/23 |
| 10 s and up | 5 | 17.87 s | 2.58 s | 23.14× | 4/5 |

All 28 projects above 5 seconds used JDT. Of those, 23 used Maven and 5 used Gradle. Only five projects took 10 seconds or more. Excluding the two longest native runs, Caffeine and Gradle Download Task, the other 26 projects still had a median speedup of 8.17×.

Here are four examples of faster runs and the only two slower cases in the over-5-second group. Each link points to the tested commit.

| Project | Native | joLink |
|---|---:|---:|
| [Apache Commons Lang](https://github.com/apache/commons-lang/tree/30975d5750c33b38b6bf19d7c2d129360416fff5) | 15.77 s | 0.49 s |
| [Apache Commons IO](https://github.com/apache/commons-io/tree/6fffc0f82397219f7902ff7b126bd42c8ac793e2) | 11.01 s | 0.48 s |
| [JFreeChart](https://github.com/jfree/jfreechart/tree/c5c7130c82b6352feb825fbb60e5837fd61bba96) | 7.67 s | 0.57 s |
| [Caffeine](https://github.com/ben-manes/caffeine/tree/9b5cd24e755280672fc78c110a021f2f3e7db54f) | 92.81 s | 2.58 s |
| [Spring AI (Chatbot)](https://github.com/ThomasVitale/llm-apps-java-spring-ai/tree/42bdf6ddd765b2da63fbc2c7563e663994ec93f1) | 7.30 s | 14.29 s |
| [Scaffold Clean Architecture](https://github.com/bancolombia/scaffold-clean-architecture/tree/7ad2d2110f6b76c0b55c2f3439449d9cbf8f4c1a) | 17.87 s | 22.02 s |

### When does setup pay off?

104 projects had both a comparable first test run and five subsequent edits to one production file. We summed actual elapsed times after each edit. Break-even means the first point where joLink's cumulative wait was no longer than the native workflow's.

- 25 projects broke even on the first run. By edits 1, 2, and 3 the cumulative counts were 53, 73, and 79.
- After five edits, 82 projects were faster overall and 22 were slower. Median time saved was **7.09 seconds**. We did not extrapolate beyond five edits.
- Three more projects had valid edit timings but their first native test result came from the build cache. We excluded them from the cumulative comparison.

### Where does it help?

| One production file edited | Pairs | Native | joLink | Paired speedup | Faster | Faster after five edits |
|---|---:|---:|---:|---:|---:|---:|
| Maven projects | 66 | 3.94 s | 0.70 s | 5.57× | 64 | 62/66 |
| Gradle projects | 41 | 1.82 s | 1.09 s | 1.88× | 29 | 20/38 |
| JDT backend | 96 | 3.14 s | 0.73 s | 4.05× | 90 | 81/93 |
| Native Maven backend | 5 | 3.08 s | 2.93 s | 1.00× | 3 | 1/5 |
| Native Gradle backend | 6 | 4.29 s | 11.63 s | 0.34× | 0 | 0/6 |

The first two rows group by project build tool. The last three group the same projects by joLink's compiler backend. Most gains came from JDT. When native compilation is required, joLink still pays for build preparation and its separate test runner. Small modules dominate this sample: 88 of 107 had 1–100 Java files in the target module's conventional `src/main/java` directory. These numbers are not representative of large enterprise projects.

## Coverage and exclusions

- We attempted all 82 Maven and 51 Gradle projects. 100 passed every applicable check. The other 33 had a failure or missing result, including tests that did not execute. This does not mean 33 joLink defects. One reference-only repository is outside the 133.
- 129 projects had a suitable production edit for the independent compilation check. Native compilation passed on 123, joLink on 121 (110 JDT, 11 native backend), and both on 120. First test runs passed on 113 and 117 respectively, a separate check.
- 26 projects were excluded from the one-file comparison: 17 had missing native rounds, 3 had missing joLink rounds, 4 lacked a suitable edit, and 2 required extra native tests or packaging. Eligibility is per scenario. A failure elsewhere does not remove a valid slow result.

### Lombok and Jackson

Passing tests do not guarantee the same JSON property names as a native build. Lombok 1.18.16–1.18.38 automatically copied certain Jackson field annotations, including `@JsonProperty`, to generated accessors. [Lombok 1.18.40 changed that default](https://projectlombok.org/changelog). joLink's JDT builds use a managed Lombok 1.18.48 agent; native Maven and Gradle builds keep the project's version.

In a [separate regression test](../../../tests/e2e/test_lombok_jackson.py), a field annotated with `@JsonProperty("iFrame")` used Lombok-generated getters and setters. The default `ObjectMapper` emitted only `iFrame` with a native Lombok 1.18.30 build, but also emitted `iframe` with the default JDT build. This example illustrates a specific configuration, not a failure rate in the 133-project sample. Verify JSON contracts with the native build and your application's actual serialization settings.

## Reproduce the workflow

Check out the commit above in an isolated development environment. Follow the [suite setup and isolation notes (Chinese)](../../../tests/regression/java/README.md) for JDKs, dependency caches, and external services. From the repository root:

```sh
uv run --locked python -m scripts.java_regression --run-release --benchmark
```

- Both sides use the same project revision, build JDK, module, test selection, and edits. The native side uses Maven or Gradle, preferring the project's wrapper. joLink runs over stdio MCP. Projects run serially with alternating order, separate checkouts, and no clean between edits.
- First tests and standalone compilation use separate fresh workspaces. Timings include MCP startup, configuration, and waiting for the final result. The native Gradle baseline keeps a warm Daemon within each sequence. Dependencies were prepared beforehand. 39 projects ran offline and 94 allowed online resolution, with matching conditions within each pair. The command does not recreate local mirrors or caches. Hardware, network, JDKs, and cache state affect timings.
- Each of five edits changes a marker without changing normal behavior. Finding it in the class file verifies updated bytecode, not that a test called that method. We match selected classes and test, pass, and skip counts, not every parameterized case ID. Real execution requires a fresh native test report. Full rebuilds and native fallbacks still count.
- `repeat` allows a cache hit. `warm` requires actual execution, forcing only the selected Gradle test task. `reopen` keeps disk outputs, opens a new MCP session, and invokes the native command again with its existing Daemon available.

The [CSV](results.csv) lists pinned commits, build JDKs, paired timings in milliseconds, individual one-file edit rounds, and exclusions. `issue` reports one representative problem. A blank is not zero. `breakeven` is the first break-even round. `cumulative_saved_ms` includes the first test run and five edits; negative means slower. See the [60](../../../tests/regression/java/jre-60.json), [40](../../../tests/regression/java/jre-40.json), [25](../../../tests/regression/java/jre-25.json), and [9](../../../tests/regression/java/blind-9.json) manifests for modules, tests, and edit sites.

## Footprint

These observations are separate from the 133-project run.

- The locally built `0.1.0a15` wheel was 1,106,497 bytes. With an empty cache and default configuration, the [Temurin 21 JRE archive (Chinese)](../../jdt-worker-jre-evaluation.zh-CN.md) is 38.2–49.6 MiB depending on platform. The 26 pinned [Eclipse bundles](../../../src/jolink_runtime/launch/jdt-product-candidate.json) and Lombok agent total about 21.0 MiB. Together these are about 59–71 MiB of downloads, excluding the wheel, Python and project dependencies, and extracted disk space.
- On macOS arm64, we launched the installed wheel in three independent Python 3.11 sessions with a warm download cache. After `initialize` and `tools/list`, we waited four seconds and sampled RSS ten times at 100 ms intervals. The session medians were 61.2, 46.8, and 62.3 MiB. No compiler, test, or application JVM was running. See [separate compiler measurements (Chinese)](../../jdt-worker-jre-evaluation.zh-CN.md).
- The compact JSON returned by `tools/list` matches the [V2 tokenizer inputs (Chinese)](../../mcp-interaction-design-v2.zh-CN.md#tokens). Tool definitions alone do not measure a client's billable usage, hook reminders, conversation, or tool results.
