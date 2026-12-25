# Native MCP Client

Hermes Agent has a built-in MCP client that connects to MCP servers at startup, discovers their tools, and makes them available as first-class tools the agent can call directly. No bridge CLI needed -- tools from MCP servers appear alongside built-in tools like `terminal`, `read_file`, etc.

## When to Use

Use this whenever you want to:
- Connect to MCP servers and use their tools from within Hermes Agent
- Add external capabilities (filesystem access, GitHub, databases, APIs) via MCP
- Run local stdio-based MCP servers (npx, uvx, or any command)
- Connect to remote HTTP/StreamableHTTP MCP servers
- Have MCP tools auto-discovered and available in every conversation

For ad-hoc, one-off MCP tool calls from the terminal without configuring anything, see the `mcporter` skill instead.

## Prerequisites

- **MCP Python dependencies** — included in the standard PM install through the `all` extra. Use PM to add the `mcp` extra.
- **Node.js** -- required for `npx`-based MCP servers (most community servers)
- **uv** -- required for `uvx`-based MCP servers (Python-based servers)

Install the MCP SDK:

```bash
python -c "import pm; pm.sync_venv(['mcp'], explicit=True)"
```

## Quick Start

Add MCP servers to `~/.hermes/config.yaml` under the `mcp_servers` key:

```yaml
mcp_servers:
  time:
    command: "uvx"
    args: ["mcp-server-time"]
```

Restart Hermes Agent. On startup it will:
1. Connect to the server
2. Discover available tools
3. Register them with the prefix `mcp_time_*`
4. Inject them into all platform toolsets

You can then use the tools naturally -- just ask the agent to get the current time.

## Configuration Reference

Each entry under `mcp_servers` is a server name mapped to its config. There are two transport types: **stdio** (command-based) and **HTTP** (url-based).

### Stdio Transport (command + args)

```yaml
mcp_servers:
  server_name:
    command: "npx"             # (required) executable to run
    args: ["-y", "pkg-name"]   # (optional) command arguments, default: []
    env:                       # (optional) environment variables for the subprocess
      SOME_API_KEY: "value"
    timeout: 120               # (optional) per-tool-call timeout in seconds, default: 120
    connect_timeout: 60        # (optional) initial connection timeout in seconds, default: 60
```

### HTTP Transport (url)

```yaml
mcp_servers:
  server_name:
    url: "https://my-server.example.com/mcp"   # (required) server URL
    headers:                                     # (optional) HTTP headers
      Authorization: "Bearer sk-..."
    timeout: 180               # (optional) per-tool-call timeout in seconds, default: 120
    connect_timeout: 60        # (optional) initial connection timeout in seconds, default: 60
```

### All Config Options

| Option            | Type   | Default | Description                                       |
|-------------------|--------|---------|---------------------------------------------------|
| `command`         | string | --      | Executable to run (stdio transport, required)     |
| `args`            | list   | `[]`    | Arguments passed to the command                   |
| `env`             | dict   | `{}`    | Extra environment variables for the subprocess    |
| `url`             | string | --      | Server URL (HTTP transport, required)             |
| `headers`         | dict   | `{}`    | HTTP headers sent with every request              |
| `timeout`         | int    | `120`   | Per-tool-call timeout in seconds                  |
| `connect_timeout` | int    | `60`    | Timeout for initial connection and discovery      |

Note: A server config must have either `command` (stdio) or `url` (HTTP), not both.

## How It Works

### Startup Discovery

When Hermes Agent starts, `discover_mcp_tools()` is called during tool initialization:

1. Reads `mcp_servers` from `~/.hermes/config.yaml`
2. For each server, spawns a connection in a dedicated background event loop
3. Initializes the MCP session and calls `list_tools()` to discover available tools
4. Registers each tool in the Hermes tool registry

### Tool Naming Convention

MCP tools are registered with the naming pattern:

```
mcp__<server>__<tool>
```

