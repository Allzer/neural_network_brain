---
name: kde-desktop-mcp
description: Control KDE Plasma via MCP.
version: 1.0.0
platforms: [linux]
metadata:
  hermes:
    tags: [kde, wayland, mcp, desktop, screenshot, clipboard]
    category: desktop
---

# kde_desktop MCP server (KDE Plasma Wayland desktop control)

Local stdio MCP server installed in the Hermes profile, registered as server key `kde`.
It exists because `computer_use` only sees XWayland windows on this host (native Wayland apps like
Telegram Desktop / the Hermes app are invisible), and `wmctrl`/`xdotool`/`kdotool` are not installed.
Use it instead of hand-writing KWin D-Bus scripts for ordinary desktop tasks.

- Files: `/home/denis/.hermes/profiles/glupi/mcp/kde_desktop/` (`server.py`, `uinput_ctl.py`, `run.sh`)
- Config: `mcp_servers.kde.command: .../run.sh` in the profile `config.yaml` (added with `hermes mcp add kde --command <run.sh>`)
- Hermes registers its tools as `mcp__kde__<tool>` (often deferred: find them with `tool_search`, then `tool_call`). A chat session's toolset is frozen at its start: after adding/editing the server, open a new chat, or in the desktop app use Settings → Возможности → MCP → Save on the server (triggers `reload.mcp` for the active session); CLI/TUI use `/reload mcp` — see `hermes-agent` `references/native-mcp.md`.

## Tools

| Tool | What it does |
|---|---|
| `list_windows(query="")` | uuids, captions, class, pid, geometry (logical px), active/minimized/maximizeMode/fullScreen. `query` matches uuid, class, caption, desktopFile (substring) |
| `active_window()` | focused window record |
| `window_action(target, action)` | action = activate \| maximize \| restore \| minimize \| close \| fullscreen_on \| fullscreen_off |
| `screenshot(window="", path="")` | Spectacle PNG; empty `window` = full desktop (2560x1440 px), else focuses that window and grabs it. Returns abs path + width/height/bytes |
| `get_clipboard()` / `set_clipboard(text)` | Wayland clipboard (set verifies by readback) |
| `notify(title, body, urgency)` | desktop notification |
| `cursor_position()` | pointer in logical px |
| `click(x, y, button, clicks, activate)` | adaptive uinput move + click; `activate=<window>` re-focuses target inside the same call so Hermes/other UI cannot steal the click |
| `press_key(combo, repeat)` | uinput combo: `enter`, `esc`, `ctrl+v`, `ctrl+shift+t`, `alt+f4`, … |
| `type_text(text, submit=False, activate="")` | wl-copy + Ctrl+V (+ optional Enter); overwrites the clipboard |
| `system_status()` | uptime, loadavg, cpu %, mem/swap, disks, hwmon temps, battery, top processes |
| `script_save(name, code, description, args_hint, interpreter, timeout)` | persist a reusable helper script (python or bash); syntax-checked before it is written, overwrite keeps run stats |
| `script_list(query="")` | saved scripts with description, args_hint, interpreter, runs, last_run_at (most recently used first) |
| `script_read(name)` | metadata + full source of one saved script |
| `script_run(name, args="", timeout=0)` | run a saved script: exit code, duration, stdout/stderr; `args` is a shell-quoted string |
| `script_delete(name)` | remove a saved script + metadata |

Script registry (reuse of multi-step recipes): `<server dir>/scripts/<name>.{py,sh}` with a
sidecar `<name>.json` (description, args_hint, interpreter, timeout, runs, last_run_at).
`script_run` executes with the Hermes venv python (PIL available), cwd=`$HOME`, the user-session
env injected, output clipped at 12 K chars, timeout capped at 110 s (Hermes' MCP call timeout is
120 s). Before writing a desktop recipe from scratch, call `script_list` — a proven script may
already be there. Seeded entry: `tg_send` (Telegram one-shot send, mirrors the
`telegram-desktop-wayland` skill's `scripts/tg_fast.py`; if that skill script changes, re-save it
through `script_save` — the registry copy is what `script_run` executes).

Coordinates: logical px. The scale is per-session (seen 1.3 at 2560×1440 and 1.35 at 1920×1080 → logical
1422×800): derive it from the fullscreen screenshot width ÷ the logical screen width (or window geometry) rather
than trusting a fixed number. `screenshot(window=…)` returns a DIFFERENT pixel size than the fullscreen capture
(2096×1197 for a 1422×756 window once) — never mix the two when converting coordinates.

## Verify / debug

- `hermes mcp test kde` — Hermes' own probe (connect + list tools).
- `python3 <skill_dir>/scripts/mcp_probe.py '[ ["list_windows",{}], ["system_status",{}] ]'` — raw JSON-RPC
  stdio probe that reproduces Hermes' stripped env; use it after editing `server.py` (needs a python with `mcp` installed: the Hermes install venv).
