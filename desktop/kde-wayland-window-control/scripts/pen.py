#!/usr/bin/env python3
"""Stroke primitives on top of kdraw.Painter: drag the pointer with BTN_LEFT held along a
list of logical-pixel points, re-syncing with a cursor read every few points.

Validated on KolourPaint (KDE Plasma Wayland): a 176 px circle closes cleanly in ~10 s.
"""
import math


class Pen:
    def __init__(self, p, gain=1.85):
        self.p = p
        self.gx = gain
        self.gy = gain

    def stroke(self, pts, read_every=5, verbose=False):
        p = self.p
        p.down()
        i = 0
        n = len(pts)
        seg_cmd = 0.0
        seg_start = (p.x, p.y)
        while i < n:
            tx, ty = pts[i]
            ux, uy = (tx - p.x) / self.gx, (ty - p.y) / self.gy
            if abs(ux) + abs(uy) > 0.05:
                p._raw_move(ux, uy, step=8, delay=0.004)
                seg_cmd += math.hypot(ux, uy)
            p.x, p.y = tx, ty
            i += 1
            if ((i % read_every == 0) or (i == n)) and i < n:
                nx, ny = _read()
                # adapt gain from the window's predicted vs actual displacement
                if seg_cmd >= 4:
                    exp_x = tx - seg_start[0]; exp_y = ty - seg_start[1]
                    act_x = nx - seg_start[0]; act_y = ny - seg_start[1]
                    if abs(exp_x) >= 3 and abs(act_x) > 0.5:
                        r = act_x / (exp_x / self.gx)
                        if 0.4 < r < 3.2:
                            self.gx = max(0.5, min(3.2, 0.7 * self.gx + 0.3 * r * self.gx))
                    if abs(exp_y) >= 3 and abs(act_y) > 0.5:
                        r = act_y / (exp_y / self.gy)
                        if 0.4 < r < 3.2:
                            self.gy = max(0.5, min(3.2, 0.7 * self.gy + 0.3 * r * self.gy))
                p.x, p.y = nx, ny
                seg_start = (nx, ny)
                seg_cmd = 0.0
        p.up()
        if verbose:
            print("stroke done", len(pts), "pts gain", round(self.gx, 2), round(self.gy, 2))


def _read():
    from kdraw import read_cursor
    return read_cursor()