Hyphens and dots in names are replaced with underscores; the whole name is clamped to 64 chars
(LLM API limit) with a hash suffix. Tools are usually **deferred**: find them with `tool_search` and
call them via `tool_call` using the exact name (`tool_call(name="mcp__kde__list_windows", ...)`).

Examples:
- Server `filesystem`, tool `read_file` → `mcp__filesystem__read_file`
- Server `github`, tool `list-issues` → `mcp__github__list_issues`
- Server `my-api`, tool `fetch.data` → `mcp__my_api__fetch_data`

### Auto-Injection

After discovery, MCP tools are automatically injected into all `hermes-*` platform toolsets (CLI, Discord, Telegram, etc.). This means MCP tools are available in every conversation without any additional configuration.

### Connection Lifecycle

- Each server runs as a long-lived asyncio Task in a background daemon thread
- Connections persist for the lifetime of the agent process
- If a connection drops, automatic reconnection with exponential backoff kicks in (up to 5 retries, max 60s backoff)
- On agent shutdown, all connections are gracefully closed

### Idempotency

`discover_mcp_tools()` is idempotent -- calling it multiple times only connects to servers that aren't already connected. Failed servers are retried on subsequent calls.

### Reloading servers into a live session

Config edits are picked up by the running gateway on its own (periodic reconcile; the profile's
`gateway.log` shows `MCP servers reconciled with config (...): added=['<name>']`, and `hermes mcp add` /
`hermes mcp test <name>` talk to the same registry). But a **chat session's toolset is frozen at its
start**: an already-open session keeps its old tool list and calling a new `mcp__<server>__<tool>` there
fails with "not available in this session". Getting the new tools in, cheapest first:

- **New chat / new session** — sessions started after the server connected already have them.
- **CLI / TUI**: `/reload mcp` (prompts once about clearing the prompt cache; `always` persists the
  opt-out; a typed answer `/reload mcp always|cancel` also settles it). `/reload skills` rescans skills
  without touching the cache.
- **Desktop app**: `/reload` is deliberately hidden there (flagged `advanced` in the desktop slash
  catalog: "...not shown in the desktop slash palette. Use the relevant desktop control..."). Use the
  desktop control: **Settings → Возможности → MCP** and press Save on any server (or toggle a server /
  a tool) — the app calls `reload.mcp` (`silentReload`) for the active session. A full app restart also
  works.

Editing a server's **own code** (not its config) is a separate step: the gateway keeps its already
connected child process, so `kill <pid>` it — the client re-spawns the server on the next
`mcp__<server>__*` call (`logs/mcp-stderr.log` gets a new `starting MCP server '<name>'` line).
`hermes mcp disable/enable <name>` rewrites `config.yaml` but does not restart the live child on its
own, and `hermes mcp test <name>` always spawns a fresh probe process — so it reports the new tool list
even while the open session still sees the old one.

## Transport Types

### Stdio Transport

The most common transport. Hermes launches the MCP server as a subprocess and communicates over stdin/stdout.

```yaml
mcp_servers:
  filesystem:
    command: "npx"
    args: ["-y", "@modelcontextprotocol/server-filesystem", "/home/user/projects"]
```

The subprocess inherits a **filtered** environment (see Security section below) plus any variables you specify in `env`.

### HTTP / StreamableHTTP Transport

For remote or shared MCP servers. Requires the `mcp` package to include HTTP client support (`mcp.client.streamable_http`).

```yaml
mcp_servers:
  remote_api:
    url: "https://mcp.example.com/mcp"
    headers:
      Authorization: "Bearer sk-..."
```

If HTTP support is not available in your installed `mcp` version, the server will fail with an ImportError and other servers will continue normally.

## Security

### Environment Variable Filtering

For stdio servers, Hermes does NOT pass your full shell environment to MCP subprocesses. Only safe baseline variables are inherited:

