# Verified Java project compatibility

[简体中文](verified-compatibility.zh-CN.md) · [Project overview](../README.md) · [Usage guide](usage.md)

**This compatibility matrix comes from 133 open-source Java projects at pinned commits.** The first selected test run passed in 117 projects with joLink. 100 passed every applicable benchmark check. These results cover specific modules, test classes, and operations, not whole-project CI, application startup, or production readiness.

[All 133 project records (CSV)](benchmarks/java-133/compatibility.csv) · [Benchmark and reproduction steps](benchmarks/java-133/README.md) · [Known issues (Chinese)](java-compatibility-followup-2026-12.md)

## What worked in real projects?

| Check (number of projects) | Maven | Gradle | Total |
|---|---:|---:|---:|
| Attempted | 82 | 51 | 133 |
| Standalone production compile with verified bytecode | 77/81 | 44/48 | 121/129 |
| First selected test run passed | 72 | 45 | 117 |
| Of those, JDT / native compiler backend | 67 / 5 | 37 / 8 | 104 / 13 |
| Passed again without edits and reported zero files compiled | 72 | 45 | 117 |
| Five passing single-file production edits with updated bytecode | 71 | 42 | 113 |
| Passed after reopening MCP and reported zero files compiled | 68 | 41 | 109 |
| Passed every applicable benchmark check, including native comparisons | 64 | 36 | 100 |

Rows overlap. Four projects had no suitable production edit for standalone compilation. An earlier failure can prevent a later check from running. Projects requiring extra native tests or packaging can provide behavioral evidence without contributing a paired speed measurement.

## Build tools and JDKs

The **117 projects with a passing first test run** cover 13 Maven and 29 Gradle versions. Each version listed below had at least one passing example on that build JVM. A dash means no passing example in this sample, not lack of support. These are individual versions, not continuous ranges.

| Build JVM | Maven versions | Gradle versions | Projects passing the first run |
|---:|---|---|---:|
| 8 | 3.6.1, 3.9.11 | 4.10.2 | 11 |
| 11 | — | 6.0.1 | 1 |
| 15 | — | 6.7.1 | 1 |
| 17 | 3.8.5, 3.8.7, 3.9.6, 3.9.9, 3.9.10, 3.9.11, 3.9.12, 3.9.16, 3.10.0, 3.10.2 | 7.6, 8.1.1, 8.4, 8.5, 8.8, 8.10.2, 8.13, 8.14.3, 9.2.1, 9.8.0, 9.9.3, 9.9.4 | 65 |
| 21 | 3.9.6, 3.9.9, 3.9.11, 3.9.16, 3.10.2 | 8.4, 8.5, 8.7, 8.14, 8.14.1, 9.3.1, 9.4.0, 9.4.1, 9.5.0, 9.6.1, 9.7.1, 9.8.0, 9.8.2, 9.9.1, 9.9.2 | 25 |
| 23 | — | 8.11.1 | 1 |
| 24 | — | 8.14.3 | 1 |
| 25 | 3.9.3, 3.9.11, 3.10.1 | 9.2.1, 9.3.1, 9.5.1, 9.8.2, 9.9.1, 9.9.2, 9.9.3 | 11 |
| 27 | — | 9.9.4 | 1 |

**Version evidence:** 79 projects used a wrapper (28 Maven, 51 Gradle). For those, the version comes from the wrapper configuration at the tested commit. For the other 54, it comes from the local Maven distribution selected by the run environment. These are not independently reported version strings from every MCP process. Build JVM, compiler targets, and test JVM come from the `environment` returned by joLink on the first test run.

- Observed production `target` values were 7, 8, 11, 15, 17, 21, 23, 24, and 25. Tests ran on JVMs 8, 11, 15, 17, 21, 23, 24, and 25. All three projects targeting Java 7 used native Maven compilation, not JDT.
- Caffeine requested JDK 21 but Gradle ran on 27. Its compiler target and test JVM were both 11. **That does not establish Java 27 source or application support.** See [how to set the build, application, and test JDKs separately](usage.md).

## Single-module and multi-module examples

These examples passed all applicable checks. Counts are passed / total for the **selected test class**, not the entire repository. Each link points to the tested commit.