- `hermes mcp list|get|disable|enable kde` manage the registration; the run.sh launcher finds the
  interpreter that has `mcp` dynamically, so it survives Hermes updates/profile moves.

## Extending the server

1. Edit `server.py`: add `@mcp.tool()`, bump `VERSION`, return JSON through `_jout` / `_err` (never
   raise from a tool); keep the input schema to plain `str`/`int` args with defaults.
2. Test it in raw JSON-RPC first: `python3 <skill_dir>/scripts/mcp_probe.py '[ ["new_tool", {"arg": 1}] ]'`
   — plus a deliberately bad call, expected to return `{"ok": false, "error": ...}`. The probe runs
   under Hermes' stripped env, so it catches env bugs too.
3. `hermes mcp test kde` — Hermes-side discovery (tool count grows by one, description visible).
4. `kill $(pgrep -f kde_desktop/server.py)` — the next `mcp__kde__*` call re-spawns the server with
   the new code (see Pitfalls); then `reload.mcp` (desktop Settings → Возможности → MCP → Save) or a new
   chat to make the new tool callable in a session.
5. Document the tool in the table above and any gotcha in Pitfalls. The generic authoring rules
   (timeout budget, return shape, atomic state, registry pattern) live in the `hermes-agent` skill →
   `references/native-mcp.md` → "Building a local stdio MCP server"; that skill is bundled, but Hermes
   tracks user edits (`hermes skills list-modified`) and `hermes update` keeps them, so profile
   lessons belong here.
   The `tg_send` entry in the script registry is a copy — if `tg_fast.py` in the
   `telegram-desktop-wayland` skill changes, re-save it via `script_save`.

## Pitfalls (learned the hard way)

- KWin 6 scripting: focus = `workspace.activeWindow = w`; maximize = `w.setMaximize(true, true)`;
  close = **`w.closeWindow()`** (`w.close` is undefined); no `setMaximized()`.
- KWin scripting `loadScript(path, pluginName)` + `Scripting.start` on `/Scripting` (there is no usable
  `/Scripting/ScriptN.run`); clean up with `unloadScript(pluginName)`. `print()` never reaches the
  journal — data must travel in `throw new Error('TAG ...')`, then grep `journalctl --user -b -n 200 -o cat`.
- `wl-copy` forks a selection daemon that inherits its stdio: `subprocess.run(..., capture_output=True/timeout)`
  hangs forever (timeout kills the parent, not the daemon). Spawn it detached, feed stdin, treat
  "still alive after 1 s" as success, and never read its stderr pipe.
- Maximizing/minimizing a `kdialog` dialog can close it — test window actions on a normal window
  (Konsole) and restore its original state.
- `pkill -f <pattern>` also matches the shell command line that contains the pattern (kills your own
  terminal call). Use `pkill -x kdialog`.
- The MCP subprocess gets a stripped env (no DBUS/WAYLAND vars): the server derives
  `XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS`, `WAYLAND_DISPLAY` itself — keep that helper if extending it.
- `type_text` cannot place a caret: for fields with prefilled text send `press_key("ctrl+a")` first
  (works in Qt/GTK entries; verified end-to-end against `kdialog --inputbox`).
- After editing `server.py` the live gateway keeps running the old child process; `kill <pid>` of
  `kde_desktop/server.py` does not break the agent — the client re-spawns the server on the next
  `mcp__kde__*` call (`logs/mcp-stderr.log` logs a fresh `starting MCP server 'kde'`). But a chat
  session freezes its `tools[]` at start, so newly added tool names only become callable after
  `reload.mcp` (desktop Settings → Возможности → MCP → Save) or in a new chat; `hermes mcp test kde`
  confirms the server-side discovery on its own.
- `click` stops at ±4 logical px, fine for buttons/menu items but too coarse for small canvas interiors
  (bucket-fill seeds). For sub-pixel placement run the closed-loop `Painter.move_to(x, y, tol=1.0)` from
  `kde-wayland-window-control` → `scripts/kdraw.py` (and `references/kolourpaint-drawing.md` for painting).
- KWin-script cursor reads must carry a unique tag per call (uuid) — a fixed tag returns stale journal lines
  and closed-loop moves then thrash (a drag with the button down once grabbed a title bar and un-maximized
  the window).
- After `Ctrl+N` in an app a NEW window appears with the same geometry: re-read `list_windows` and pass the
  new uuid as `activate` for later clicks — the old window stays behind it.
- `hermes mcp disable/enable kde` rewrites `config.yaml` but does NOT restart the already-connected
  child process (gateway reconcile does not fire on that toggle alone) — kill the pid if you need the
  new code in the live connection.
- `window_action maximize` sometimes returns ok with `maximizeMode` still 0 — call it again (the retry
  stuck).
- Screenshots (fullscreen and `window=…`) include the pointer's brush-preview dot in paint apps — move
  the pointer off the canvas before pixel checks; the preview is not image content (Undo stays disabled).