- `PATH`, `HOME`, `USER`, `LANG`, `LC_ALL`, `TERM`, `SHELL`, `TMPDIR`
- Any `XDG_*` variables

All other environment variables (API keys, tokens, secrets) are excluded unless you explicitly add them via the `env` config key. This prevents accidental credential leakage to untrusted MCP servers.

```yaml
mcp_servers:
  github:
    command: "npx"
    args: ["-y", "@modelcontextprotocol/server-github"]
    env:
      # Only this token is passed to the subprocess
      GITHUB_PERSONAL_ACCESS_TOKEN: "ghp_..."
```

### Credential Stripping in Error Messages

If an MCP tool call fails, any credential-like patterns in the error message are automatically redacted before being shown to the LLM. This covers:

- GitHub PATs (`ghp_...`)
- OpenAI-style keys (`sk-...`)
- Bearer tokens
- Generic assignments to `token`, `key`, `API_KEY`, `password` and `secret` names

## Troubleshooting

### "MCP SDK not available -- skipping MCP tool discovery"

The `mcp` Python package is not installed. Install it:

```bash
python -c "import pm; pm.sync_venv(['mcp'], explicit=True)"
```

### "No MCP servers configured"

No `mcp_servers` key in `~/.hermes/config.yaml`, or it's empty. Add at least one server.

### "Failed to connect to MCP server 'X'"

Common causes:
- **Command not found**: The `command` binary isn't on PATH. Ensure `npx`, `uvx`, or the relevant command is installed.
- **Package not found**: For npx servers, the npm package may not exist or may need `-y` in args to auto-install.
- **Timeout**: The server took too long to start. Increase `connect_timeout`.
- **Port conflict**: For HTTP servers, the URL may be unreachable.

### "MCP server 'X' requires HTTP transport but mcp.client.streamable_http is not available"

The parenthesized cause, when present, is the import's own error. A transient failure (two
threads importing the SDK at once, or a dependency mid-swap during an update) is retried on the
next connect attempt, so it recovers without a restart. If the error persists, the MCP
dependencies are damaged; rebuild the recorded environment through PM:

```bash
hermes pm repair
```

### Tools not appearing

- Check that the server is listed under `mcp_servers` (not `mcp` or `servers`)
- Ensure the YAML indentation is correct
- Look at Hermes Agent startup logs for connection messages
- Tool names are prefixed with `mcp_{server}_{tool}` -- look for that pattern

### Connection keeps dropping

The client retries up to 5 times with exponential backoff (1s, 2s, 4s, 8s, 16s, capped at 60s). If the server is fundamentally unreachable, it gives up after 5 attempts. Check the server process and network connectivity.

## Examples

### Time Server (uvx)

```yaml
mcp_servers:
  time:
    command: "uvx"
    args: ["mcp-server-time"]
```

Registers tools like `mcp_time_get_current_time`.

### Filesystem Server (npx)

```yaml
mcp_servers:
  filesystem:
    command: "npx"
    args: ["-y", "@modelcontextprotocol/server-filesystem", "/home/user/documents"]
    timeout: 30
```

Registers tools like `mcp_filesystem_read_file`, `mcp_filesystem_write_file`, `mcp_filesystem_list_directory`.

### GitHub Server with Authentication

```yaml
mcp_servers:
  github:
    command: "npx"
    args: ["-y", "@modelcontextprotocol/server-github"]
    env:
      GITHUB_PERSONAL_ACCESS_TOKEN: "${GITHUB_PERSONAL_ACCESS_TOKEN}"
    timeout: 60
```

`${VAR}` placeholders resolve from the environment (which includes `~/.hermes/.env`) when the server connects, so the token itself never sits in `config.yaml`.

Registers tools like `mcp_github_list_issues`, `mcp_github_create_pull_request`, etc.

### Remote HTTP Server

```yaml
mcp_servers:
  company_api:
    url: "https://mcp.mycompany.com/v1/mcp"
    headers:
      Authorization: "Bearer ${COMPANY_API_KEY}"
      X-Team-Id: "engineering"
    timeout: 180
    connect_timeout: 30
```

