# joLink 实测兼容范围

[English](verified-compatibility.md) · [返回首页](../README.zh-CN.md) · [使用指南](usage.zh-CN.md)

**这份兼容表来自 133 个固定提交的开源 Java 项目。** 用 joLink 实际运行指定测试，117 个项目首次选测通过，100 个项目通过全部适用的基准检查。这里的“通过”只针对选定模块、测试类和操作，不是整仓 CI、应用启动或生产环境认证。

[逐项目兼容清单（CSV）](benchmarks/java-133/compatibility.csv) · [性能和复现说明](benchmarks/java-133/README.zh-CN.md) · [已知问题](java-compatibility-followup-2026-12.md)

## 在真实项目上跑通了什么？

| 验证项（项目数） | Maven | Gradle | 合计 |
|---|---:|---:|---:|
| 实际尝试 | 82 | 51 | 133 |
| 独立编译生产代码，确认新字节码 | 77/81 | 44/48 | 121/129 |
| 首次选测通过 | 72 | 45 | 117 |
| 其中：使用 JDT / 原生编译后端 | 67 / 5 | 37 / 8 | 104 / 13 |
| 首次通过后，无改动复跑通过且编译数为 0 | 72 | 45 | 117 |
| 修改一个生产文件，连续五轮选测通过且字节码更新 | 71 | 42 | 113 |
| 重开 MCP 后选测通过且编译数为 0 | 68 | 41 | 109 |
| 全部适用的基准检查通过（含原生对照） | 64 | 36 | 100 |

每行单独统计，不能相加。4 项没有合适的生产源码编辑点，未做独立编译。没有完成后续场景不等于该功能失败，例如前序用例已中断。原生对照额外执行打包或上游测试的项目能验证行为，但不拿来比较选测速度。

## 构建工具与 JDK

下表只取 **117 个首次选测通过的项目**，按实际构建 JVM 去重列出对应的工具版本：Maven 13 个、Gradle 29 个。同一格中的每个版本至少有一个通过样本。— 表示没有通过样本，不表示不支持。不要将版本号补成连续区间。

| 实际构建 JVM | Maven 版本 | Gradle 版本 | 通过首次选测的项目数 |
|---:|---|---|---:|
| 8 | 3.6.1、3.9.11 | 4.10.2 | 11 |
| 11 | — | 6.0.1 | 1 |
| 15 | — | 6.7.1 | 1 |
| 17 | 3.8.5、3.8.7、3.9.6、3.9.9、3.9.10、3.9.11、3.9.12、3.9.16、3.10.0、3.10.2 | 7.6、8.1.1、8.4、8.5、8.8、8.10.2、8.13、8.14.3、9.2.1、9.8.0、9.9.3、9.9.4 | 65 |
| 21 | 3.9.6、3.9.9、3.9.11、3.9.16、3.10.2 | 8.4、8.5、8.7、8.14、8.14.1、9.3.1、9.4.0、9.4.1、9.5.0、9.6.1、9.7.1、9.8.0、9.8.2、9.9.1、9.9.2 | 25 |
| 23 | — | 8.11.1 | 1 |
| 24 | — | 8.14.3 | 1 |
| 25 | 3.9.3、3.9.11、3.10.1 | 9.2.1、9.3.1、9.5.1、9.8.2、9.9.1、9.9.2、9.9.3 | 11 |
| 27 | — | 9.9.4 | 1 |

**怎样看版本**：79 个项目按固定提交中实际调用的 Wrapper 配置取版本（Maven 28、Gradle 51），其余 54 个按当次环境选用的本地 Maven 发行版取值。这是项目与基准的版本依据，不是每个 MCP 进程都独立输出了工具版本。构建 JVM、编译目标和测试 JVM 取自 joLink 首次选测实际返回的 `environment`，不是从 POM 或 JDK 安装列表猜测。

