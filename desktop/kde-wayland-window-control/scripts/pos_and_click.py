#!/usr/bin/env python3
"""Move the Wayland pointer to logical (x, y) using uinput + KWin cursorPos feedback, then click.

Usage: pos_and_click.py <logical_x> <logical_y> [click]
Run with /usr/bin/python3. Needs uinput_ctl.py and get_cursor.sh next to this file.
Screen px (Spectacle 2560x1440) -> logical: divide by scale (1.3 here).
"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from uinput_ctl import UinputMouse, BTN_LEFT


def cur():
    out = subprocess.check_output([os.path.join(HERE, "get_cursor.sh")], text=True).strip()
    parts = out.split()
    return int(parts[0]), int(parts[1])


def main():
    tx, ty = int(sys.argv[1]), int(sys.argv[2])
    do_click = (len(sys.argv) > 3 and sys.argv[3] == "click")
    tol = 4
    gx = gy = 1.3
    m = UinputMouse()
    time.sleep(0.8)
    try:
        for i in range(14):
            cx, cy = cur()
            ex, ey = tx - cx, ty - cy
            print(f"iter {i}: cursor=({cx},{cy}) err=({ex},{ey}) gain=({gx:.2f},{gy:.2f})")
            if abs(ex) <= tol and abs(ey) <= tol:
                break
            ux = int(round(ex / gx)) if abs(ex) > tol else 0
            uy = int(round(ey / gy)) if abs(ey) > tol else 0
            ux = max(-400, min(400, ux))
            uy = max(-400, min(400, uy))
            if ux == 0 and uy == 0:
                ux = 1 if ex > 0 else (-1 if ex < 0 else 0)
                uy = 1 if ey > 0 else (-1 if ey < 0 else 0)
            m.move_rel(ux, uy)
            time.sleep(0.30)
            nx, ny = cur()
            if ux:
                dx = nx - cx
                if abs(dx) > 2:
                    gx = max(0.2, min(4.0, 0.5 * gx + 0.5 * dx / ux))
            if uy:
                dy = ny - cy
                if abs(dy) > 2:
                    gy = max(0.2, min(4.0, 0.5 * gy + 0.5 * dy / uy))
        cx, cy = cur()
        print(f"final cursor=({cx},{cy}) target=({tx},{ty})")
        if do_click:
            m.click(BTN_LEFT)
            time.sleep(0.2)
            print("clicked left button")
    finally:
        m.close()


if __name__ == "__main__":
    main()
