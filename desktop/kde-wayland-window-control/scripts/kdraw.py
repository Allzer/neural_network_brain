#!/usr/bin/env python3
"""Closed-loop uinput mouse helper for KDE Wayland (pairs with uinput_ctl.py).

Cursor position is read back from KWin via a one-shot KWin script (throw -> journal);
mouse motion and buttons are injected through /dev/uinput. Run with /usr/bin/python3.

Key rule: every cursor read embeds a fresh uuid tag in the thrown message, because
journalctl also returns lines of earlier runs and a reused tag would return a stale
position (closed-loop control then thrashes and a drag can grab a window title bar).
"""
import math
import os
import re
import subprocess
import sys
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # uinput_ctl.py sits next to this file in the skill / scratch dir
from uinput_ctl import UinputMouse, BTN_LEFT  # noqa: E402

SCRATCH = "/home/denis/.hermes/profiles/glupi/cache/scratch/kwin-draw"
os.makedirs(SCRATCH, exist_ok=True)
_IF = "org.kde.kwin.Scripting."          # member must be ONE dotted argv for qdbus
_QDBUS = ["qdbus-qt6", "org.kde.KWin", "/Scripting"]
_uid = [0]


def read_cursor(sleep=0.09):
    """Read pointer position (logical px, float). Unique tag per call -> no stale journal parses."""
    _uid[0] += 1
    tag = "k%06d%s" % (_uid[0] % 1000000, uuid.uuid4().hex[:6])
    js = os.path.join(SCRATCH, "cur_%s.js" % tag)
    with open(js, "w") as f:
        f.write("throw new Error('CURPOS%s ' + workspace.cursorPos.x.toFixed(1) + ',' + "
                "workspace.cursorPos.y.toFixed(1));\n" % tag)
    pname = "cur_%s" % tag
    subprocess.run(_QDBUS + [_IF + "loadScript", js, pname], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(_QDBUS + [_IF + "start"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rx = re.compile(r"CURPOS%s ([\d.]+),([\d.]+)" % tag)
    for attempt in range(6):
        time.sleep(sleep if attempt == 0 else 0.06)
        out = subprocess.run(["journalctl", "--user", "-b", "--no-pager", "-n", "60", "-o", "cat"],
                             capture_output=True, text=True).stdout
        m = rx.search(out)
        if m:
            subprocess.run(_QDBUS + [_IF + "unloadScript", pname], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                os.unlink(js)
            except OSError:
                pass
            return float(m.group(1)), float(m.group(2))
    subprocess.run(_QDBUS + [_IF + "unloadScript", pname], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    raise RuntimeError("cursor read failed for tag " + tag)


class Painter:
    def __init__(self):
        self.m = UinputMouse()
        time.sleep(0.8)
        self.x, self.y = read_cursor()
        self.gx = 1.85          # logical px per uinput unit for ~6-10 unit steps (~4 ms apart)
        self.gy = 1.85
        self.button_down = False

    def _raw_move(self, ux, uy, step=10, delay=0.005):
        ux = int(round(ux)); uy = int(round(uy))
        while ux or uy:
            sx = max(-step, min(step, ux)); sy = max(-step, min(step, uy))
            if sx:
                self.m.emit(2, 0, sx); ux -= sx
            if sy:
                self.m.emit(2, 1, sy); uy -= sy
            self.m.syn()
            time.sleep(delay)

    def down(self):
        self.m.emit(1, BTN_LEFT, 1); self.m.syn(); time.sleep(0.06)
        self.button_down = True

    def up(self):
        self.m.emit(1, BTN_LEFT, 0); self.m.syn(); time.sleep(0.06)
        self.button_down = False

    def click(self):
        self.m.click(BTN_LEFT)

    def _correct(self, tx, ty, tol, tries=3):
        for _ in range(tries):
            ex = tx - self.x; ey = ty - self.y
            if abs(ex) <= tol and abs(ey) <= tol:
                return
            g = min(self.gx, 1.1)           # tiny moves have a much lower gain
            ux = int(round(ex / g)) if abs(ex) > tol else 0
            uy = int(round(ey / g)) if abs(ey) > tol else 0
            if ux == 0 and abs(ex) > tol:
                ux = 1 if ex > 0 else -1
            if uy == 0 and abs(ey) > tol:
                uy = 1 if ey > 0 else -1
            ux = max(-40, min(40, ux)); uy = max(-40, min(40, uy))
            px, py = self.x, self.y
            self._raw_move(ux, uy, step=6, delay=0.005)
            time.sleep(0.06)
            nx, ny = read_cursor()
            if ux and abs(ux) >= 3:
                dx = nx - px
                if abs(dx) > 0.2:
                    self.gx = max(0.3, min(3.0, 0.6 * self.gx + 0.4 * dx / ux))
                else:
                    self.gx = max(0.3, self.gx * 0.8)
            if uy and abs(uy) >= 3:
                dy = ny - py
                if abs(dy) > 0.2:
                    self.gy = max(0.3, min(3.0, 0.6 * self.gy + 0.4 * dy / uy))
                else:
                    self.gy = max(0.3, self.gy * 0.8)
            self.x, self.y = nx, ny

    def move_to(self, tx, ty, tol=1.2, max_iter=10):
        """Closed-loop absolute move (no button). Use tol=1.0 before seeding a bucket fill."""
        for _ in range(max_iter):
            ex = tx - self.x; ey = ty - self.y
            if abs(ex) <= tol and abs(ey) <= tol:
                return self.x, self.y
            ux = max(-90.0, min(90.0, ex / self.gx if abs(ex) > tol else 0.0))
            uy = max(-90.0, min(90.0, ey / self.gy if abs(ey) > tol else 0.0))
            px, py = self.x, self.y
            self._raw_move(ux, uy, step=10, delay=0.005)
            time.sleep(0.07)
            nx, ny = read_cursor()
            if abs(ux) >= 6:
                dx = nx - px
                self.gx = max(0.3, min(3.0, 0.5 * self.gx + 0.5 * dx / ux)) if abs(dx) > 0.2 else max(0.3, self.gx * 0.75)
            if abs(uy) >= 6:
                dy = ny - py
                self.gy = max(0.3, min(3.0, 0.5 * self.gy + 0.5 * dy / uy)) if abs(dy) > 0.2 else max(0.3, self.gy * 0.75)
            self.x, self.y = nx, ny
        self._correct(tx, ty, tol)
        return self.x, self.y

    def path(self, pts, read_every_px=14.0, tol=1.6):
        """Best-effort drag path (Pen.stroke in pen.py is the tuned version for drawing)."""
        acc = 0.0
        cmd_x = cmd_y = 0.0
        start_x, start_y = self.x, self.y
        for i, (tx, ty) in enumerate(pts):
            dx = tx - self.x; dy = ty - self.y
            acc += math.hypot(dx, dy)
            ux, uy = dx / self.gx, dy / self.gy
            self._raw_move(ux, uy, step=9, delay=0.004)
            cmd_x += ux; cmd_y += uy
            self.x, self.y = tx, ty
            if acc >= read_every_px or i == len(pts) - 1:
                time.sleep(0.05)
                nx, ny = read_cursor()
                if abs(cmd_x) >= 5 and abs(nx - start_x) > 0.2:
                    self.gx = max(0.4, min(3.0, 0.75 * self.gx + 0.25 * (nx - start_x) / cmd_x))
                if abs(cmd_y) >= 5 and abs(ny - start_y) > 0.2:
                    self.gy = max(0.4, min(3.0, 0.75 * self.gy + 0.25 * (ny - start_y) / cmd_y))
                self.x, self.y = nx, ny
                if max(abs(tx - nx), abs(ty - ny)) > tol:
                    self._correct(tx, ty, tol, tries=2)
                acc = 0.0; cmd_x = cmd_y = 0.0
                start_x, start_y = self.x, self.y

    def close(self):
        try:
            if self.button_down:
                self.up()
        except Exception:
            pass
        self.m.close()
