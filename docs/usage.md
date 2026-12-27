# Using joLink

[Project overview](../README.md) · [简体中文](usage.zh-CN.md)

## What it can do

Reconnect your MCP client after upgrading: V2 replaces the old four-tool API.

- For a compile-only check, call `java_compile` with `project_path` (main sources) or add `scope: "test"` (main and test sources). Tests and application commands already compile changes; no separate compile is required.
- Run selected tests with `java_run_tests`; cancel a specific run with `java_cancel_tests`.
- Launch with `java_start_app`. Apply edits with `java_apply_changes`, force a fresh JVM with `java_restart_app`, or stop with `java_stop_app`.
- Use `java_status` for state or an operation result, `java_logs` for log tails and `java_list_processes` for local JVM discovery.
- Use `java_debugger` for local attach/detach, breakpoints, exception watches, stacks, variables, expression evaluation and resume.
- Use `java_project_config` to read, save or reset defaults. You don't need to configure every project first.

Example `java_run_tests` request (no app launch or changed-file list required):

```json
{"project_path":"/path/to/project","tests":["example.ServiceTest#works"]}
```

Check `passed`: an assertion failure can have `ok:true`. Failures come with evidence.
`java_logs({"source":"test"})` reads the current or latest test in this session.
Use the returned `test_run_id` to query a specific run or cancel it.

Example `java_start_app` request:

```json
{"project_path":"/path/to/project","main_class":"example.App","ready_port":8080}
```

An unambiguous project may need just its path. Use `issues` to fill missing inputs.
Save `build_jdk_home`, `app_jdk_home` and `test_jdk_home` separately as needed.
Use `scope:"session"` for temporary settings or `reset:["test_jdk_home"]` to remove a default.

## Typical workflow

A normal verification flow looks like this:

```text
read the code
-> change the code
-> java_start_app(project_path=..., ready_port=<application port>)
-> if still starting, follow next_action to wait for the same launch
-> if startup_state=failed, inspect java_logs({})
-> trigger a test or endpoint
-> inspect the actual result
-> update the diagnosis
```

A deeper debugging flow looks like this:

```text
run or attach
-> for an owned HTTP application, confirm startup_state=ready
-> configure a breakpoint or exception watch
-> for a managed local HTTP request:
   wait_event(wait_mode=blocking, http_trigger=...)
-> otherwise:
   wait_event(wait_mode=arm)
   -> trigger the scenario after status=armed
   -> wait_event(wait_mode=await, wait_handle=...)
-> inspect stack frames and variables
-> resume or cleanup
```

For a local HTTP endpoint, `blocking` composes the existing
`arm -> trigger -> await` lifecycle into one call:

```json
{
  "action": "wait_event",
  "wait_mode": "blocking",
  "timeout_seconds": 30,
  "http_trigger": {
    "method": "POST",
    "url": "http://127.0.0.1:8080/example",
    "json_body": {"id": 1},
    "timeout_seconds": 30
  }
}
```

Use explicit `arm` followed by `await` when an external action must occur
between arming and observation. A terminal result consumes its `wait_handle`;
the handle observes Runtime events and is not an HTTP-response handle.

For an HTTP application launched by joLink, distinguish process/debugger
startup from application TCP readiness. For example, call `java_start_app` with:

```json
{
  "jar_path": "/path/to/target/app.jar",
  "launch_options": {"jdwp_port": 5005},
  "ready_port": 8080,
  "wait_seconds": 30
}
```

Compilation, tests, launches, updates and restarts wait up to 45 seconds by default.
`wait_seconds` caps that wait at 45 seconds; zero returns after submission.
If work continues, follow `next_action`: `java_status` with one operation ID
waits for that same result for up to 45 seconds. Use `wait_seconds: 0` for an
immediate check. A status request without an ID always returns an overview immediately.
Do not resubmit the task. The test runner's separate 300-second execution limit is unchanged.

If another build or test holds the workspace for about two seconds, the initial
app request can return early with `waiting_for`. Follow the app's ID to keep waiting.
Clients requesting MCP progress can display updates during the call. These
notifications do not extend joLink's wait or guarantee a longer client timeout.

Direct JAR/classpath launches still perform their existing process creation
and JDWP handshake before returning a task observation. `wait_seconds=0` skips the
additional readiness wait; it does not make that initial handshake asynchronous.
If the process is alive but the application port is not accepting connections,
the result remains successful with `startup_state=starting`; the process is
kept alive and a `next_action` pointing to `java_status`. If no ID was returned,
pause between queries (for example, with sleep or PowerShell Start-Sleep). Each later query probes the stored
port again. `startup_state=ready` means only that the configured loopback TCP
port accepted a connection; it does not prove that every dependency, cache, or
business endpoint is healthy.

When `ready_port` is omitted, joLink reports `startup_state=unverified` rather
than claiming application readiness. An HTTP trigger remains allowed for
attached and otherwise unverified JVMs, but its result includes a warning.
When configured readiness is still `starting`, joLink rejects an HTTP trigger
without sending it.

## Compiler and cache

