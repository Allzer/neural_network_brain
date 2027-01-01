---
name: kde-wayland-window-control
description: "KDE Wayland: windows, screenshots, typing and clicks"
version: 1.1.0
platforms: [linux]
metadata:
  hermes:
    tags: [kde, plasma, wayland, kwin, window-management, dbus]
    category: desktop
---

# KDE Plasma Wayland window control (KWin scripting over D-Bus)

Use when you need to focus, raise, maximize/restore, minimize or find native Wayland windows on KDE Plasma 6
(e.g. "разверни Telegram на весь экран"), or to click/type/send a message in a native Wayland app
(e.g. "напиши в чат X сообщение Y"). Window management is Part 1; pointer/keyboard input is Part 2.

**Prefer the `kde_desktop` MCP server for routine work first** — skill `kde-desktop-mcp`, tools
`mcp__kde__list_windows` / `window_action` / `screenshot` / `click` / `type_text` / `press_key` wrap everything
below in one call (no hand-written KWin scripts, journal greps or vision round-trips). Drop to the manual
recipe here when the MCP tools are not available in the session or the task needs custom KWin scripting.

## Scope / what this covers
- Finding any open window (captions, classes, geometry, state) without `wmctrl`/`xdotool`.
- Focusing/raising a window, maximizing it to the full work area (or restoring it), un-minimizing.
- Taking a genuine screenshot of the composited Wayland desktop.
- Launching an app that is installed but not running (Telegram Desktop example).
- Clicking a UI element and typing/sending text inside a native Wayland app (uinput virtual mouse/keyboard,
  clipboard paste, KWin cursorPosition feedback).
- Locating UI targets from a Spectacle screenshot with `vision_analyze(region=…)`.
- Painting/drawing on a canvas app with the pointer (uinput drag strokes, bucket fill) — Part 3.

## Environment this was proven on
- Fedora, KDE Plasma (Wayland session), `kwin 6.8.4`, KWin D-Bus service `org.kde.KWin`.
- No `wmctrl` / `xdotool` / `kdotool` installed; `qdbus-qt6` is available.
- `computer_use capture(app='screen')` and `computer_use list_windows` only see **XWayland** windows
  (e.g. AmneziaVPN, xwaylandvideobridge) — native Wayland apps like Telegram Desktop are invisible to them.
  Do NOT trust an Xwayland-only screenshot to decide whether a Wayland app is visible.
  For a true desktop screenshot use Spectacle (see Verification).
- Logical screen geometry here is 1969×1108 (2560×1440 at scale 1.3); work area above the panel is 1969×1064.

## Key facts
- KWin 6 API: `workspace.windowList()`, `window.resourceClass`, `window.caption`, `window.pid`,
  `window.maximizeMode` (0=none,1=vert,2=horiz,3=full), `window.setMaximize(vertically, horizontally)`,
  `window.minimized` (read/write bool), `workspace.activeWindow = win` to focus/raise (assignment, not `win.activate()`).
- There is NO `setMaximized()` / `maximized` property in KWin 6 — it throws "is not a function".
- Close a window with `window.closeWindow()` (`window.close` is undefined). Dialogs such as `kdialog` can vanish when maximize/minimize is applied to them — test window actions on a normal window and restore its state.
- `workspace.clientArea(...)` needs real C++ Output/VirtualDesktop objects; passing wrapper objects from plain JS throws
  "Passing incompatible arguments to C++ functions is not allowed" — read `frameGeometry` instead.
- KWin's `print()` does not reach the journal, and **script JS exceptions DO** appear in the user journal.
  So report data by `throw new Error('TAG ' + data)` and grep the journal. Quote the tag exactly with `grep -F`.
- Loading a script: `loadScript(path, pluginName)` returns an id, but do not rely on the `/Scripting/Script<id>` object path;
  call `org.kde.kwin.Scripting.start` on `/Scripting`, then `unloadScript(pluginName)` to clean up.

## Procedure: find & maximize/focus an app window
1. Find the process: `pgrep -af -i <app>` (Telegram here is `~/Telegram/Telegram`).
2. Write a script `~/.hermes/cache/scratch/kwin-tg/<name>.js`:

```javascript
const wins = workspace.windowList();
let tg = null;
for (const w of wins) {
    if (String(w.resourceClass || '').toLowerCase().indexOf('telegram') !== -1) tg = w;
}
if (!tg) { throw new Error('TGMAX not found'); }
try { if (tg.minimized) tg.minimized = false; } catch (e) {}
try { tg.setMaximize(true, true); } catch (e) {}
workspace.activeWindow = tg;
const g = tg.frameGeometry;
throw new Error('TGMAX mode=' + tg.maximizeMode + ' min=' + tg.minimized + ' fs=' + tg.fullScreen +
  ' geom=' + Math.round(g.width) + 'x' + Math.round(g.height) + '@' + Math.round(g.x) + ',' + Math.round(g.y) +
  ' active=' + (workspace.activeWindow === tg));
```