| Project | Build tool | Module or task | Build JVM | Main / test target | Test JVM | First test run |
|---|---|---|---:|---:|---:|---:|
| [Commons Lang](https://github.com/apache/commons-lang/tree/30975d5750c33b38b6bf19d7c2d129360416fff5) | Maven 3.9.11 | Root | 17 | 8 / 8 | 17 | 6/6 |
| [PetClinic](https://github.com/spring-projects/spring-petclinic/tree/1a87d2987d2cb7bd4247859db286b068cad1c40c) | Maven 3.10.2 | Root | 17 | 17 / 17 | 17 | 2/2 |
| [Brigadier](https://github.com/Mojang/brigadier/tree/9ba4f13c0fe82b07c08c2dc2d8043f075ffd0d98) | Gradle 4.10.2 | `:test` | 8 | 8 / 8 | 8 | 65/65 |
| [Gson](https://github.com/google/gson/tree/b222bd63834fe33649c621ecf25b8b1d1f9b0640) | Maven 3.9.11 | `gson` | 17 | 8 / 17 | 17 | 35/35 |
| [light-4j](https://github.com/networknt/light-4j/tree/1f9a11cab6982b6224b0d16fbacedb3d13c923a8) | Maven 3.9.3 | `mask` | 25 | 25 / 25 | 25 | 8/8 |
| [RealWorld](https://github.com/1chz/realworld-java21-springboot3/tree/93e018e9a769dadae5a80b922d649bd7c79545cd) | Gradle 8.5 | `:module:core:test` | 21 | 21 / 21 | 21 | 4/4 |
| [Caffeine](https://github.com/ben-manes/caffeine/tree/9b5cd24e755280672fc78c110a021f2f3e7db54f) | Gradle 9.9.4 | `:caffeine:test` | 27 | 11 / 11 | 11 | 3092/3092 |
| [JUnit Framework](https://github.com/junit-team/junit-framework/tree/b6e22608df0857a96e0aa0ec4adce42f3a7badb9) | Gradle 9.9.3 | `:jupiter-tests:test` | 25 | 17 / 25 | 25 | 7/7 |
| [WireMock](https://github.com/wiremock/wiremock/tree/b229b8ba41e94016ce6b8b267003f3e057f3b583) | Gradle 9.9.3 | `:test` | 17 | 17 / 17 | 17 | 9/9 |
| [CycloneDX](https://github.com/CycloneDX/cyclonedx-gradle-plugin/tree/83c4d1db7727e5dd0867b1571a4f92b510ce8e03) | Gradle 9.9.1 | `:testJava25` | 25 | 8 / 8 | 25 | 10/10 |

- **Entry points:** Commons Lang and PetClinic ran as single-module Maven projects. Of the 117 passing first runs, 50 selected a submodule (27 Maven, 23 Gradle). Examples include Gson's `gson` and RealWorld's `:module:core`.
- **Compilation graph:** 30 runs explicitly reported at least two modules (12 Maven, 18 Gradle), including 28 of those 50 submodule selections. WireMock's root task involved 10 modules. The JUnit Framework selection involved 15. This is not a count of all modules in the repository. Missing module counts do not imply a single module.
- **Different targets and tasks:** Gson targeted Java 8 for production and 17 for tests. JUnit Framework targeted 17 and 25. CycloneDX ran `:testJava25`. JUnit Framework, WireMock, and CycloneDX used Gradle compilation before joLink ran the tests.

### Where coverage stops

- 16 projects did not pass the first test run. Native tests passed on jgitver, Javalin, and Checkstyle; joLink encountered invalid test JVM arguments, ambiguous module selection, and ambiguous Maven compiler executions respectively. The other 13 had no passing native run either. That alone does not establish a cause.
- Another 17 passed the first test run but not every applicable check. For example, Jackson XML passed 9/9 initially but a later test-source edit failed to compile. Three projects had cached native results rather than fresh first executions.
- All 133 cases ran on macOS arm64 over stdio MCP at [eeead06](https://github.com/L1ch404/jolink-runtime/commit/eeead06a047fef3be9e260bc4743677d5498795b). This run does not establish equivalent coverage for Windows, Linux, or application startup.

<details>
<summary>How to read the per-project CSV</summary>

Match `repo` and `commit` to the [timing data](benchmarks/java-133/results.csv). `tool_version` and `version_source` identify the build tool and evidence source. `requested_jdk` is the requested version; `build_jvm` and `test_jvm` are observed. `root` is the build root and `module` the selected directory relative to it (`.` means root). `module_count` is populated only when reported.

`first_test` and `backend` describe the first joLink test run. `main_compile` is a separate production compilation in a clean checkout. `*_edits_passed` counts passing rounds with verified bytecode, up to five per scenario. `benchmark` is the overall check status; `issue` lists one representative problem. Blank means no evidence or not applicable, not zero.

</details>

## Supplement: release fixtures outside the 133 projects

December 28, 2026 · macOS 15.7.7 arm64 · joLink 0.1.0a15. These additional checks cover launch, HotSwap, and restart. The fixtures are not a subset of the 133 repositories.

We verified **50 combinations: 18 single-module and 32 two-module builds** using an independently installed wheel over real stdio MCP. For example, for a multi-module Maven build running on JDK 17 and targeting Java 8, use the Maven reactor column in the JDK 17 / Java target 8 row.

- **JDK** is the Java major version used by the build tool, test JVM, and application JVM in this check. Java 8 is also known as 1.8.
- **Java target** is the `source` and `target` level used for both production and test code. Compiling to Java 8 bytecode on JDK 17 does not restrict API use to Java 8 or establish that the app ran on JDK 8.
- Cells list **specific passing releases**, not continuous version ranges. Two-module projects had an `app` depending on `lib`, with requests issued from `app`. A dash means untested here.

| JDK | Java target | Maven single | Maven reactor | Gradle single | Gradle multi-project |
|---:|---:|---|---|---|---|
| 8 | 8 | 3.9.11 | 3.3.3, 3.3.9, 3.5.4, 3.6.1, 3.9.11 | 4.10.2, 5.2.1 | 4.10.2, 5.2.1 |
| 11 | 8 | 3.9.11 | 3.6.3, 3.8.4 | 7.6 | 6.9.4 |
| 11 | 11 | 3.9.11 | 3.9.11 | 6.9.4 | 6.9.4 |
| 17 | 8 | 3.9.11 | 3.8.7, 3.9.6, 3.9.9, 3.9.11 | 8.14 | 7.6, 8.14, 9.9.3 |
| 17 | 17 | 3.9.11 | 3.9.11 | 7.6, 8.14 | 7.6, 8.14 |
| 21 | 8 | 3.9.11 | 3.9.16, 3.10.2, 3.10.3 | — | 9.9.2 |
| 21 | 21 | 3.9.11 | 3.9.11, 3.10.3 | 8.14, 9.9.2 | 8.14, 9.9.2 |
| 25 | 25 | 3.9.11 | 3.9.11 | 9.9.4 | 9.9.4 |

**What passed:** `java_compile(scope="test")` compiled production and test sources. `java_run_tests` passed without recompiling. After `java_start_app`, a loopback HTTP request returned the original value. A method-body edit followed by `java_apply_changes` changed the response without changing the JVM PID. `java_restart_app` changed the PID and preserved the new response. We updated the test assertion and reran it successfully. In two-module builds, the HTTP response also included a value from the upstream library.

<details>
<summary>Test conditions and related checks</summary>

- We adapted the [distribution verification fixture](../scripts/verify_distribution.py) to create temporary one- and two-module projects with fresh workspaces, JUnit 4.13.2, offline dependencies, ordinary Java syntax, and a local HTTP server. All listed combinations used JDT. This does not exercise every language feature or preview feature at those levels.
- Maven used explicitly selected local distributions and Maven Compiler Plugin 3.13.0 in the application module. For **Maven 3.9.6**, the offline cache lacked the default Surefire 3.2.2 and native tests could not resolve it either. The passing configuration explicitly selected Surefire 3.2.5.
- Gradle used the Groovy DSL and a local launcher for each distribution. Java compatibility settings used syntax accepted by that release, e.g. `java { … }` on 9.9.2. This does not test downloading a wrapper distribution for the first time.
- Eclipse JDT 3.46 runs on a separate Temurin 21 JRE by default, not in place of the project JDK. Use `java_project_config` to set `build_jdk_home`, `app_jdk_home`, or `test_jdk_home` separately. Arbitrary combinations of these three settings were not tested.
- [Compile and reuse](../tests/e2e/test_java_compile.py) · [Runtime isolation](../tests/e2e/test_main_outputs.py) · [JDK selection](../tests/e2e/test_fast_test_jdk_selection.py). Maven 4, unlisted versions, and the equivalent Windows and Linux matrices were not verified in this run.

</details>

## Project layouts and build features

These are additional observations from focused tests and earlier project regressions. **They do not contribute to the 133-project counts or establish coverage for every version above.** Maven or Gradle may compile some or all modules when a build needs native tasks. A passing test does not necessarily mean JDT compiled it.

| Feature | What worked | Limits |
|---|---|---|
| [Maven reactors (Chinese)](jdt-modules.zh-CN.md) | Three dependency levels, downstream rebuilds after upstream edits, `test-jar` dependencies, isolation from a broken unrelated module. 156 selected tests passed in the Commons Numbers fraction module. | Check unusual classifiers and build plugins that need packaging first. |
| [Gradle multi-project builds (Chinese)](gradle-modules.zh-CN.md) | Groovy and Kotlin DSL, `api` vs. `implementation` visibility, `runtimeOnly`, upstream resources, paths with spaces or Chinese characters. | Kotlin DSL describes the build script, not direct Kotlin compilation by JDT. Mixed sources can require native tasks. |
| [Gradle source sets](../tests/e2e/test_gradle_source_sets.py) | Shared directories with source filters and `testFixtures` on 8.14, including upstream edits, test isolation, HTTP updates, and reuse after reopening. Separate [included build tests](../tests/e2e/test_gradle_composite.py) cover composite builds. | See the custom entry point exception below. No general claim for Android or arbitrary custom artifacts. |
| [Resources and generated sources (Chinese)](maven-source-preparation.zh-CN.md) | Maven resource filtering, ANTLR, template generation, [Gradle resource processing (Chinese)](fast-test-environment-resources.zh-CN.md), and selected generators. | Undeclared plugin inputs, remote inputs, and post-compile work may not be tracked. |
| [Annotation processing (Chinese)](maven-processor-path.zh-CN.md) | Explicit and implicit APT, processor paths, `-A` options, different production and test settings; [Lombok, MapStruct 1.6.3, and QueryDSL 5.0.0 examples (Chinese)](jdt-worker-jre-evaluation.zh-CN.md). | The QueryDSL example selected a Java 8-compatible Generated annotation. Processors invoking system javac may need a full worker JDK. See [Lombok and Jackson](benchmarks/java-133/README.md#lombok-and-jackson). |
| [JPMS](../tests/e2e/test_jpms_test_modules.py) | Test modules with matching and distinct module names on JDK 17, including selected Jackson Core and Jackson XML tests. | Not every automatic module, service loader, external patch, or processor module path is covered. |

## Tests, application updates, and debugging

| Scenario | Verified behavior |
|---|---|
| Test frameworks | [JUnit 3.8.1](../tests/e2e/test_junit3_runner.py) TestCase, suite(), single methods, and failure counts; [JUnit 4 and Jupiter](../tests/e2e/test_fast_test_spring.py) class and method selection, including parameterized, nested, and inherited Jupiter tests; [TestNG 7.5](../tests/e2e/test_listener_lifecycle.py) groups, listeners, and reopening Maven and Gradle projects. |
| Spring | Spring Boot 2.5.2 random-port HTTP tests on JDK 8 and 17. [PetClinic (Chinese)](jdt-worker-jre-evaluation.zh-CN.md) demonstrated that tests see edits while the running app keeps its old response until HotSwap. This does not validate every Spring version or external service. |
| Launch and update | [Main class, explicit classpath, and local attach](../tests/e2e/test_stdio_mcp_java.py); [IDEA run configuration import](../scripts/verify_distribution.py); [method-body HotSwap and restart after structural changes (Chinese)](project-restart.zh-CN.md). Restarting a direct JAR or classpath launch reuses existing artifacts. |
| Debugging | Breakpoints, event waits, stack frames, variables, resume, and cleanup. [Live expression evaluation](../tests/e2e/test_debugger_evaluate.py) passed for direct launches on JDK 8, 17, and 21, and for a custom class loader and local attach on JDK 17. Complex generics and some lambdas have limitations. |

### Two focused checks that did not pass

Separate from the supplementary matrix, 25 of 27 focused tests passed. Both exceptions reproduced on individual reruns. See [U32 (Chinese)](java-compatibility-followup-2026-12.md#u32) and [U33 (Chinese)](java-compatibility-followup-2026-12.md#u33) for reproduction steps and acceptance criteria:

- **Gradle 8.14 custom source set entry:** With `desktop` and `acceptance`, initial tests and launch worked. Editing an upstream file triggered the expected test failure, but five files recompiled instead of one. The later reopen check was not reached.
- **JDK 8 project launch and evaluation:** Evaluation, resume, and HTTP assertions passed, but two compiler processes were observed instead of one at the end of the check. This does not establish that either survived MCP shutdown.

## Check your own project

Run `java_run_tests` on a known test and verify `passed` and the executed test count. Repeat without edits and request `detail: true` to inspect `environment.backend` and `compiled` when available. After an application update, send a fresh request: a listening port alone does not verify business behavior.

The [133-project benchmark](benchmarks/java-133/README.md) covers compilation and selected tests, not full CI or application launch for every project. Verify build plugins, custom test engines, parallel execution, retries, and multiple forks with the project's native build. See the [compatibility backlog (Chinese)](java-compatibility-followup-2026-12.md) for specific exceptions.