The MCP server prepares missing compiler components in the background at startup. Valid Eclipse bundles are reused from older joLink caches; missing
bundles are downloaded and verified, while the product Worker and Equinox
configuration ship inside the Python package. A changed build configuration or
unavailable session refreshes via the existing project launch path. Use
`java_restart_app` when startup/framework state must be recreated.

The product uses Eclipse 4.40 / JDT 3.46 with matching APT bundles. Its Worker
targets Java 17 bytecode and defaults to a private, pinned Temurin 21 JRE,
installed once in the user cache. Maven/Gradle and application/test JVMs keep
their project JDKs. `JOLINK_WORKER_JAVA_HOME` can select a corporate-provided
compatible 64-bit Java runtime instead, including a full JDK for processors that
need JDK-only APIs. MCP prefetches the pinned Lombok 1.18.48 agent in the
background at startup. Only JDT builds using Lombok load it. Project dependencies and native builds are
unchanged. Generated annotations and Jackson properties may differ; verify
contract-sensitive behavior with the native build. See
[JDT 3.46 and private Worker runtime (Chinese)](jdt-346-upgrade.zh-CN.md) for offline setup
and actual compatibility results.

First-time JRE, Eclipse and Lombok downloads use their pinned official URLs by default.
With `JOLINK_DOWNLOAD_MIRROR=cn`, the Worker JRE uses the joLink mirror at
`https://7355608.net/jolink/assets` first, while Eclipse JARs use TUNA first.
Both fall back to the other mirror and then to the official source. Lombok
tries Aliyun, Huawei Cloud and then Maven Central in this mode.
A custom mirror base URL uses that mirror followed by upstream; `official`
(or an empty value) uses upstream only. No IP/geolocation detection is performed.
Existing SHA256 checks and installed caches are unaffected. The joLink mirror
logs download requests, including source IPs, for troubleshooting and statistics.
See [runtime mirror setup (Chinese)](runtime-download-mirror.zh-CN.md).

Project launches can use a main class or import an IntelliJ IDEA run configuration.
A first JDT build compiles the project. Later launches can reuse the project
model and compiled state. Changes to tracked Maven and Gradle files refresh
the model. External scripts and hidden plugin inputs can still escape detection;
see the [compatibility follow-up (Chinese)](java-compatibility-followup-2026-12.md).
For a direct JAR or classpath launch, restart reuses the existing artifacts.

See [JDT-first startup (Chinese)](jdt-first-launch.zh-CN.md) for the current
single-module startup and cache behavior.

## Private diagnostics

joLink keeps stdout exclusively for MCP JSON-RPC. Python lifecycle logs and
tracebacks are also written to a bounded private rotating file:

```text
Windows: %LOCALAPPDATA%\jolink-runtime\logs\mcp.log
macOS/Linux: $XDG_CACHE_HOME/jolink-runtime/logs/mcp.log
               or ~/.cache/jolink-runtime/logs/mcp.log
```

`status` does not return `mcp.log` paths or logging configuration, even with `detail=true`.
Read the local file at the path above when diagnosing joLink itself. A diagnostic-file
failure never prevents the MCP server from starting. The file is limited to
4 MiB with three rotated backups; stdout remains untouched.

On failure, start with the returned `diagnostic` or the operation summary in
`java_status({})`. If `outcome=unknown`, the operation may already
have taken effect. Verify behavior before repeating an evaluation or HotSwap.
When present, `diagnostic_file` points to a local `summary.json`, not a public report.

Use the bundled `jolink-diagnostics` command to draft a GitHub issue. If you have uv installed, run:

```sh
uvx --from jolink-runtime@latest jolink-diagnostics "/path/to/summary.json" --output issue.md
```

The command reads selected fields from the index only. It does not include raw
logs, source, expressions or local paths, and never uploads anything. Omit
`--output` to preview. Review the draft and add reproduction steps and expected
behavior before sharing.

Use `java_status({})` for a session overview. Follow the returned `next_action` for
a pending operation. Add `detail:true` to the query for retained evidence without
repeating work. Use `java_logs({"source":"build"})` for build logs; omit `source` for application logs.

Pending replies and detailed results may include `previous_startup_ms`: the prior successful JVM
startup duration saved locally for the same launch, captured before
the new operation. It excludes Probe/JDT compilation. With `ready_port` it
measures startup through observed TCP readiness; otherwise it only measures JVM/
JDWP startup. HotSwap and failed startups do not replace this observation.
It is written once when startup succeeds to a small JSON file under the joLink
cache's `startup-timings/` directory. Stop, a new conversation or an MCP restart
does not discard it. The next launch reads that file; no expiry, build-input
validation or repeated status writes are involved. An unseen launch returns
`null`. Treat it as a waiting reference, not a prediction or a readiness check.

Set `JOLINK_LOG_LEVEL` in the MCP server's environment and restart it:
`WARNING` (default) keeps warnings/errors only; `INFO` records JDT
cache/source/build/save summaries and native FULL fallback reasons;
`DEBUG` also retains detailed Worker output; `ERROR` keeps errors only;
`OFF` disables joLink diagnostic logging. Application logs and tool results are
unaffected. The Worker uses a fixed incremental propagation limit of 10 rounds.
See [JDT build diagnostics (Chinese)](jdt-build-diagnostics.zh-CN.md).