3. Run it:
```bash
qdbus-qt6 org.kde.KWin /Scripting org.kde.kwin.Scripting.loadScript /path/to/script.js tg_max_once >/dev/null 2>&1
qdbus-qt6 org.kde.KWin /Scripting org.kde.kwin.Scripting.start >/dev/null 2>&1
sleep 1.5
journalctl --user -b --no-pager -n 15 | grep -F 'TGMAX' | tail -1
qdbus-qt6 org.kde.KWin /Scripting org.kde.kwin.Scripting.unloadScript tg_max_once >/dev/null 2>&1
```

4. Expected output: `TGMAX mode=3 min=false fs=false geom=1969x1064@0,0 active=true`
   (`1969x1064` is this machine's work area: virtual 2560x1440 at scale 1.3, minus panel.)

## Maximize vs fullscreen
"Развернуть на весь экран" is implemented as **maximize** (`setMaximize(true, true)`, `maximizeMode=3`):
window fills the work area, taskbar/panel and titlebar buttons stay visible. Do not use
`fullScreen = true` unless the user explicitly wants a borderless fullscreen mode.

## Finding/restoring a window
- «Открой <app>» when the process already runs (`pgrep -af -i <app>`): do not launch a second instance — find
  its window in `workspace.windowList()` by `resourceClass` (Firefox is `org.mozilla.firefox`; match
  case-insensitively with `indexOf`), un-minimize it, set `workspace.activeWindow = win`, and report the
  window's `active=true`, state and `frameGeometry` from the thrown tag. Only start the binary if no process
  is running (or the user explicitly asked for a new window).
  ```javascript
  let w0 = null;
  for (const w of workspace.windowList()) {
      if (String(w.resourceClass || '').toLowerCase().indexOf('<app>') !== -1) w0 = w;
  }
  if (!w0) { throw new Error('TAG not found'); }
  try { if (w0.minimized) w0.minimized = false; } catch (e) {}
  workspace.activeWindow = w0;
  throw new Error('TAG class=' + w0.resourceClass + ' mode=' + w0.maximizeMode + ' min=' + w0.minimized +
    ' active=' + (workspace.activeWindow === w0));
  ```
- Restore: `tg.setMaximize(false, false)`.
- Minimize: `tg.minimized = true`; un-minimize: `tg.minimized = false`.
- List all windows (debug): build a string in the script and `throw new Error('TAG ' + recs.join(' ;; '))`;
  each record: `resourceClass|caption|minimized|maximizeMode|fullScreen|WxH@x,y|internalId|skipTaskbar`.

## Verification (true Wayland screenshot)
`spectacle -b -n -f -o /abs/path.png` (2560x1440 PNG of full desktop), then inspect with `vision_analyze`.
`computer_use capture` is NOT a valid check here — it only grabs the Xwayland root window.

## Launching the app if not running
Telegram Desktop is at `/home/denis/Telegram/Telegram` (process command line). Start it with
`nohup /home/denis/Telegram/Telegram >/dev/null 2>&1 &` (desktop file: `org.telegram.desktop_*.desktop`), then poll `pgrep -f Telegram`.

## Part 2 — Clicking and typing in native Wayland apps

When the task goes past window management (click a chat row in Telegram, fill a field, press Enter), no X11 tool
helps — `xdotool` XTest only reaches Xwayland windows — and `computer_use` does not see the window at all.
Drive the kernel's uinput devices instead. On this machine the user is in the `/dev/uinput` ACL (write access
without sudo).

### Devices (scripts/uinput_ctl.py)
- Use `scripts/uinput_ctl.py` from `/usr/bin/python3` (system python has everything via ctypes; stdlib only).
  Keep the device open for the whole action sequence and `close()` at the end (UI_DEV_DESTROY).
- Write the **legacy** `uinput_user_dev` layout: 80-byte name + 4×u16 id + u32 ff_effects_max + 1024 zero bytes
  (1116 total). The newer `uinput_setup` write() returned `EINVAL` on this kernel — do not "modernise" it.
- Set EV/KEY/REL bits with `UI_SET_EVBIT`/`UI_SET_KEYBIT`/`UI_SET_RELBIT` ioctls BEFORE `UI_DEV_CREATE`, then
  sleep ~0.6–1.0 s before sending events so KWin/libinput registers the device. Each event is followed by EV_SYN(0).
