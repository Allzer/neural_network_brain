---
name: win-desktop-mcp
description: Control the Windows desktop via MCP server win.
version: 1.0.0
platforms: [windows]
metadata:
  hermes:
    tags: [windows, mcp, desktop, screenshot, clipboard, sendinput]
    category: desktop
---

# win_desktop MCP server (Windows desktop control)

Local stdio MCP server in the Hermes profile, registered as server key `win`.
Windows twin of `kde-desktop-mcp`: native window management, screenshots, clipboard,
mouse/keyboard synthesis and system status, without PowerShell snippets per task.

- Files: `%LOCALAPPDATA%\hermes\profiles\glupi\mcp\win_desktop\` (`server.py`, `run.cmd`, `probe.py`)
- Config: `mcp_servers.win.command: cmd.exe`, `args: [/c, <...>\run.cmd]` (written by
  `printf 'Y\n' | hermes mcp add win --command cmd.exe --args /c <run.cmd>`; the command prompts
  "Enable all N tools?", so pipe `Y` when running non-interactively).
- Hermes registers tools as `mcp_win_<tool>` (`mcp__win__<tool>` in the desktop UI). A chat's
  toolset is frozen at start: open a new chat, or in the desktop app use Settings → Возможности →
  MCP → Save on the server (`reload.mcp`); CLI/TUI: `/reload mcp`.
- `run.cmd` finds a Python with the `mcp` package dynamically (PATH first, then any
  `%LOCALAPPDATA%\hermes\installs\*\environments\*\venv\Scripts\python.exe`) — never hardcode
  the hashed venv path, Hermes updates move it.

## Tools

| Tool | What it does |
|---|---|
| `list_windows(query="")` | hwnd, title, class, exe, pid, rect [l,t,r,b] px; active/minimized/maximized/fullscreen. `query` matches title/class/exe/hwnd substring |
| `active_window()` | foreground window record (or exists=false) |
| `window_action(target, action)` | target = hwnd or unique substring; action = activate \| maximize \| restore \| minimize \| close \| fullscreen_on \| fullscreen_off. Returns ok + resulting state |
| `screenshot(window="", path="")` | PNG → abs path, width, height, bytes, `source` (`full-desktop` \| `screen-foreground` \| `printwindow` \| `screen-crop`). Empty window = whole virtual screen (all monitors) |
| `get_clipboard()` / `set_clipboard(text)` | Unicode clipboard; set verifies by read-back |
| `notify(title, body, urgency)` | Windows toast (PowerShell 5.1 WinRT, best effort, returns ok) |
| `cursor_position()` | pointer [x, y] in physical px |
| `click(x, y, button, clicks, activate)` | SetCursorPos + SendInput; `activate=<window>` refocuses inside the same call before clicking |
| `press_key(combo, repeat)` | SendInput combo: `enter`, `esc`, `ctrl+v`, `ctrl+shift+t`, `alt+f4`, `win+d`, `f5`, … |
| `type_text(text, submit=False, activate="")` | KEYEVENTF_UNICODE keystrokes (Cyrillic OK, clipboard untouched); `\n`/`\t` handled |
| `system_status()` | uptime, cpu %, mem/swap, disks, battery, top processes, monitors, foreground, dpi_mode |

## Coordinates & screenshots

- The process sets per-monitor-v2 DPI awareness at startup, so every coordinate is a physical
  screen pixel identical to screenshot pixels (no scale factor like KDE's 1.3).
- Multi-monitor: `screenshot()` covers the virtual screen and returns `virtual_origin` +
  `monitors[]`; `screen_x = image_x + virtual_origin[0]` (here the desktop is 6400x2520 with
  origin [-1920,-1080] and four monitors; primary 2560x1440 at [0,0]).
- Window capture order: foreground & visible → screen crop; otherwise PrintWindow
  (PW_RENDERFULLCONTENT=2, flag 0 retry), blank (all-black) result → fallback screen crop;
  minimized windows usually cannot be captured — restore/activate first.
- Minimized windows report rect around [-31993, -32000, ...] — that is the Windows
  icon position, not an error.

## Verify / debug

- `hermes mcp test win` — Hermes' own probe (connect + list tools).
- `python <mcp dir>/probe.py '[ ["list_windows",{}], ["system_status",{}] ]'` — raw JSON-RPC stdio
  probe using Hermes' stripped env (`cmd.exe /c run.cmd`); run with the Hermes venv python (has `mcp`).
- `hermes mcp list|get|disable|enable win` manage the registration.
- Input end-to-end test without touching user apps: run a tiny Tk harness (Entry with
  `trace_add("write", …)` logging to a file, `<Control-a>`/`<F5>` bindings, a Button) as a
  background process, then drive it through the probe (`window_action activate`, `type_text`,
  `press_key`, `click`) and assert the log file.

## Extending the server

Authoring rules are platform-independent: `hermes-agent` skill → `references/native-mcp.md` →
"Building a local stdio MCP server" (launcher that resolves the venv dynamically, stripped env,
timeout budget under Hermes' 120 s call limit, JSON return shape, killing the live child process
after editing `server.py`, `reload.mcp` for a frozen session).

Optional but useful: `kde-desktop-mcp`'s script registry (`script_save` / `script_list` / `script_read` /
`script_run` / `script_delete`, scripts in `<server dir>/scripts/<name>.{py,sh}` + `<name>.json`) lets
the agent persist a multi-step recipe as a single MCP call instead of rewriting PowerShell/uinput code.

## Pitfalls (learned the hard way)

- Installed `mcp` is 2.x: `from mcp.server.fastmcp import FastMCP` raises — use
  `from mcp.server.mcpserver import MCPServer`; `@server.tool(description=...)`, `server.run("stdio")`,
  sync tool functions are fine.
- ctypes on 64-bit: set `argtypes`/`restype` for every handle-returning API (`GlobalAlloc`,
  `GlobalLock`, `GetClipboardData`, `CreateCompatibleBitmap`, `SelectObject`, `OpenProcess`, …)
  and for every function taking a callback (`EnumWindows`, `EnumDisplayMonitors`) — otherwise
  pointers are truncated to 32 bits.
- Clipboard structures: `GlobalLock` returns a pointer (`restype=c_void_p`); after a successful
  `SetClipboardData` the system owns the handle (never `GlobalFree` it).
- Foreground lock: `SetForegroundWindow` from a background process is ignored unless you tap ALT
  first and `AttachThreadInput` to the current and target foreground threads; verify with
  `GetForegroundWindow()` and fall back to `SwitchToThisWindow`. Hermes/other windows steal the
  foreground between tool calls — refocus inside the same call via the `activate=` parameter.
- `hermes mcp add` is interactive (asks to enable all tools); pipe `Y` to its stdin or the server
  is not saved.
- Window screenshots include DWM's invisible resize borders in `GetWindowRect`; crop with
  `DwmGetWindowAttribute(DWMWA_EXTENDED_FRAME_BOUNDS=9)` for the visual rect.
- `fullscreen_on` strips the caption styles (WS_CAPTION/THICKFRAME/SYSMENU/MINBOX/MAXBOX) and
  snaps to the monitor; `fullscreen_off` restores the saved style/rect (comes back within ~7 px
  of the original rect). Apps that draw their own chrome may ignore the style change.
- Toasts: PowerShell 5.1 WinRT (`ToastNotificationManager`) with `-EncodedCommand` (UTF-16LE) and
  the XML passed as base64 — avoids all quoting/encoding problems and Cyrillic works; use
  `CREATE_NO_WINDOW` so no console flashes. AUMID `{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe`.
- A full-desktop PNG of a 4-monitor virtual screen is ~4.7 MB / 6400x2520; prefer window
  screenshots when only one app matters.
