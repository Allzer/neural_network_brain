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

Coordinates: logical px (1969x1108 here). Spectacle PNG pixels = logical × 1.3 — divide screenshot
pixels by the scale (or have `vision_analyze` report the centre and convert).

## Verify / debug

- `hermes mcp test kde` — Hermes' own probe (connect + list tools).
- `python3 <skill_dir>/scripts/mcp_probe.py '[ ["list_windows",{}], ["system_status",{}] ]'` — raw JSON-RPC
  stdio probe that reproduces Hermes' stripped env; use it after editing `server.py` (needs a python with `mcp` installed: the Hermes install venv).
- `hermes mcp list|get|disable|enable kde` manage the registration; the run.sh launcher finds the
  interpreter that has `mcp` dynamically, so it survives Hermes updates/profile moves.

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
