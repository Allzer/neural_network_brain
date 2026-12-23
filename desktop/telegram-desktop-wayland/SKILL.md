---
name: telegram-desktop-wayland
description: "Telegram: Hermes bot by default; Desktop GUI for accounts"
version: 1.0.0
platforms: [linux]
metadata:
  hermes:
    tags: [telegram, kde, plasma, wayland, kwin, uinput, automation]
    category: desktop
---

# Telegram messaging: bot by default; Telegram Desktop automation on KDE Plasma Wayland

## DEFAULT PATH — send through the Hermes bot first
Unless the user **explicitly** names a recipient/chat to open or an account to send from
(or says «с моего аккаунта» / «через мой Telegram»), send via the gateway bot with `hermes send`.
Do NOT drive Telegram Desktop for a plain «напиши в телеграм».

```bash
hermes send --to telegram 'текст сообщения'      # home channel = «Денис» (908752273)
hermes send --list telegram                      # see configured targets (telegram:Денис [908752273])
hermes send --to telegram 'MEDIA:/abs/path.png'  # attachment
```

Facts (verified 23.12.2026):
- Credentials come from `~/.hermes/.env` (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USERS=908752273`,
  `TELEGRAM_HOME_CHANNEL=908752273`) — no running gateway, no GUI, no account switching, ~1 s, headless-safe.
- `telegram` (without id) = home channel = the user's DM with the bot («Денис», chat id 908752273).
- A bot can only write into chats it already knows (the user's DM, or a group it was added to).
  For any other person the bot cannot start a DM — then, and only then, fall back to Telegram Desktop
  and tell the user the message will come from their personal account.
- Exit codes: 0 ok, 1 delivery error, 2 usage error; `--json` for machine-readable result.

Use the Desktop procedures below when: the user names a chat/person to open, names an account
(e.g. «Denis Shapkarin»), asks for «Избранное»/Saved Messages, or the bot cannot reach the target.

## Telegram Desktop automation (explicit account / chat requests)

Use when you need to send a message in Telegram Desktop (any chat, Saved Messages / Избранное)
or switch between Telegram accounts on this machine.

## Environment (this machine)
- KDE Plasma 6 Wayland, `kwin 6.8.4`, no `wmctrl` / `xdotool` / `kdotool`.
- Telegram Desktop 7.5.4, binary `/home/denis/Telegram/Telegram`, pids via `pgrep -af Telegram`.
- Logical screen 1969×1108, screenshots physical 2560×1440 → **scale 1.3**; `logical = physical / 1.3`.
  KWin `workspace.cursorPos`, `frameGeometry` are logical; Spectacle images and vision crops are physical.
- `/dev/uinput` is writable by user `denis` (ACL) → synthetic mouse/keyboard works.
- Available: `qdbus-qt6`, `spectacle`, `wl-copy` / `wl-paste`, `/usr/bin/python3` (has gi/Atspi), `journalctl --user`.

## Hard-won facts (do not relearn)
1. **Telegram is a native Wayland Qt app.** `computer_use list_windows` / `capture(app='screen')` see only
   XWayland apps; AT-SPI gives `[application] 'Telegram'` with 0 children. Do **not** flip
   `org.a11y.Status IsEnabled=true` trying to fix it — Telegram switches to «Screen Reader mode» and shows a blue banner.
   Drive it by screenshots + synthetic input.
2. **Focus is stolen between tool calls** (the Hermes desktop window comes to front within seconds).
   Always re-activate Telegram **in the same terminal call** immediately before the click/keypress.
   Activating in one call and clicking in the next lands on Hermes.
3. **uinput**: use the legacy `uinput_user_dev` struct (1116-byte `write()`); the newer
   `uinput_setup` write returns `EINVAL` on this kernel. Ensure a ~0.6–0.8 s sleep after `UI_DEV_CREATE`.
4. **Cursor position** is read from KWin by a one-shot script that does
   `throw new Error('CURPOS ' + Math.round(workspace.cursorPos.x) + ',' + Math.round(workspace.cursorPos.y))`,
   then grep `CURPOS ` in `journalctl --user -b`. `print()` from KWin scripts is NOT logged; exceptions ARE.
5. **uinput relative mouse motion is non-linear** (pointer acceleration; observed gain ≈0.5–1.8 logical px per
   unit depending on speed). Position with a **closed loop**: read cursor → move with adaptive gain → re-read.
   Converges to ±4 logical px in ~5 iterations. Relative moves clamp at screen edges.
6. **KWin scripting** (`org.kde.KWin`): `loadScript(path, pluginName)` on `/Scripting` + `start()`,
   then `unloadScript(pluginName)`. Do not rely on `/Scripting/Script<id>` paths. Re-activate with
   `workspace.activeWindow = win` (not `win.activate()`); maximize with `win.setMaximize(true, true)`
   (`win.maximizeMode == 3`). Find Telegram by `resourceClass` containing `telegram` (it is
   `org.telegram.desktop._…`), or `pid` 17838-ish.
7. **Typing**: never emulate Cyrillic keycodes. `printf 'текст' | wl-copy`, click the message input,
   send **Ctrl+V** via uinput keyboard (KEY_LEFTCTRL=29, KEY_V=47), screenshot-verify the text in the field,
   then **Enter** (KEY_ENTER=28) via uinput keyboard. Note: this overwrites the user's clipboard
   (save it first with `wl-paste --type <t> > file` if you want to restore it; `wl-paste` default fails on non-text).
8. **Screenshots**: `spectacle -b -n -f -o /abs/path.png` → 2560×1440 PNG. Inspect with `vision_analyze`;
   pass `region=[x1,y1,x2,y2]` in **physical** px to get precise centered coordinates back.
9. Menu/animation timing: sleep ≈1 s after a click before screenshotting.

## Procedures

### 0. Helper files (put in `/home/denis/.hermes/cache/scratch/`)

`uinput_ctl.py`:
```python
#!/usr/bin/env python3
import ctypes, os, struct, time
libc = ctypes.CDLL("libc.so.6", use_errno=True)
UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_RELBIT = 0x40045564, 0x40045565, 0x40045566
UI_DEV_CREATE, UI_DEV_DESTROY = 0x5501, 0x5502
EV_SYN, EV_KEY, EV_REL = 0, 1, 2
REL_X, REL_Y, REL_WHEEL = 0, 1, 8
BTN_LEFT, BTN_RIGHT, BTN_MIDDLE = 272, 273, 274
KEY_LEFTCTRL, KEY_LEFTSHIFT, KEY_ENTER, KEY_ESC, KEY_V, KEY_A = 29, 42, 28, 1, 47, 30

def _ioctl(fd, req, arg):
    if libc.ioctl(fd, ctypes.c_ulong(req), ctypes.c_long(arg)) < 0:
        e = ctypes.get_errno(); raise OSError(e, os.strerror(e))

class UinputDevice:
    def __init__(self, name, vendor, product):
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        self.name, self.vendor, self.product, self.created = name, vendor, product, False
        _ioctl(self.fd, UI_SET_EVBIT, EV_SYN)
    def _create(self):
        nm = self.name.encode()[:79].ljust(80, b"\0")
        dev = nm + struct.pack("<HHHH", 3, self.vendor, self.product, 1) + struct.pack("<I", 0) + b"\0" * (64 * 4 * 4)
        os.write(self.fd, dev)            # legacy uinput_user_dev: uinput_setup gives EINVAL here
        _ioctl(self.fd, UI_DEV_CREATE, 0)
        self.created = True; time.sleep(0.6)
    def emit(self, t, c, v):
        now = time.time(); sec = int(now); us = int((now - sec) * 1e6)
        os.write(self.fd, struct.pack("llHHi", sec, us, t, c, v))
    def syn(self): self.emit(EV_SYN, 0, 0)
    def close(self):
        try:
            if self.created: _ioctl(self.fd, UI_DEV_DESTROY, 0)
        finally: os.close(self.fd)

class UinputMouse(UinputDevice):
    def __init__(self):
        super().__init__("hermes-virtual-mouse", 0x1234, 2)
        _ioctl(self.fd, UI_SET_EVBIT, EV_KEY); _ioctl(self.fd, UI_SET_EVBIT, EV_REL)
        for k in (BTN_LEFT, BTN_RIGHT, BTN_MIDDLE): _ioctl(self.fd, UI_SET_KEYBIT, k)
        for r in (REL_X, REL_Y, REL_WHEEL): _ioctl(self.fd, UI_SET_RELBIT, r)
        self._create()
    def move_rel(self, dx, dy, step=20, delay=0.01):
        rx, ry = int(dx), int(dy)
        while rx or ry:
            sx = max(-step, min(step, rx)); sy = max(-step, min(step, ry))
            if sx: self.emit(EV_REL, REL_X, sx); rx -= sx
            if sy: self.emit(EV_REL, REL_Y, sy); ry -= sy
            self.syn(); time.sleep(delay)
    def click(self, button=BTN_LEFT, hold=0.05):
        self.emit(EV_KEY, button, 1); self.syn(); time.sleep(hold)
        self.emit(EV_KEY, button, 0); self.syn(); time.sleep(0.05)

class UinputKeyboard(UinputDevice):
    def __init__(self):
        super().__init__("hermes-virtual-keyboard", 0x1234, 1)
        _ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
        for code in range(1, 250): _ioctl(self.fd, UI_SET_KEYBIT, code)
        self._create()
    def key_down(self, c): self.emit(EV_KEY, c, 1); self.syn(); time.sleep(0.03)
    def key_up(self, c): self.emit(EV_KEY, c, 0); self.syn(); time.sleep(0.03)
    def tap(self, c, hold=0.05): self.emit(EV_KEY, c, 1); self.syn(); time.sleep(hold); self.emit(EV_KEY, c, 0); self.syn(); time.sleep(0.05)
    def combo(self, *cs):
        for c in cs: self.key_down(c)
        for c in reversed(cs): self.key_up(c)
        time.sleep(0.05)
```

`get_cursor.sh` (prints `x y` logical):
```bash
#!/bin/bash
D=/home/denis/.hermes/cache/scratch/kwin-tg
cat > "$D/cur.js" <<'EOF'
throw new Error('CURPOS ' + Math.round(workspace.cursorPos.x) + ',' + Math.round(workspace.cursorPos.y));
EOF
qdbus-qt6 org.kde.KWin /Scripting org.kde.kwin.Scripting.loadScript "$D/cur.js" cur_read >/dev/null 2>&1
qdbus-qt6 org.kde.KWin /Scripting org.kde.kwin.Scripting.start >/dev/null 2>&1
sleep 0.25   # KWin runs the script almost instantly: 0.25 s is enough (read ≈0.3 s vs 1.26 s with sleep 1.2)
line=$(journalctl --user -b --no-pager -n 8 2>/dev/null | grep -F 'CURPOS ' | tail -1)
qdbus-qt6 org.kde.KWin /Scripting org.kde.kwin.Scripting.unloadScript cur_read >/dev/null 2>&1
echo "$line" | sed -E 's/.*CURPOS ([0-9]+),([0-9]+).*/\1 \2/'
```

`act.js` (activate + maximize Telegram):
```javascript
const wins = workspace.windowList();
let tg = null;
for (const w of wins) { if (String(w.resourceClass || '').toLowerCase().indexOf('telegram') !== -1) tg = w; }
if (!tg) throw new Error('ACT not found');
if (tg.minimized) tg.minimized = false;
tg.setMaximize(true, true);
workspace.activeWindow = tg;
throw new Error('ACT ok mode=' + tg.maximizeMode + ' active=' + (workspace.activeWindow === tg));
```

`pos_and_click.py` (logical target; closed-loop move, optional `click`):
```python
#!/usr/bin/env python3
import subprocess, sys, time
sys.path.insert(0, "/home/denis/.hermes/cache/scratch")
from uinput_ctl import UinputMouse, BTN_LEFT
def cur():
    return tuple(int(v) for v in subprocess.check_output(["/home/denis/.hermes/cache/scratch/get_cursor.sh"], text=True).split())
def main():
    tx, ty = int(sys.argv[1]), int(sys.argv[2]); do_click = len(sys.argv) > 3 and sys.argv[3] == "click"; tol = 4; gx = gy = 1.3
    m = UinputMouse(); time.sleep(0.8)
    try:
        for i in range(14):
            cx, cy = cur(); ex, ey = tx - cx, ty - cy
            if abs(ex) <= tol and abs(ey) <= tol: break
            ux = max(-400, min(400, int(round(ex / gx)))) if abs(ex) > tol else 0
            uy = max(-400, min(400, int(round(ey / gy)))) if abs(ey) > tol else 0
            if ux == 0 and uy == 0:
                ux = 1 if ex > 0 else (-1 if ex < 0 else 0); uy = 1 if ey > 0 else (-1 if ey < 0 else 0)
            m.move_rel(ux, uy); time.sleep(0.30)
            nx, ny = cur()
            if ux and abs(nx - cx) > 2: gx = max(0.2, min(4.0, 0.5 * gx + 0.5 * (nx - cx) / ux))
            if uy and abs(ny - cy) > 2: gy = max(0.2, min(4.0, 0.5 * gy + 0.5 * (ny - cy) / uy))
        if do_click: m.click(BTN_LEFT); time.sleep(0.2)
    finally: m.close()
if __name__ == "__main__": main()
```

### 1. Activate Telegram (start of every click/keypress call)
```bash
cd /home/denis/.hermes/cache/scratch/kwin-tg
qdbus-qt6 org.kde.KWin /Scripting org.kde.kwin.Scripting.loadScript "$PWD/act.js" tg_act >/dev/null 2>&1
qdbus-qt6 org.kde.KWin /Scripting org.kde.kwin.Scripting.start >/dev/null 2>&1
sleep 1.0
qdbus-qt6 org.kde.KWin /Scripting org.kde.kwin.Scripting.unloadScript tg_act >/dev/null 2>&1
```
Then immediately in the same call: click / paste / Enter, then `spectacle -b -n -f -o shot.png` and check with `vision_analyze`.

### 2. Read state
`spectacle -b -n -f -o shot.png` → vision_analyze (ask: which chat/header, chat list, input placeholder, last message).

### 3. Switch Telegram account
1. Main menu (hamburger: three bars + dot) top-left at physical ≈ (56, 72) → **logical (43, 55)**. Click it.
   `pos_and_click.py 43 55 click`, screenshot.
2. The sidebar shows the current account (avatar + name + `Set Emoji Status`) and the account list
   (observed rows at physical x≈180, y≈230 / 290 / 350 / 410 = Денис / Денис Шапкарин / Denis Shapkarin / Add Account;
   there can be several look-alike accounts — pick the exact name the user asked for).
   Click the target row (logical = physical / 1.3), e.g. `pos_and_click.py 138 269 click`.
3. Verify: chat list changes; re-open hamburger and check that the name at the top and the avatar with
   blue outline match the new account (DS avatar = «Denis Shapkarin»). Close the menu with `KEY_ESC`
   (uinput keyboard tap) — or it closes after clicking elsewhere.
4. Remember to re-activate before every next action (the menu click already did that).

### 4. Open a chat
- By list row: find the row with `vision_analyze` crop (left column x≈100–480 physical), click its center
  (row height ≈ 90 physical px, e.g. row center physical (290, 305) → logical (223, 235)); screenshot-verify header.
- Or via search: click the `Search` field at the top of the chat list, `wl-copy` the name, Ctrl+V, click the result.
- Verify header + chat content match the requested person, not a namesake.

### 5. Send a message
```bash
printf 'ТЕКСТ' | wl-copy                       # text to clipboard
# in one call: activate (step 1) → pos_and_click.py <logical_x> <logical_y> click (message input)
# then: python3 -c uinput Ctrl+V → spectacle → vision_analyze field contains the exact text
# then: activate again → uinput tap KEY_ENTER → spectacle → vision_analyze bubble appeared
```
- Message input field: bottom of the chat area. Its width depends on the right-hand panel (emoji/sticker sidebar
  open vs closed), so re-measure from the fresh screenshot instead of trusting a fixed pixel: observed centres were
  physical (1460,1360) → logical (1123,1046), physical (1345,1360) → logical (1035,1046), and
  physical (1275,1362) → logical (981,1048). Click anywhere inside the field's text area (left of the emoji/mic buttons).
- Chat list is sorted by recency: after you send a message, that chat moves to the top on the next account/screen,
  so row y-coordinates shift — always locate the target row from a fresh screenshot before clicking.
- If the target account is already active, do not open the menu: verify via chat list contents / `DS` avatar next to
  outgoing bubbles first. A successful switch is confirmed by a completely different chat list plus `DS` avatar.
- After Enter: input becomes empty; bubble shows text + time + ✓ (sent) or ✓✓ (delivered/read).
  One checkmark means sent, not yet read — report that honestly.

### 6. Verification checklist (always)
- The right chat header (exact name), the right account (DS avatar on outgoing bubbles / menu),
  message text identical to what was asked (case included), time and checkmark count, input cleared.

### 7. Speed budget and batching (measured)
- Cost per piece: cursor read ≈0.3 s; one `pos_and_click.py` click 5.3–7.5 s; `spectacle` ~1 s;
  one `vision_analyze` round-trip 10–20 s (dominant); model turns between tool calls 5–10 s each.
- Keep vision calls to ~3 per run: after the account switch (also yields the next row's coordinates),
  after pasting text before Enter, and after Enter (bubble + time + checkmark + empty input). Crop small
  regions and ask one combined question per call instead of chaining several vision calls.
- Batch known-stable consecutive clicks into one terminal call and verify afterwards with one vision call:
  activate → `pos_and_click.py 43 55 click` (hamburger) → `sleep 1` → `pos_and_click.py 141 272 click`
  (account row) → `sleep 1.2` → screenshot. Saves a vision round-trip (~15 s); only safe after the menu
  layout has been verified for the current resolution/session — otherwise screenshot between clicks.
- Reference timing: a full "switch account → open chat → send message" run with 5 vision checks took ≈3 min
  wall clock; automation itself (activation, 4 clicks, screenshots, paste, Enter) is ≈50–60 s, the rest is
  vision calls and model turns. Cut vision checks before optimising clicks further.

## Orchestrator: one-call send (all optimizations, verified 20 s machine time)
`scripts/tg_fast.py` runs the whole pipeline inside ONE terminal call: activate → classify state by PIL →
switch account if needed → open chat if needed → click input → wl-copy + Ctrl+V → local checks → Enter → checks.
It creates one `UinputMouse` + one `UinputKeyboard` per run (persistent), caches cursor gain in
`~/.hermes/cache/scratch/gain.json`, uses short sleeps (activate 0.35 s, settle 0.12 s), and prints
`[  x.xxs] step` timing lines. Usage:
`timeout 150 /usr/bin/python3 ~/.hermes/cache/scratch/tg_fast.py 'текст сообщения'`
(templates `shot29/30/31/33.png` from scratch/kwin-tg must exist; exit codes: 0 ok, 2 unknown state, 3 switch failed, 4 chat failed, 5 input failed, 6 send failed).

State machine (local checks): account1 if LEFT diff vs shot29 < 10; account2 if LEFT diff vs shot30/33 < 10;
chat «Денис» open if blue fraction > 0.02 **and** HEADER=(420,10,900,100) diff vs shot33 < 3;
input filled if INPUT diff vs shot31 > 0.5; sent if INPUT diff < 0.3 and blue fraction grew.
First successful optimized run (account1 → switched → chat → message): 20.0 s total machine time
(vs 1:55 with manual call-by-call PIL checks, 4:20 original). Then ONE final vision call on `f5.png`
to confirm header/text/time/checkmark (and report single checkmark as sent-not-read).

Notes: KWin ScreenShot2 `CaptureWorkspace` over D-Bus was attempted and abandoned (PyGObject fd-list handling);
Spectacle stays (~1 s per shot). Gain cache after run: gx/gy ≈ 1.0–1.8 depending on speed; starting guess 1.4 works.

## Speed: local PIL checks instead of vision (verified ~2x faster)
Intermediate verification does NOT need `vision_analyze` — use Pillow (`/usr/bin/python3`, PIL is installed)
and keep exactly ONE final vision call (header + message text + time + checkmark).

`fast_check.py` in scratch (templates: `shot29` = account 1 active; `shot30` = account 2, no chat open;
`shot31` = chat open, empty input; `shot33` = account 2 chat open, header reference):
```python
#!/usr/bin/env python3
import sys
from PIL import Image, ImageChops, ImageStat
D = "/home/denis/.hermes/cache/scratch/kwin-tg/"
T = {"acc2": D + "shot30.png", "empty": D + "shot31.png"}
LEFT, CHAT, INPUT = (0, 0, 400, 600), (450, 850, 1600, 1340), (480, 1325, 1600, 1405)
def load(p): return Image.open(p).convert("RGB")
def mad(a, b, box):
    st = ImageStat.Stat(ImageChops.difference(a.crop(box), b.crop(box)))
    return sum(st.mean) / 3.0
def blue_frac(im, box):
    c = im.crop(box); small = c.resize((c.width // 4, c.height // 4)); px = list(small.getdata())
    return sum(1 for r, g, b in px if b > 110 and b - r > 25 and b - g > 10) / len(px)
def main():
    mode, path = sys.argv[1], sys.argv[2]; im = load(path)
    if mode == "acc2":        d = mad(load(T["acc2"]), im, LEFT);  print(d, "PASS" if d < 12 else "FAIL")
    elif mode == "chat":      f = blue_frac(im, CHAT);             print(f, "PASS" if f > 0.02 else "FAIL")
    elif mode == "input_text":  d = mad(load(T["empty"]), im, INPUT); print(d, "PASS" if d > 0.5 else "FAIL")
    elif mode == "input_empty": d = mad(load(T["empty"]), im, INPUT); print(d, "PASS" if d < 0.3 else "FAIL")
if __name__ == "__main__": main()
```
Calibrated values on 2560x1440 dark theme: account1 vs account2 LEFT diff 21.1, account2 no-chat vs chat-open 6.2,
after-send 0.06; blue fraction 0.00 (no chat) / 0.07–0.10 (chat open) / 0.13 (after new bubble);
INPUT diff empty-vs-text 2.26, empty-after-send 0.0. If theme/layout/window size changes, re-calibrate
(or fall back to one vision call when a check FAILs).

One-vision-call workflow (verified 09:56:16 -> 09:57:54 = 98 s + final vision ≈ 2 min total):
1. activate → click hamburger (43,55) → click account row (141,272) → screenshot → `fast_check.py acc2 shot.png`
   (if FAIL → vision check / re-measure).
2. activate → click chat row (logical from previous measure) → screenshot → `fast_check.py chat shot.png`.
3. `wl-copy` text → activate → click input field → Ctrl+V → screenshot → `fast_check.py input_text shot.png`.
4. activate → Enter → screenshot → `fast_check.py input_empty shot.png` + `chat` (blue fraction rises).
5. ONE `vision_analyze` on the final screenshot: chat header, message text, time, checkmarks, input placeholder.

## Pitfalls
- `hermes send --to telegram` fails with «No home channel set for telegram…» when the active profile's
  `.env` lacks `TELEGRAM_HOME_CHANNEL`: fix with `hermes config set TELEGRAM_HOME_CHANNEL <chat_id>`
  (writes it into that profile's `.env`); verify with `hermes send --to telegram '<test>' --json`.
  `hermes send --list telegram` can still print «(no channels discovered yet)» (channel directory) even
  when sending by home channel works — do not treat that line as a failure.
- `tg_fast.py` can exit 6 «INPUT NOT CLEARED» while the message actually WAS sent: the post-Enter screenshot sometimes catches a transient KDE window-switcher/overview (Firefox thumbnails), which breaks the PIL template diff. Before resending, take a fresh `spectacle -f` shot and confirm in the open chat that the bubble with link preview and ✓✓ appeared and the input is empty — never resend blindly.
- Clicking without re-activation hits Hermes window instead (observed: `ls`-time gaps).
- `wl-paste` without `--list-types` fails on non-text clipboard data; `wl-copy` destroys the previous clipboard.
- If `spectacle` leaves no output file, retry it once and confirm the file exists before calling `vision_analyze`.
- Do not change a11y settings; the Screen Reader banner shifts the whole chat list down (~53 physical px).
- `pos_and_click.py` costs 5.3–7.5 s per click with the 0.25 s cursor read (it was 12–15 s with `sleep 1.2`);
  use `timeout 60` (or 150 while debugging).
- Coordinates above are for the maximized window on 2560×1440 (logical 1969×1108). If layout changed, measure again.