### Multiple Servers

```yaml
mcp_servers:
  time:
    command: "uvx"
    args: ["mcp-server-time"]

  filesystem:
    command: "npx"
    args: ["-y", "@modelcontextprotocol/server-filesystem", "/path/to/allowed/dir"]

  github:
    command: "npx"
    args: ["-y", "@modelcontextprotocol/server-github"]
    env:
      GITHUB_PERSONAL_ACCESS_TOKEN: "${GITHUB_PERSONAL_ACCESS_TOKEN}"

  company_api:
    url: "https://mcp.internal.company.com/mcp"
    headers:
      Authorization: "Bearer ${COMPANY_API_KEY}"
    timeout: 300
```

All tools from all servers are registered and available simultaneously. Each server's tools are prefixed with its name to avoid collisions.

## Building a local stdio MCP server

Python servers run in Hermes' own venv, which ships **mcp 2.x** — there is no `FastMCP`; use
`from mcp.server.mcpserver import MCPServer`:

```python
from mcp.server.mcpserver import MCPServer

mcp = MCPServer(name="my-server", version="1.0.0", instructions="...")

@mcp.tool()
def do_thing(query: str = "") -> str:
    """Description shown to the model."""
    return json.dumps({"ok": True})

if __name__ == "__main__":
    mcp.run()   # stdio by default
```

Type hints become the input schema (`Optional[str]` / `str = ""` are optional). Return JSON strings;
report failures as `{"ok": false, "error": ...}` instead of raising.

### Authoring checklist

1. **Launcher** — `run.sh` that resolves the interpreter dynamically (Hermes updates and profile
   moves change the hashed venv path): loop over `~/.hermes/installs/*/environments/*/venv/bin/python3`,
   pick the first where `import mcp.server.mcpserver` succeeds, then `exec "$py" server.py`.
2. **Register** — `printf 'y\n' | hermes mcp add <name> --command /abs/path/run.sh`. The command asks
   "Enable all N tools? [Y/n/select]" on stdin — piped without input it prints "Cancelled" and saves
   nothing. Then `hermes mcp test <name>` to confirm connect + tool list.
3. **Test without Hermes** — a raw JSON-RPC stdio probe (initialize → notifications/initialized →
   tools/list → tools/call) under the stripped env reproduces exactly what the client sends and prints
   every tool result: the `kde-desktop-mcp` / `win-desktop-mcp` skills ship one as `scripts/mcp_probe.py`.
   It catches schema/validation bugs that `hermes mcp test` (connect + list only) never sees; always
   assert a negative case (`{"ok": false, "error": ...}`) next to the happy path.
4. **Stripped env** — the subprocess receives only PATH/HOME/USER/LANG/TERM/SHELL/TMPDIR/XDG_*.
   Derive `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS` and `WAYLAND_DISPLAY` inside the server when it
   needs the user session instead of relying on `env:` config.
5. **Version it** — bump `MCPServer(version=...)` and mention new tools in `instructions`; the version
   is what distinguishes old and new code on the wire.
6. **Flat, explicit tool surface** — one tool per operation, plain `str`/`int` args; the tool
   docstring is the model's whole manual (it becomes the deferred-tool catalog description), so spell
   out defaults, accepted values and the JSON shape returned.
7. **Return shape** — always JSON (`json.dumps(..., ensure_ascii=False, indent=1)`) with `ok` first;
   clip large stdout/stderr (e.g. 12 K chars, head+tail with an omitted-chars marker) — MCP results spill
   to disk at 50 K chars.
8. **Timeouts** — Hermes' per-call MCP timeout defaults to 120 s (`mcp_servers.<name>.timeout`); cap
   internal subprocess waits at ~110 s and report `timed_out: true` itself instead of letting the call
   be killed server-side.