- Mouse = EV_REL REL_X/REL_Y + BTN_LEFT; keyboard = EV_KEY codes 1..249. Keep the caller's sequence inside one
  script invocation: a device created and immediately closed may drop its first events.

### Positioning the pointer — closed loop via `workspace.cursorPos`
- KWin exposes `workspace.cursorPos` = `{x, y}` in **logical** pixels (read-only; no warp API). Move with relative
  uinput steps and read the position back.
- `scripts/get_cursor.sh` runs a one-line KWin script that `throw new Error('CURPOS x,y')`, loads it with qdbus,
  greps the journal and echoes `x y`. With `sleep 0.25` one read costs ≈0.3 s (it was ≈1.3 s with `sleep 1.2`);
  budget 4–6 reads per target, so one click takes ≈5–7.5 s.
- Pointer acceleration makes relative motion non-linear (≈0.5 px per uinput unit for tiny steps, up to ≈1.8 for
  200-unit moves). Never do a single calibrated jump: `scripts/pos_and_click.py <x> <y> click` runs an adaptive
  loop (estimate gain, move, re-read, update gain, stop at |error| ≤ 4 logical px) and then clicks BTN_LEFT.
- Convert screenshot pixels to logical coords: divide by the display scale (1.3 here: 2560×1440 PNG ↔ 1969×1108
  logical). `round(px / 1.3)`.
- **Every cursor-read script needs a unique tag** (e.g. `CURPOS<uuid4hex>`): `journalctl -n …` also returns lines
  from earlier runs, so a reused tag returns a stale position and closed-loop moves thrash — a drag with the button
  down can even grab a title bar and un-maximize the window. Retry the parse over a few 60–80 ms sleeps rather
  than one fixed long sleep.
- When calling qdbus from Python pass the member as ONE dotted argv (`org.kde.kwin.Scripting.loadScript`);
  passing `org.kde.kwin.Scripting` and `loadScript` as two args fails with "Cannot find 'org.kde.kwin.Scripting'
  in object /Scripting".
- Measured gain for a continuous stream of 6–10-unit steps (~4 ms apart) is ≈1.8–1.9 logical px per unit; it drops
  sharply for single tiny moves. Open-loop drawing with a wrong gain scales the whole figure (a circle came out
  0.6×), so either calibrate the gain first or re-sync with the closed loop every few path points (see Part 3).

### Locating the target and verifying
- Take a Spectacle screenshot, then `vision_analyze` with `region=[x1,y1,x2,y2]` crops of the relevant area
  (left chat column, bottom input bar) and ask for the centre of the row/field in original-image pixels. In the
  same pass ask what window is foreground and whether the expected chat/state is shown.
- After every state-changing step (click, paste, Enter) take a fresh screenshot and confirm with `vision_analyze`
  before the next step — a click may have missed or landed on the wrong row.
- The user or the Hermes UI can steal focus between steps: before each click/keystroke, re-run the KWin
  activation script (`tg.setMaximize(...)`, `workspace.activeWindow = tg`) and check `active=true` in its output.
- Known-stable consecutive clicks may be batched into one terminal call (activate → click 1 → sleep 1 s →
  click 2 → screenshot) and verified with a single `vision_analyze` call; saves one 10–20 s vision round-trip.
  Only do this while the layout is unchanged from one you already verified. `vision_analyze` round-trips
  (10–20 s each) are the main cost of a run — keep them to ~3 per task.

### Entering text (clipboard paste)
- Never synthesize Cyrillic/Unicode keycodes through uinput. Put the text on the Wayland clipboard:
  `printf '%s' 'текст' | wl-copy` (wl-clipboard is installed), click the input field, send Ctrl+V with the uinput
  keyboard (`combo(KEY_LEFTCTRL=29, KEY_V=47)`), screenshot-verify the text sits in the field, then send Enter
  (`KEY_ENTER=28`). In Telegram Enter sends and clears the field.
- `wl-copy` overwrites the user's clipboard and an image/screenshot clipboard is **not** restorable via `wl-paste`
  text. If the old clipboard was non-text, say so in the final message.

### AT-SPI — not a usable route for Qt apps like Telegram
- Telegram registers on the AT-SPI bus (`/usr/bin/python3` has `gi` + Atspi 2.0), but the application node has
  0 children unless Qt accessibility was on at start-up. Setting `org.a11y.Status IsEnabled=true` on
  `org.a11y.Bus` makes Telegram display a blue "Telegram is working in Screen Reader mode" banner and still
  exposes no usable tree; re-enable only temporarily and always set `IsEnabled=false` afterwards, then confirm
  the banner is gone via screenshot. Use uinput + clipboard for such apps.

