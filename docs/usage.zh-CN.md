# joLink 使用指南

[项目首页](../README.zh-CN.md) · [English](usage.md)

## MCP 工具

V2 直接按意图选择工具。升级后请重新连接 MCP，刷新客户端缓存的工具列表。旧的四工具调用方式不再提供。

| 目的 | 工具 |
|---|---|
| 只检查编译，不跑测试、不更新应用 | `java_compile`（默认 main，`scope: "test"` 同时编译测试） |
| 跑选测、取消指定测试 | `java_run_tests`、`java_cancel_tests` |
| 启动、应用改动、强制换 JVM、停止 | `java_start_app`、`java_apply_changes`、`java_restart_app`、`java_stop_app` |
| 查状态和结果、看日志、查本机进程 | `java_status`、`java_logs`、`java_list_processes` |
| 查看、修改或清除项目默认值 | `java_project_config` |
| 连接本机 JVM、断点、异常监听、变量与表达式求值 | `java_debugger` |

### Fast Test

只需检查编译时，调用 `java_compile({"project_path":"/project"})`。选测和应用启动、更新都会自动编译，不用先调编译工具。

调用 `java_run_tests`，不需要先启动应用，也不需要列出改过的文件：

```json
{"project_path":"/path/to/project","tests":["example.ServiceTest#works"]}
```

检查 `passed`。测试已执行但断言失败时，`ok` 可以为 true，失败用例和关键信息随结果返回。
用 `java_logs({"source":"test"})` 读本会话当前或最近一次输出。取消必须给 `java_cancel_tests` 指定 `test_run_id`。

### 启动与更新应用

调用 `java_start_app`。入口明确时可以只给项目路径；没有 IDEA 配置也可以指定主类：

```json
{"project_path":"/path/to/project","main_class":"example.App","ready_port":8080}
```

改完调用 `java_apply_changes({})`，无改动不重启，优先 HotSwap，必要时重启。
必须重新初始化框架时用 `java_restart_app({})`。直接运行的 JAR 或 classpath 重启时复用原产物。

按 `issues` 补齐缺少的信息；不必先调配置工具。需要固定选项时用 `java_project_config`，
例如保存 `build_jdk_home`，或单独设置 `app_jdk_home`、`test_jdk_home`。
`scope:"session"` 仅覆盖当前会话；`reset:["test_jdk_home"]` 清除单项。
共享缓存不保存临时 JVM 和应用参数。

### 等待与 readiness

编译、选测、启动、更新和重启的 `wait_seconds` 默认和上限都是 45 秒，0 表示提交后立即返回。
任务未结束时按 `next_action` 调用 `java_status`：带一个操作 ID 默认继续等最多 45 秒，
传 `wait_seconds: 0` 立即查看。无 ID 时始终立即返回概览。不要重复提交任务。

启动、更新或重启若持续等待另一次编译或测试约 2 秒，会提前返回 `waiting_for`，
按原应用操作 ID 查询即可继续等待。支持 MCP 进度通知的客户端可以在等待时显示进展；
通知不会延长 joLink 的等待上限，也不能保证客户端自动续期。

Fast Test 的 Runner 另有内部 300 秒执行上限，不包含前面的完整编译准备时间。

HTTP 应用启动时提供真实业务 `ready_port`。`starting` 表示仍在启动，`unverified`
表示未配置就绪验证；`ready` 只证明本机 TCP 端口接受连接，不等于所有业务依赖健康。
直接 JAR/classpath 的初始进程创建/JDWP 握手仍有同步部分，`wait_seconds=0` 不是取消它。
若未返回操作 ID，请在查询之间适当等待（例如用 sleep 或 PowerShell Start-Sleep）。

### 深入调试

典型流程：

```text
启动或 attach → 设置断点/异常监听 → 等待并触发 → 命中 → 检查变量 → resume
```

`wait_event(wait_mode="blocking", http_trigger=...)` 内部先 armed，再发起受管 HTTP
请求，随后等待事件。需要用户点击页面等外部动作时，使用 `arm → 外部操作 → await`。

使用返回的 `suspension_id` 检查调用栈或变量。完成观察后始终 `resume` 或
`cleanup`。HotSwap 后相关旧断点会标记 stale，应按当前源码重新设置。
终态会消费 wait handle，它不是查询 HTTP 响应完成状态的接口。

## 环境与缓存

- 目标应用、Maven/Gradle、测试 JVM 继续使用项目的 JDK。
- 编译 Worker 使用单独的运行环境，当前为 Eclipse 4.40 / JDT 3.46，默认私有
  Temurin 21 JRE；可用 `JOLINK_WORKER_JAVA_HOME` 指向兼容的 64 位运行环境。
  处理器需要 JDK 专属能力时，可通过同一设置使用完整 JDK；项目构建仍需要项目 JDK。
- MCP 启动后后台预下载 Lombok 1.18.48 Agent，只有需要 Lombok 的 JDT 编译才加载它。
  项目依赖、处理器路径和原生构建不变。
  生成的注解和 Jackson 属性可能与项目版本不同，涉及接口契约时请用原生构建复核。