9. **Persistence inside the server** — keep state next to `server.py`, write atomically (`tmp` +
   `os.replace`), validate every user-supplied name with a regex before touching a path
   (`^[a-z0-9][a-z0-9_]{0,47}$`), and syntax-check (`compile()` / `bash -n`) anything stored for later
   execution. Never store secrets in the server dir.
10. **Live reload** — editing `server.py` does NOT reload the gateway's already-connected child
    process: `kill <pid>` it and the client re-spawns the server on the next `mcp__<server>__*` call
    (`logs/mcp-stderr.log` gains a new `starting MCP server '<name>'` line). `hermes mcp disable/enable
    <name>` rewrites `config.yaml` but does not restart the live child by itself. Then, because a chat
    session freezes its `tools[]` at start, new tool names only become callable after `reload.mcp`
    (desktop: Settings → Возможности → MCP → Save; CLI/TUI: `/reload mcp`) or in a new chat.

### Persisting frequently used scripts as MCP tools

When the same multi-step recipe gets rewritten from a skill on every task, give the server a script
registry instead of a bigger fixed tool list: `script_save(name, code, description, args_hint,
interpreter, timeout)` / `script_list(query)` / `script_read(name)` / `script_run(name, args, timeout)` /
`script_delete(name)`, backed by `<server dir>/scripts/<name>.{py,sh}` plus a `<name>.json` sidecar
(description, args_hint, interpreter, timeout, run counters). `script_run` executes with the venv
python (cwd=`$HOME`, derived session env), clips output and caps timeouts. See `kde-desktop-mcp` for
the reference implementation, tool docs and pitfalls.

Trade-off: skills stay the canonical home for procedures and are the source of truth; the registry is
for hot recipes you want to invoke in a single tool call (and it gives you run counters and
`script_list` discoverability). If a skill script changes, re-save it through `script_save` — the
registry copy is what `script_run` executes.

## Sampling (Server-Initiated LLM Requests)

Hermes supports MCP's `sampling/createMessage` capability — MCP servers can request LLM completions through the agent during tool execution. This enables agent-in-the-loop workflows (data analysis, content generation, decision-making).

Sampling is **enabled by default**. Configure per server:

```yaml
mcp_servers:
  my_server:
    command: "npx"
    args: ["-y", "my-mcp-server"]
    sampling:
      enabled: true           # default: true
      model: "gemini-3-flash" # model override (optional)
      max_tokens_cap: 4096    # max tokens per request
      timeout: 30             # LLM call timeout (seconds)
      max_rpm: 10             # max requests per minute
      allowed_models: []      # model whitelist (empty = all)
      max_tool_rounds: 5      # tool loop limit (0 = disable)
      expose_client_tools: false # advertise extended sampling.tools capability
      log_level: "info"       # audit verbosity
```

Servers can also include `tools` in sampling requests for multi-turn tool-augmented workflows. The `max_tool_rounds` config prevents infinite tool loops. Hermes does not advertise the extended `sampling.tools` client capability unless `expose_client_tools: true` is set, because some strict MCP servers reject unknown sampling sub-capabilities during initialization. Most servers only need normal sampling; enable `expose_client_tools` only for servers that explicitly support sampling tool callbacks. Per-server audit metrics (requests, errors, tokens, tool use count) are tracked via `get_mcp_status()`.

Disable sampling for untrusted servers with `sampling: { enabled: false }`.

## Notes

- MCP tools are called synchronously from the agent's perspective but run asynchronously on a dedicated background event loop
- Tool results are returned as JSON with either `{"result": "..."}` or `{"error": "..."}`
- The native MCP client is independent of `mcporter` -- you can use both simultaneously
- Server connections are persistent and shared across all conversations in the same agent process
- Adding or removing servers does not need a full process restart: the gateway reconciles config on its own, and existing chats pick the tools up via a new chat, desktop Settings → MCP → Save, or `/reload mcp` in CLI/TUI (see "Reloading servers into a live session")