### Support files
- `scripts/uinput_ctl.py` — ctypes uinput mouse/keyboard (`UinputMouse.move_rel/click`, `UinputKeyboard.tap/combo`).
- `scripts/pos_and_click.py` — closed-loop pointer positioning from KWin cursorPos, optional click.
- `scripts/get_cursor.sh` — prints current logical pointer position.
- `scripts/kdraw.py` — `Painter` + `read_cursor()` with unique-tag cursor reads, `move_to`, `down/up/click`.
- `scripts/pen.py` — `Pen.stroke(pts)` closed-loop drag stroke along logical-pixel points.
Copy them into the scratch dir (they resolve `uinput_ctl` next to themselves; `get_cursor.sh` honours `KWIN_SCRATCH`).

## Part 3 — Drawing on a canvas app with the pointer (KolourPaint)

Task class: «нарисуй в открытой программе <…>» — the user watches the pointer move, so draw with real uinput
`BTN_LEFT` drags (never write the PNG directly). Scripts `scripts/kdraw.py` + `scripts/pen.py`: copy both next to
`uinput_ctl.py` into the scratch dir and run with `/usr/bin/python3`. Worked example, UI coordinates and helper
snippets: `references/kolourpaint-drawing.md`.

1. Map canvas → logical px from the FULLSCREEN screenshot only: find the biggest white row run (PIL, no numpy
   needed), take its bbox, derive scale = screenshot_w / logical_screen_w (here 1920 px ↔ 1422 logical = 1.35),
   then one 400×300 canvas px at 100 % zoom = 1 logical px and canvas origin = logical (80, 103.7). Never do
   coordinate math on `screenshot(window=…)` output — its pixel size differs from the desktop capture.
2. Learn the UI from the same screenshot instead of guessing: toolbox buttons are icon clusters (connected
   components of bright pixels) on a 2-column grid, the active tool is the cell whose background is lighter
   (≈60,63,65); palette swatches are flat solid-colour squares (scan a row for runs ≥15 px); the foreground square
   shows the current fg colour. KolourPaint toolbox, top-down: freeform/rect selection, ellipse-select/text,
   line/pencil, eraser/brush, bucket/colour-picker, colour-eraser/spray, rounded-rect/rect, polygon/ellipse,
   polyline/curve, zoom.
3. Clean canvas: `Ctrl+Z` undoes one stroke; to start over use `Ctrl+N` — it opens the new document in a NEW
   window, so switch every later `activate` target to its uuid from `list_windows`. Never use `Ctrl+A`+`Delete`:
   Ctrl+A flips the active tool to rectangular selection and the next «strokes» only draw blue/yellow
   marching-ant marquees that dirty the image.
4. Black outlines first with the brush (fg = palette black): shapes and details in one pass, points every 2–3 px,
   `Pen.stroke(pts, read_every=4..6)`; `p.click()` draws an ~8 px dot; at 100 % zoom the brush is ~8 canvas px
   thick. Close every shape by overlapping the loop by 4–6 points.
5. Colour fills with the bucket (Заливка): click the palette colour, click the bucket button, then click INSIDE
   each closed outline. Do those seed clicks with `Painter.move_to(x, y, tol=1.0)` + `click()` — the MCP `click`
   stops at ±4 px and misses small interiors. An 8-px brush outline with ≥4 px of interior fills cleanly (no
   anti-alias leak); circles of radius ≤ 10 px drawn with that brush have no usable hole — make any fillable puff
   radius ≥ 13 px.
6. Draw the face details after the fill with fg black again, then switch colours (tear, blush) by another palette
   click; re-click the brush button if you selected the bucket in between. A palette/tool click can be silently
   lost — after every palette click sample the fg square pixel ((150,940) screen: black (0,0,0), yellow
   (255,255,0), light-green (128,255,128), cyan (0,255,255)) and repeat the click if unchanged, otherwise the
   next strokes come out in the previous colour. Small solid details (cyan tear) are best drawn as 2–3 overlapping
   brush strokes of that colour, not an outline + bucket fill (an 8-px ring at that size leaves almost no hole).
7. Verify after each phase with PIL on a fresh screenshot: exact-colour counts and bboxes inside the canvas crop
   (yellow bbox must stay strictly inside the circle bbox) — cheaper and more reliable than a vision round-trip.
   Use `vision_analyze` on the canvas crop for the aesthetic check only, with a wide-and-short crop (see references).
   Move the pointer off the canvas before counting pixels: the brush draws a cursor preview dot that shows in
   screenshots but is not image content (Undo stays disabled while only the preview exists).