- 通过样本中，主代码的 `target` 包含 7、8、11、15、17、21、23、24、25，实际测试 JVM 包含 8、11、15、17、21、23、24、25。Java 7 目标的三个样本均使用 Maven 原生编译，不代表 JDT 支持该目标。
- 例如 Caffeine 的请求指定 JDK 21，Gradle 实际运行在 27，编译目标和测试 JVM 都是 11。**这不是 Java 27 源码或应用启动通过的证据。** 构建、应用、测试 JDK 可分别配置，见[使用指南](usage.zh-CN.md)。

## 单模块、多模块与实际用例

下面从通过全部适用检查的项目中选例。数字是该项目**选定测试类**的通过数 / 测试总数；链接指向实测提交。

| 项目 | 构建工具 | 模块或任务 | 构建 JVM | main / test 目标 | 测试 JVM | 首次选测 |
|---|---|---|---:|---:|---:|---:|
| [Commons Lang](https://github.com/apache/commons-lang/tree/30975d5750c33b38b6bf19d7c2d129360416fff5) | Maven 3.9.11 | 根项目 | 17 | 8 / 8 | 17 | 6/6 |
| [PetClinic](https://github.com/spring-projects/spring-petclinic/tree/1a87d2987d2cb7bd4247859db286b068cad1c40c) | Maven 3.10.2 | 根项目 | 17 | 17 / 17 | 17 | 2/2 |
| [Brigadier](https://github.com/Mojang/brigadier/tree/9ba4f13c0fe82b07c08c2dc2d8043f075ffd0d98) | Gradle 4.10.2 | `:test` | 8 | 8 / 8 | 8 | 65/65 |
| [Gson](https://github.com/google/gson/tree/b222bd63834fe33649c621ecf25b8b1d1f9b0640) | Maven 3.9.11 | `gson` | 17 | 8 / 17 | 17 | 35/35 |
| [light-4j](https://github.com/networknt/light-4j/tree/1f9a11cab6982b6224b0d16fbacedb3d13c923a8) | Maven 3.9.3 | `mask` | 25 | 25 / 25 | 25 | 8/8 |
| [RealWorld](https://github.com/1chz/realworld-java21-springboot3/tree/93e018e9a769dadae5a80b922d649bd7c79545cd) | Gradle 8.5 | `:module:core:test` | 21 | 21 / 21 | 21 | 4/4 |
| [Caffeine](https://github.com/ben-manes/caffeine/tree/9b5cd24e755280672fc78c110a021f2f3e7db54f) | Gradle 9.9.4 | `:caffeine:test` | 27 | 11 / 11 | 11 | 3092/3092 |
| [JUnit Framework](https://github.com/junit-team/junit-framework/tree/b6e22608df0857a96e0aa0ec4adce42f3a7badb9) | Gradle 9.9.3 | `:jupiter-tests:test` | 25 | 17 / 25 | 25 | 7/7 |
| [WireMock](https://github.com/wiremock/wiremock/tree/b229b8ba41e94016ce6b8b267003f3e057f3b583) | Gradle 9.9.3 | `:test` | 17 | 17 / 17 | 17 | 9/9 |
| [CycloneDX](https://github.com/CycloneDX/cyclonedx-gradle-plugin/tree/83c4d1db7727e5dd0867b1571a4f92b510ce8e03) | Gradle 9.9.1 | `:testJava25` | 25 | 8 / 8 | 25 | 10/10 |

- **单模块与子模块**：Commons Lang、PetClinic 从单模块 Maven 工程运行。首次选测通过的 117 项中，50 项选的是子模块（Maven 27、Gradle 23），例如 Gson 的 `gson` 和 RealWorld 的 `:module:core`。
- **编译依赖图**：30 项明确报告至少两个模块（Maven 12、Gradle 18），其中 28 项也在上述 50 项内。WireMock 选择根任务却涉及 10 个模块，JUnit Framework 选测涉及 15 个。模块数是本次编译涉及的范围，不是仓库模块总数；缺失不按单模块算。
- **不同编译级别和自定义任务**：Gson 的生产代码目标是 8，测试目标是 17；JUnit Framework 则是 17 和 25。CycloneDX 实际使用 `:testJava25`。JUnit Framework、WireMock 和 CycloneDX 由 Gradle 编译，joLink 再运行测试。

### 哪些结果不能算完整通过？

- 16 个项目首次选测未通过。其中 jgitver、Javalin、Checkstyle 的原生选测通过，joLink 分别遇到测试 JVM 参数、模块选择、Maven 编译执行项歧义。其余 13 项原生也没有通过记录，未据此判断责任归属。
- 另有 17 项首次选测通过，但未通过全部适用检查。例如 Jackson XML 的首次选测 9/9，随后只改测试源码时编译失败。另有 3 项是原生首次测试命中构建缓存，不算实际执行。
- 133 项均在 macOS ARM64 上用真实 stdio MCP 跑过，基线 [eeead06](https://github.com/L1ch404/jolink-runtime/commit/eeead06a047fef3be9e260bc4743677d5498795b)。未用这些数据推算 Windows、Linux 或应用启动的覆盖率。

<details>
<summary>怎样按项目查 CSV？</summary>

用 `repo` 和 `commit` 对照[原始计时表](benchmarks/java-133/results.csv)。`tool_version` 与 `version_source` 给出构建工具版本及依据，`requested_jdk` 是请求值，`build_jvm` 和 `test_jvm` 是实际 JVM。`root` 是构建根目录，`module` 是相对该根的选测目录，`.` 表示根。`module_count` 仅在返回时填写。

`first_test` 是 joLink 首次选测结果；`backend` 是当次编译后端；`main_compile` 是另一份干净检出的独立生产编译结果。`*_edits_passed` 是对应场景通过且验证字节码更新的轮数（最多 5）。`benchmark` 为整项状态，`issue` 仅列一个代表性问题。空白表示缺少证据或不适用，不等于零。

</details>

## 补充验证：发行包示例工程（不计入 133 项）

2026-12-28，macOS 15.7.7 ARM64，joLink 0.1.0a15。下面单独检查了应用启动、HotSwap、重启等真实项目基准没有覆盖的操作。这不是从 133 项中筛选出的 50 个仓库。

本次用独立安装的 wheel，通过真实 stdio MCP 验证了 **50 个组合：18 个单模块、32 个双模块**。例如，用 JDK 17 构建、目标为 Java 8 的 Maven 多模块项目，应查「JDK 17 / Java 目标 8」这一行的「Maven 双模块」列。

- **JDK**：本轮构建工具、测试 JVM、应用 JVM 使用相同的大版本。Java 8 也叫 1.8。
- **Java 目标**：本轮 main 和 test 的 `source`、`target` 均设为该值。用 JDK 17 生成 Java 8 字节码，不证明它只调用了 Java 8 API，也不等于已在 JDK 8 上运行。
- 单元格是**通过的具体版本**，不是连续版本范围。多模块样例为 `app` 依赖 `lib`，从 `app` 目录发起请求。— 表示本轮未测。

| JDK | Java 目标 | Maven 单模块 | Maven 双模块 | Gradle 单项目 | Gradle 多项目 |
|---:|---:|---|---|---|---|
| 8 | 8 | 3.9.11 | 3.3.3, 3.3.9, 3.5.4, 3.6.1, 3.9.11 | 4.10.2, 5.2.1 | 4.10.2, 5.2.1 |
| 11 | 8 | 3.9.11 | 3.6.3, 3.8.4 | 7.6 | 6.9.4 |
| 11 | 11 | 3.9.11 | 3.9.11 | 6.9.4 | 6.9.4 |
| 17 | 8 | 3.9.11 | 3.8.7, 3.9.6, 3.9.9, 3.9.11 | 8.14 | 7.6, 8.14, 9.9.3 |
| 17 | 17 | 3.9.11 | 3.9.11 | 7.6, 8.14 | 7.6, 8.14 |
| 21 | 8 | 3.9.11 | 3.9.16, 3.10.2, 3.10.3 | — | 9.9.2 |
| 21 | 21 | 3.9.11 | 3.9.11, 3.10.3 | 8.14, 9.9.2 | 8.14, 9.9.2 |
| 25 | 25 | 3.9.11 | 3.9.11 | 9.9.4 | 9.9.4 |

**通过的标准**：`java_compile(scope="test")` 编译生产和测试代码 → `java_run_tests` 通过且没有重复编译 → `java_start_app` 启动后 HTTP 返回旧值 → 修改方法体并调用 `java_apply_changes`，同一 PID 返回新值 → `java_restart_app` 更换 PID，新值仍在 → 更新断言后复测通过。双模块样例的 HTTP 响应同时包含上游库的返回值。

<details>
<summary>版本表的测试条件和复查入口</summary>

- 基于[发行包验收工程](../scripts/verify_distribution.py)构造临时单模块和双模块工程，每组用新工作区、JUnit 4.13.2、离线依赖、普通 Java 语法和本机 HTTP 服务。所有表内组合都走 JDT；没有测试每个 Java 版本的全部语法或预览特性。
- Maven 明确指定本机发行版，应用模块使用 Maven Compiler Plugin 3.13.0。**Maven 3.9.6** 默认的 Surefire 3.2.2 不在本机离线缓存，原生测试也无法解析；表中通过的是显式指定 Surefire 3.2.5 的组合。
- Gradle 用 Groovy DSL 和本地启动脚本调用对应发行版。旧版和新版使用各自能解析的 Java 版本配置；例如 9.9.2 使用 `java { … }`。不验证 Wrapper 的首次联网下载。
- 编译进程默认使用独立的 Temurin 21 JRE 和 Eclipse JDT 3.46，不替代项目 JDK。构建、应用、测试分别用不同 JDK 时，可用 `java_project_config` 设置 `build_jdk_home`、`app_jdk_home`、`test_jdk_home`。本表没有验证这三个参数的任意组合。
- [单独编译和复用](../tests/e2e/test_java_compile.py) · [共享产物及运行隔离](../tests/e2e/test_main_outputs.py) · [JDK 选择](../tests/e2e/test_fast_test_jdk_selection.py)。Maven 4、未列出的版本及 Windows/Linux 上的同等矩阵尚未在此轮验证。

</details>

## 项目结构与构建行为

以下为专项测试和既有项目回归的补充证据，**不计入上面的 133 个项目，也不表示每个版本都跑过每项功能**。复杂项目可能由 Maven 或 Gradle 编译部分或全部模块；选测通过并不等于一定使用 JDT。

| 项目特征 | 已跑通的场景 | 仍需注意 |
|---|---|---|
| [Maven Reactor](jdt-modules.zh-CN.md) | 三层模块依赖、上游源码变化触发下游重编、测试依赖 `test-jar`、无关坏模块隔离。Commons Numbers 的 fraction 模块选测 156 项通过。 | 特殊 classifier、构建插件自身需要先打包的项目需单独核对。 |
| [Gradle 多项目](gradle-modules.zh-CN.md) | Groovy / Kotlin DSL、`api` 与 `implementation` 可见性、`runtimeOnly`、上游资源、中文及空格路径。 | Kotlin DSL 是构建脚本语言，不代表 JDT 直接编译 Kotlin。混合源码可能走原生任务。 |
| [Gradle 扩展结构](../tests/e2e/test_gradle_source_sets.py) | 8.14 上的共享源码目录与过滤规则、`testFixtures`，包括上游改动、测试隔离、HTTP 更新和重开复用。另有 [included build 回归](../tests/e2e/test_gradle_composite.py)。 | 自定义入口和测试任务的组合有增量复用例外，见下文。不能外推到 Android 或任意自定义产物。 |
| [资源和生成代码](maven-source-preparation.zh-CN.md) | Maven 资源过滤、ANTLR 和模板生成；[Gradle](fast-test-environment-resources.zh-CN.md) 资源处理和部分生成任务。 | 插件未声明的文件、远端输入、编译后加工可能无法被跟踪。 |
| [注解处理](maven-processor-path.zh-CN.md) | 显式和隐式 APT、处理器路径与 `-A` 参数、main/test 独立配置；[Lombok、MapStruct 1.6.3、QueryDSL 5.0.0 样例](jdt-worker-jre-evaluation.zh-CN.md)。 | QueryDSL 样例显式选择了 Java 8 可用的 Generated 注解。依赖系统 javac 的处理器可能需要完整 Worker JDK。另见 [Lombok/Jackson 差异](benchmarks/java-133/README.zh-CN.md#lombok-与-jackson)。 |
| [JPMS](../tests/e2e/test_jpms_test_modules.py) | JDK 17 下测试模块与主模块同名、异名的布局，包含 Jackson Core 和 Jackson XML 的指定用例。 | 不覆盖所有自动模块、服务加载、外部补丁或模块化处理器路径。 |

## 测试、运行和调试

| 场景 | 实测结果 |
|---|---|
| 测试框架 | [JUnit 3.8.1](../tests/e2e/test_junit3_runner.py) 的 TestCase、suite()、单方法和失败计数；[JUnit 4 / Jupiter](../tests/e2e/test_fast_test_spring.py) 的按类、按方法选测及 Jupiter 参数化、嵌套、继承用例；[TestNG 7.5](../tests/e2e/test_listener_lifecycle.py) 的分组、监听器与 Maven / Gradle 重开复用。 |
| Spring | Spring Boot 2.5.2 + JDK 8 / 17 的随机端口 HTTP 测试通过；[PetClinic](jdt-worker-jre-evaluation.zh-CN.md) 验证了测试发现改动、运行中应用仍返回旧值、HotSwap 后才生效。不是所有 Spring 版本和外部服务的验证。 |
| 启动与更新 | [项目主类、直接 classpath 和本机 attach](../tests/e2e/test_stdio_mcp_java.py)；[IDEA 启动配置导入](../scripts/verify_distribution.py)；[方法体热替换和结构变化重启](project-restart.zh-CN.md)。直接启动现有 JAR 或 classpath 时，重启不会重新构建源码。 |
| 调试 | 断点、等待事件、变量与调用栈、恢复和清理；[暂停帧表达式求值](../tests/e2e/test_debugger_evaluate.py)覆盖 JDK 8 / 17 / 21 直接启动，以及 JDK 17 自定义类加载器和 attach。复杂泛型与部分 lambda 仍有限制。 |

### 本次未通过的两项专项检查

除补充矩阵外，另跑了 27 个专项用例，25 个通过。以下两项独立重跑仍未通过，复现与验收条件见 [U32](java-compatibility-followup-2026-12.md#u32) 和 [U33](java-compatibility-followup-2026-12.md#u33)：

- **Gradle 8.14 自定义 SourceSet 入口**：`desktop` + `acceptance` 的首次测试和启动均成功。修改一个上游文件后，测试按预期失败，但实际编译 5 个文件而非预期的 1 个。之后的重开复用没有验到。
- **JDK 8 项目启动后求值**：求值、恢复线程、HTTP 结果通过，但结束时观察到两个编译进程，未满足复用同一个进程的断言。不能据此认定进程在 MCP 关闭后仍残留。

## 怎么判断自己的项目

先对一个已知结果的用例执行 `java_run_tests`，检查 `passed` 和实际测试数。无改动再跑一次，查看 `detail: true` 返回的 `environment.backend` 和 `compiled`（如有）。应用更新后再发一次真实请求，端口就绪不等于业务验证通过。

[133 项开源基准](benchmarks/java-133/README.zh-CN.md)记录的是编译和指定测试，不是整仓 CI 或全部应用启动。构建插件、自定义测试引擎、并行／重试／多 fork 等行为请用原生构建确认。更多反例见[兼容性跟进](java-compatibility-followup-2026-12.md)。
