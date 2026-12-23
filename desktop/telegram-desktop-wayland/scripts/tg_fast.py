#!/usr/bin/env python3
"""One-shot Telegram send orchestrator: activate -> (switch account) -> open chat -> paste -> send,
with local PIL checks between steps. Single call, persistent uinput devices, gain cache."""
import json
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

SCRATCH = Path("/home/denis/.hermes/cache/scratch")
sys.path.insert(0, str(SCRATCH))
from uinput_ctl import UinputMouse, UinputKeyboard, BTN_LEFT, KEY_LEFTCTRL, KEY_V, KEY_ENTER

D = SCRATCH / "kwin-tg"
GAIN = SCRATCH / "gain.json"
LEFT = (0, 0, 400, 600)
CHAT = (450, 850, 1600, 1340)
INPUT = (480, 1325, 1600, 1405)
HEADER = (420, 10, 900, 100)
T29, T30, T31, T33 = D / "shot29.png", D / "shot30.png", D / "shot31.png", D / "shot33.png"
CURJS = D / "cur.js"
CURJS.write_text("throw new Error('CURPOS ' + Math.round(workspace.cursorPos.x) + ',' + Math.round(workspace.cursorPos.y));\n")

T0 = time.time()


def p(msg):
    print("[%5.2fs] %s" % (time.time() - T0, msg), flush=True)


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def activate():
    run(["qdbus-qt6", "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.loadScript", str(D / "act.js"), "tg_act"])
    run(["qdbus-qt6", "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.start"])
    time.sleep(0.35)
    run(["qdbus-qt6", "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.unloadScript", "tg_act"])


def curpos():
    run(["qdbus-qt6", "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.loadScript", str(CURJS), "cur_read"])
    run(["qdbus-qt6", "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.start"])
    time.sleep(0.25)
    j = run(["journalctl", "--user", "-b", "--no-pager", "-n", "8"])
    run(["qdbus-qt6", "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.unloadScript", "cur_read"])
    for line in reversed(j.stdout.splitlines()):
        if "CURPOS " in line:
            xy = line.split("CURPOS ")[-1].split()[0].split(",")
            return int(xy[0]), int(xy[1])
    raise RuntimeError("no cursor pos in journal")


def shot(name):
    r = run(["timeout", "20", "spectacle", "-b", "-n", "-f", "-o", str(D / name)])
    return Image.open(D / name).convert("RGB")


def load(n):
    return Image.open(D / n).convert("RGB")


def mad(a, b, box):
    st = ImageStat.Stat(ImageChops.difference(a.crop(box), b.crop(box)))
    return sum(st.mean) / 3.0