## Runtime safety

joLink is designed for local, trusted development environments.

Current safety boundaries:

- MCP transport is stdio;
- JDWP access is limited to local JVMs;
- one joLink server controls one Java target at a time;
- a JVM launched by joLink is treated as an owned process;
- an owned JVM may be stopped by joLink;
- an externally started JVM is attached, resumed, and detached;
- an attached JVM is never intentionally terminated;
- raw JDWP requests are armed only while a waiter owns them; logical
  breakpoint and exception definitions persist until removed or cleaned up;
- built-in HTTP triggers accept only `http://127.0.0.1`, do not use environment
  proxies or redirects, and never return the request URL, headers, body, or
  their raw values in validation errors;
- a configured `ready_port` must be unused before launch and must differ from
  the JDWP port; the TCP probe is local and does not send an application
  request;
- `response_headers_received` reports only the HTTP status/response headers;
  joLink does not read or return the response body;
- cancelling an HTTP client wait closes joLink's side of the connection but
  cannot guarantee that server-side business work has been undone;
- successful `cleanup` includes its own debug-state verification;
  a separate HTTP cleanup state may remain `settling` without delaying JVM
  cleanup;
- after receiving a `suspension_id`, the agent must call `resume` or
  `cleanup`.

Do not expose the JDWP port to an untrusted network.

Do not use the current alpha release for remote or production debugging.

## Client notes

### CodeBuddy

Some current CodeBuddy environments may initially display:

```text
Description: No description
```

Use the host's tool-definition loading/search facility to obtain the actual schema.
Do not infer arguments from a tool name alone. Follow the
[installation guide](https://github.com/L1ch404/jolink-runtime/blob/main/INSTALL.md) for the specific CodeBuddy surface (CLI, IDE or
editor plugin), rather than assuming their configuration files are interchangeable.

## Development

Clone the repository and install development dependencies:

```bash
uv sync --extra dev --locked
```

Run the portable test suite:

```bash
uv run pytest -m "not mcp_java_e2e and not fast_test_e2e and not gradle_runtime_e2e"
```

Run the stdio server from the source checkout:

```bash
uv run jolink-runtime
```

Equivalent module entry point:

```bash
uv run python -m jolink_runtime.transport.stdio
```

A generic MCP client configuration can launch it directly from a checkout:

```json
{
  "mcpServers": {
    "jolink-runtime": {
      "command": "uv",
      "args": [
        "--directory",
        "/absolute/path/to/jolink-runtime",
        "run",
        "jolink-runtime"
      ]
    }
  }
}
```

## Tests

After changing joLink source, do not kill an MCP server and assume an existing
host tool handle will reconnect. Start a fresh server from the current
worktree through the real stdio protocol:

```bash
uv run python scripts/jolink_mcp_dev_client.py
```

The client prints the Git commit, dirty-worktree state, source fingerprint,
Python executable, and stderr path before accepting JSONL `tools/call`
requests. Send `{"command":"quit"}` to close the client and trigger normal
server cleanup. This is the canonical interactive verification path for
uncommitted code; a Codex/IDE MCP connection should be established only after
the code under test is frozen.

The real subprocess acceptance test exercises the MCP stdio boundary:

```bash
uv run pytest -q tests/e2e/test_stdio_mcp.py
```

It performs:

```text
initialize
-> tools/list
-> java_status({})
-> close the stdio client
-> wait for the server process to exit
```

The heavier real MCP/JVM suite is opt-in locally:

```bash
JOLINK_RUN_MCP_JAVA_E2E=1 \
  uv run pytest -q -m mcp_java_e2e tests/e2e/test_stdio_mcp_java.py
```

The managed Temurin 21 Worker and Java 8 application lifecycle have standalone
deep validators (Worker runtime and application/target JDK are different roles):

```bash
uv run python scripts/validate_jdt_worker_matrix.py \
  --target-java-home <jdk8> \
  --worker-java-home <jdk21>

uv run python scripts/validate_jdt8_product_mcp.py \
  --jdk8-home <jdk8> \
  --maven-home <maven-home>

JOLINK_RUN_FAST_TEST_E2E=1 \
JOLINK_FAST_TEST_JAVA8_HOME=<jdk8> \
  uv run pytest -q -m fast_test_e2e \
  tests/e2e/test_fast_test_product.py

uv run python scripts/validate_fast_test_build_jdk_matrix.py \
  --target-java8-home <jdk8> \
  --build-java-home <jdk8> \
  --build-java-home <jdk11> \
  --build-java-home <jdk17>

uv run python scripts/build_jdt_worker_release.py \
  --java-home <jdk8> \
  --maven <maven-executable> \
  --gradle <gradle-executable>
```

The canonical CI environment for the heavier suite is:

```text
Linux
Python 3.11
Application/target JDK 8/11/17/21; managed Worker JRE 21
```