- 当前编译引擎覆盖 Java 8 至 26 的 source/target 级别，产品回归已实测
  Java 8、11、17、21，不将其他组合一概算作已验证。
- 已有 Probe 模型、JDT workspace 和构建状态可持久复用。被跟踪的 POM、父 POM、
  多模块配置或 Gradle 配置变化会刷新模型；外部脚本/隐藏输入等已知缺口仍见跟进文档。
- 完整打包、发布及正式 CI 验证继续使用项目原生 Maven/Gradle 工作流。

Worker JRE、Eclipse 和 Lombok Agent 下载后缓存复用。默认使用官方源。
设置 `JOLINK_DOWNLOAD_MIRROR=cn` 后，JRE 优先走 joLink 自建镜像，Eclipse 优先走清华；
失败后尝试另一镜像，最后回到官方源。Lombok 依次尝试阿里云、华为云和 Maven Central。
自建镜像记录下载请求和来源 IP，用于排障和统计。
也可指定自定义镜像。校验机制不变，不影响 uv/Python/PyPI 或安装文档的下载。

详见 [Worker/JDK 说明](jdt-346-upgrade.zh-CN.md)、[下载镜像](runtime-download-mirror.zh-CN.md)、
[多模块编译](gradle-modules.zh-CN.md)、[兼容性跟进](java-compatibility-followup-2026-12.md)。

## 日志与使用范围

stdout 只用于 MCP 协议。私有诊断日志通常位于：

```text
Windows: %LOCALAPPDATA%\jolink-runtime\logs\mcp.log
macOS/Linux: $XDG_CACHE_HOME/jolink-runtime/logs/mcp.log
             或 ~/.cache/jolink-runtime/logs/mcp.log
```

`status`（包括 `detail=true`）不再返回 `mcp.log` 路径或日志配置；排查 joLink 自身问题时按上面的
本地路径读取，文件仍照常写入。`JOLINK_LOG_LEVEL`
默认 `WARNING`；`INFO` 增加编译/缓存/生命周期摘要，`DEBUG` 更详细，`OFF` 关闭。
日志分享前检查并脱敏，尤其是公司项目路径、配置和应用输出。

失败时先看返回的 `diagnostic`。后台任务可在 `java_status({})` 查看对应操作的摘要；
如果 `outcome=unknown`，操作可能已经执行，先核对实际行为，不要自动重复求值或热替换。
出现 `diagnostic_file` 时，它指向独立保存的本地 `summary.json`。不要直接公开原始归档。

可用随包提供的 `jolink-diagnostics` 生成 GitHub Issue 草稿。已安装 uv 的用户可以运行：

```sh
uvx --from jolink-runtime@latest jolink-diagnostics "/path/to/summary.json" --output issue.md
```

命令只读取指定的摘要，按选定字段生成 Markdown，不附带原始日志、源码、求值表达式或本机路径，
也不会上传。省略 `--output` 可直接预览。分享前请检查内容，补充复现步骤和预期结果。

`java_status({})` 返回会话概览。后台操作按 `next_action` 里的 ID 查询；`detail:true` 展开配置、环境和计时，不重新执行。用 `java_logs({"source":"build"})` 看构建日志；省略 `source` 看应用输出。

等待中或详情里的 `previous_startup_ms` 表示本次操作开始前，同一启动配置上一次成功的
JVM 启动耗时（毫秒），不包含 Probe/JDT 编译。有 `ready_port` 时计到 TCP 就绪；
未配置时仅表示 JVM/JDWP 启动，不代表业务就绪。HotSwap 或启动失败不覆盖此记录。
启动成功时立即写入 joLink 本地缓存下的 `startup-timings/` 小型 JSON 文件，
stop、换对话或重启 MCP 后都可复用。下一次 launch 直接读取，不设过期时间，
不检查构建输入，也不在每次 status 时重复写入。没有历史记录时才返回 `null`。
它只供等待时间参考，不是本次启动预测，也不是 readiness 判定。

joLink 面向本机可信开发环境，不用于生产或远程 JDWP 暴露。一个 MCP 实例管理一个
Java 目标；自己启动的进程可以停止，外部 attach 的进程不主动终止。
取消 HTTP 客户端等待不代表服务端业务已回滚。

## 开发与验证

开发者在源码仓库中：

```sh
uv sync --extra dev --locked
uv run pytest -m "not mcp_java_e2e and not fast_test_e2e and not gradle_runtime_e2e"
```

改动代码后使用当前工作区的新 MCP 进程验证，不假设客户端里的旧连接自动加载新代码：

```sh
uv run python scripts/jolink_mcp_dev_client.py
```

真实 MCP/JVM 回归需要按具体测试设置 JDK 等环境变量，例如：

```sh
JOLINK_RUN_MCP_JAVA_E2E=1 uv run pytest -q -m mcp_java_e2e tests/e2e/test_stdio_mcp_java.py
```

安装模板与示例参数检查不等于真实 Agent 的发现率验证；后者需要在
各客户端的新会话中实际使用。当前分支包含的历史实验/验证记录，也不代表所有组合均
可用于正式构建。