def blue_frac(im, box=CHAT):
    c = im.crop(box)
    small = c.resize((c.width // 4, c.height // 4))
    px = list(small.getdata())
    return sum(1 for r, g, b in px if b > 110 and b - r > 25 and b - g > 10) / len(px)


try:
    g = json.loads(GAIN.read_text()) if GAIN.exists() else {"gx": 1.4, "gy": 1.4}
    gx, gy = float(g.get("gx", 1.4)), float(g.get("gy", 1.4))
except Exception:
    gx = gy = 1.4


def place(mouse, tx, ty, tol=4, maxit=8):
    global gx, gy
    cx, cy = curpos()
    for i in range(maxit):
        ex, ey = tx - cx, ty - cy
        if abs(ex) <= tol and abs(ey) <= tol:
            break
        ux = int(round(ex / gx)) if abs(ex) > tol else 0
        uy = int(round(ey / gy)) if abs(ey) > tol else 0
        if ux == 0 and uy == 0 and (ex or ey):
            ux = 1 if ex > 0 else (-1 if ex < 0 else 0)
            uy = 1 if ey > 0 else (-1 if ey < 0 else 0)
        ux = max(-500, min(500, ux))
        uy = max(-500, min(500, uy))
        mouse.move_rel(ux, uy, step=40, delay=0.005)
        time.sleep(0.12)
        nx, ny = curpos()
        if ux and abs(nx - cx) > 2:
            gx = max(0.3, min(3.0, 0.5 * gx + 0.5 * (nx - cx) / ux))
        if uy and abs(ny - cy) > 2:
            gy = max(0.3, min(3.0, 0.5 * gy + 0.5 * (ny - cy) / uy))
        cx, cy = nx, ny
    GAIN.write_text(json.dumps({"gx": round(gx, 3), "gy": round(gy, 3)}))
    ok = abs(tx - cx) <= 6 and abs(ty - cy) <= 6
    p(f"placed ({cx},{cy}) target ({tx},{ty}) gain=({gx:.2f},{gy:.2f}) ok={ok}")
    return ok


def main():
    text = sys.argv[1]
    activate()
    p("activated")
    im = shot("f1.png")
    p("shot f1")
    d33, d30, d29 = mad(load(T33), im, LEFT), mad(load(T30), im, LEFT), mad(load(T29), im, LEFT)
    bl0, hdr = blue_frac(im), mad(load(T33), im, HEADER)
    p(f"state: LEFT diffs acc2_chat={d33:.2f} acc2_nochat={d30:.2f} acc1={d29:.2f} | blue={bl0:.4f} hdr={hdr:.2f}")

    if d33 < 10 or d30 < 10:
        acc2 = True
    elif d29 < 10:
        acc2 = False
    else:
        p("UNKNOWN STATE"); return 2

    mouse = UinputMouse()
    time.sleep(0.4)
    try:
        if not acc2:
            p("switch account -> Denis Shapkarin")
            activate()
            if not place(mouse, 43, 55):
                return 3
            mouse.click(BTN_LEFT); time.sleep(0.55)
            if not place(mouse, 141, 272):
                return 3
            mouse.click(BTN_LEFT); time.sleep(0.9)
            im = shot("f2.png")
            d2 = min(mad(load(T30), im, LEFT), mad(load(T33), im, LEFT))
            p(f"after switch: diff={d2:.2f}")
            if d2 > 10:
                p("ACCOUNT SWITCH CHECK FAILED"); return 3
            bl0, hdr = blue_frac(im), mad(load(T33), im, HEADER)
            p(f"post-switch: blue={bl0:.4f} hdr={hdr:.2f}")

        if not (bl0 > 0.02 and hdr < 3):
            p("open chat 'Денис'")
            activate()
            if not place(mouse, 153, 167):
                return 4
            mouse.click(BTN_LEFT); time.sleep(0.8)
            im = shot("f3.png")
            bl0, hdr = blue_frac(im), mad(load(T33), im, HEADER)
            p(f"after chat click: blue={bl0:.4f} hdr={hdr:.2f}")
            if not (bl0 > 0.02 and hdr < 3):
                p("CHAT CHECK FAILED"); return 4

        p("click input + paste")
        activate()
        if not place(mouse, 969, 1037):
            return 5
        mouse.click(BTN_LEFT); time.sleep(0.2)
        kb = UinputKeyboard()
        time.sleep(0.25)
        try:
            subprocess.run(["wl-copy"], input=text.encode(), timeout=5)
            time.sleep(0.15)
            kb.combo(KEY_LEFTCTRL, KEY_V)
            time.sleep(0.25)
            im = shot("f4.png")
            din = mad(load(T31), im, INPUT)
            p(f"input_text diff={din:.2f}")
            if din <= 0.5:
                p("INPUT TEXT CHECK FAILED"); return 5

            activate()
            kb.tap(KEY_ENTER); time.sleep(0.8)
            im = shot("f5.png")
            de, bl1 = mad(load(T31), im, INPUT), blue_frac(im)
            p(f"after enter: input_empty diff={de:.2f} blue={bl1:.4f}")
            if de >= 0.3:
                p("INPUT NOT CLEARED"); return 6
            if bl1 <= bl0:
                p("BLUE DID NOT GROW"); return 6
            p(f"OK message sent, total {time.time() - T0:.1f}s")
            return 0
        finally:
            kb.close()
    finally:
        mouse.close()


if __name__ == "__main__":
    sys.exit(main())
