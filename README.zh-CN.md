# joLink Runtime

[English](README.md) | 简体中文

**joLink 是一个轻量级 MCP Server，让 AI 编程助手无需打开 IDE，就能在本机编译、测试、运行和调试 Java 项目。**

改完代码，Agent 可以先跑相关测试，再把改动应用到正在运行的服务。如果接口仍然返回错误结果，它还能打断点、看变量，找出请求实际走了哪个分支。

**改一个 Java 文件后重跑指定测试，joLink 相比直接运行 Maven 或 Gradle 的中位加速比为 2.84 倍。** 107 个可比的开源项目中，有 93 个用 joLink 更快。

**原生耗时超过 5 秒的 28 个项目，中位加速比达到 8.3 倍。** 其中 26 个用 joLink 更快。

[安装](#安装) · [性能实测](#性能实测) · [使用示例](#怎么用) · [使用指南](docs/usage.zh-CN.md)

## 性能实测

我们固定了 **133 个开源项目**的提交版本，比较通过 MCP 调用 joLink 和直接运行 Maven 或 Gradle 的耗时。每组对照修改相同的代码、运行相同的指定测试，计时到获得最终结果。

### 你平时跑一次测试要等多久？

修改一个生产文件后，我们按 Maven 或 Gradle 重跑指定测试的耗时分组。加速倍数先在每个项目内计算（原生耗时 ÷ joLink 耗时），再取中位数。

| 原生耗时分组 | 项目数 | 原生中位数 | joLink 中位数 | 加速倍数中位数 | joLink 更快 |
|---|---:|---:|---:|---:|---:|
| 不足 3 秒 | 47 | 1.82 秒 | 0.64 秒 | 2.31× | 41/47 |
| 3 秒到不足 5 秒 | 32 | 3.92 秒 | 0.98 秒 | 3.78× | 26/32 |
| 5 秒到不足 10 秒 | 23 | 6.77 秒 | 0.75 秒 | 8.16× | 22/23 |
| 10 秒及以上 | 5 | 17.87 秒 | 2.58 秒 | 23.14× | 4/5 |

超过 5 秒的 28 个项目全部使用 JDT 编译，其中 23 个是 Maven 项目。10 秒及以上这一组只有 5 个项目，不能据此推断所有大型工程的表现。

<details>
<summary>查看四个开源项目的单文件修改实测</summary>

这是同一组选测在修改一个生产文件后的耗时，不是整个项目的全量测试时间。

| 项目 | 原生 | joLink |
|---|---:|---:|
| Apache Commons Lang | 15.77 秒 | 0.49 秒 |
| Apache Commons IO | 11.01 秒 | 0.48 秒 |
| JFreeChart | 7.67 秒 | 0.57 秒 |
| Caffeine | 92.81 秒 | 2.58 秒 |

</details>

### 不同开发场景要等多久？

| 场景 | 可比项目 | Maven / Gradle | joLink |
|---|---:|---:|---:|
| 首次编译生产代码 | 120 | **3.70 秒** | 5.01 秒 |
| 首次运行指定测试 | 108 | **6.89 秒** | 7.37 秒 |
| 无修改，实际重跑测试 | 111 | 2.25 秒 | **0.69 秒** |
| 修改 1 个生产文件后测试 | 107 | 3.16 秒 | **0.79 秒** |
| 修改 3 个生产文件后测试 | 91 | 3.18 秒 | **0.75 秒** |
| 只改测试代码后重跑 | 100 | 2.98 秒 | **0.79 秒** |

**改几轮能抵消首次准备的时间？** 在有完整五轮数据的 104 个项目中，53 个在第一次修改后就已回本。算上首次测试和五轮修改，82 个项目累计用时更短，累计节省时间的中位数为 **7.09 秒**。

单文件修改后，66 个 Maven 项目中有 64 个用 joLink 更快，逐项目加速倍数中位数为 **5.57×**。原生 Gradle 对照组复用了热 Daemon，41 个项目中仍有 29 个用 joLink 更快，加速倍数中位数为 **1.88×**。

表中是各组耗时中位数。133 个项目中有 100 个通过了全部适用场景，33 个至少有一项未通过或缺少可比结果。只统计相应场景下能公平比较的项目。此次没有测应用启动或热更新速度。

[完整报告与复现方法](docs/benchmarks/java-133/README.zh-CN.md) · [逐项目数据](docs/benchmarks/java-133/results.csv)

## 轻量化设计与运行成本

joLink 在本机运行，直接接入你现有的 Agent，无需启动桌面 IDE。

多个项目共用一份编译环境。连接 MCP 时不启动 Java 编译进程，等到项目需要编译时再启动。

| 项目 | 实测或要求 |
|---|---|
| 安装 | `0.1.0a15` 的 wheel 约 1.1 MiB。首次启动默认另下载约 59–71 MiB 的编译环境，多个项目共享缓存，不含 Python 和项目依赖。 |
| 空闲内存 | macOS ARM64 上，打开项目前 MCP 进程约 61 MiB RSS。编译进程另计，例如早期 PetClinic 实测首次编译后约 276 MiB。 |
| 上下文 | 12 个 MCP 工具。用 DeepSeek V4 Flash 分词器计算，完整工具定义为 2,108 tokens，只加载选测工具为 169 tokens。实际开销取决于客户端。 |

[测量口径](docs/benchmarks/java-133/README.zh-CN.md#运行成本) · [编译进程内存实测](docs/jdt-worker-jre-evaluation.zh-CN.md)

## 安装

准备好项目所需的 JDK 和 [uv](https://docs.astral.sh/uv/)。通常不用单独安装 Python。

**在你使用的编程 Agent 中新开一个对话，复制下面整段提示词并发送：**

```text
按照这份文档为我安装 joLink MCP，如果客户端支持，启用本地 Java 项目发现 Hook。
https://github.com/L1ch404/jolink-runtime/blob/main/INSTALL.zh-CN.md
```

> [!NOTE]
> 发现 Hook 会检查本地项目目录，在第 1、6、11… 轮或会话启动时提醒 Agent 可以使用 joLink。
> 它不保存或上传对话，也不自动执行测试。不支持 Hook 的客户端仍可使用 MCP。

如有提示，先审核 Hook，再重连 MCP 或重启客户端。**在 Java 项目中新开对话验证：**

```text
只调用一次 joLink MCP 的 java_status({}) 验证连接，如已安装 Hook，也检查客户端的触发记录。
不要重新安装或另写脚本。无法确认时请说明并停止。
```

[中文安装指南](https://github.com/L1ch404/jolink-runtime/blob/main/INSTALL.zh-CN.md)覆盖 Codex、Claude Code、Cursor、VS Code/Copilot、CodeBuddy、Gemini CLI 等客户端。MCP 由 `uvx jolink-runtime@latest` 启动。

中文指南默认使用[国内下载镜像](docs/runtime-download-mirror.zh-CN.md)。joLink 自建镜像会记录下载请求和来源 IP；如需只用官方源，请指定 `JOLINK_DOWNLOAD_MIRROR=official`。

## 怎么用

在项目里，直接把开发任务交给 Agent。例如：

> 风险评分 80 分应该是高风险，接口却返回了中风险。帮我找出原因，修复后补上边界测试，再用同一请求验证。

### 工作原理

joLink 从 Maven 或 Gradle 读取项目配置，让 Eclipse JDT 复用本地编译状态，只重编受影响的代码。编译、测试和启动可以共享兼容的编译结果。测试在独立 JVM 里运行，**跑测试不会悄悄替换正在运行的应用代码**。

当 Agent 调用 `java_apply_changes` 时，joLink 优先通过 JVM HotSwap 更新已加载的类，必要时重启。需要定位运行时问题时，Agent 可以通过 JDWP 查看断点、异常、调用栈和变量。

从旧版升级后，请重新连接 MCP 刷新工具列表。V2 已替换原来的四工具接口。详见[工具与调用示例](docs/usage.zh-CN.md)和[技术文档](docs/README.md)。

## 适用范围与限制

[查看 133 个开源项目的实测兼容范围](docs/verified-compatibility.zh-CN.md)。首次选测通过的 117 个项目覆盖 13 个 Maven 版本和 29 个 Gradle 版本。可按 JDK、模块和测试类查阅[逐项目清单](docs/benchmarks/java-133/compatibility.csv)。

- **反复验证更合适。** 如果只跑一次很快的测试，直接用项目命令可能更省时。自定义编译步骤、混合语言或注解处理器可能需要原生构建；本次走 Gradle 原生编译的 6 个可比项目都比直接运行 Gradle 慢。
- **项目仍使用自己的 JDK。** 已实测 JDK 8、11、17、21、25 的特定组合。JDT 编译进程默认使用独立的 Temurin 21 JRE。
- **Lombok 与 Jackson。** 如果项目使用 Lombok 1.18.16～1.18.38，并依赖它把字段上的 `@JsonProperty` 等注解自动复制到生成的 getter 或 setter，joLink 的 JDT 编译结果可能不同。涉及 JSON 接口时，请用项目原生构建和实际的 `ObjectMapper` 复核。[查看示例](docs/benchmarks/java-133/README.zh-CN.md#lombok-与-jackson)
- **热替换不会重跑初始化。** 方法体修改通常可以直接生效；类结构变化可能需要重启。涉及 Spring Bean、路由或配置初始化时，使用 `java_restart_app`，再验证实际响应。
- **只用于本机可信开发环境。** 不要将 JDWP 暴露到公网或用于生产调试。选测只验证实际运行的用例；完整 CI、打包和发布仍使用项目的 Maven 或 Gradle 流程。

[下载源与缓存](docs/runtime-download-mirror.zh-CN.md) · [兼容性跟进](docs/java-compatibility-followup-2026-12.md) · [开发与验证](docs/usage.zh-CN.md#开发与验证)

## 许可证

joLink 自有代码采用 [MIT](LICENSE)。下载的 Eclipse/Temurin 运行时和独立安装的
Python 依赖保留各自许可证，详见[第三方声明与对应源码](THIRD_PARTY_NOTICES.md)。
对外提供离线运行时资源包时，应同时提供匹配的源码包与许可材料。
