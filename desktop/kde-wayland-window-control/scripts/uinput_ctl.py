#!/usr/bin/env python3
"""Minimal uinput virtual mouse/keyboard helper for Wayland (KDE/KWin) input injection.

Requires /dev/uinput write access (ACL or group). Run with /usr/bin/python3.
Keep the device open for the whole action sequence, close() at the end.
"""
import ctypes
import os
import struct
import time

libc = ctypes.CDLL("libc.so.6", use_errno=True)

UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_RELBIT = 0x40045566
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502

EV_SYN = 0
EV_KEY = 1
EV_REL = 2

REL_X, REL_Y = 0, 1
REL_WHEEL = 8
BTN_LEFT, BTN_RIGHT, BTN_MIDDLE = 272, 273, 274

KEY_LEFTCTRL = 29
KEY_LEFTSHIFT = 42
KEY_ENTER = 28
KEY_ESC = 1
KEY_V = 47
KEY_A = 30

EVENT_FMT = "llHHi"


def _ioctl(fd, req, arg):
    if libc.ioctl(fd, ctypes.c_ulong(req), ctypes.c_long(arg)) < 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def _write(fd, data):
    if os.write(fd, data) != len(data):
        raise OSError("short write to uinput")


class UinputDevice:
    def __init__(self, name, vendor=0x1234, product=0x5678, version=1):
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        self.name = name
        _ioctl(self.fd, UI_SET_EVBIT, EV_SYN)
        self._vendor = vendor
        self._product = product
        self._version = version
        self._created = False

    def _create(self):
        # Legacy uinput_user_dev layout works on all kernels; the newer
        # uinput_setup write() returned EINVAL on this Fedora 7.3 kernel.
        name = self.name.encode()[:79].ljust(80, b"\0")
        dev = name + struct.pack("<HHHH", 0x03, self._vendor, self._product, self._version) + struct.pack("<I", 0)
        dev += b"\0" * (64 * 4 * 4)  # absmax, absmin, absfuzz, absflat (s32 each)
        os.write(self.fd, dev)
        _ioctl(self.fd, UI_DEV_CREATE, 0)
        self._created = True
        time.sleep(0.6)

    def emit(self, etype, code, value):
        now = time.time()
        sec = int(now)
        usec = int((now - sec) * 1_000_000)
        _write(self.fd, struct.pack(EVENT_FMT, sec, usec, etype, code, value))

    def syn(self):
        self.emit(EV_SYN, 0, 0)

    def close(self):
        try:
            if self._created:
                _ioctl(self.fd, UI_DEV_DESTROY, 0)
        finally:
            os.close(self.fd)


class UinputMouse(UinputDevice):
    def __init__(self, name="hermes-virtual-mouse"):
        super().__init__(name, vendor=0x1234, product=0x0002)
        _ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
        _ioctl(self.fd, UI_SET_EVBIT, EV_REL)
        _ioctl(self.fd, UI_SET_KEYBIT, BTN_LEFT)
        _ioctl(self.fd, UI_SET_KEYBIT, BTN_RIGHT)
        _ioctl(self.fd, UI_SET_KEYBIT, BTN_MIDDLE)
        for rel in (REL_X, REL_Y, REL_WHEEL):
            _ioctl(self.fd, UI_SET_RELBIT, rel)
        self._create()

    def move_rel(self, dx, dy, step=20, delay=0.01):
        # Split into small steps so the compositor never merges/loses motion.
        remaining_x, remaining_y = int(dx), int(dy)
        while remaining_x or remaining_y:
            sx = max(-step, min(step, remaining_x))
            sy = max(-step, min(step, remaining_y))
            if sx:
                self.emit(EV_REL, REL_X, sx)
                remaining_x -= sx
            if sy:
                self.emit(EV_REL, REL_Y, sy)
                remaining_y -= sy
            self.syn()
            time.sleep(delay)

    def click(self, button=BTN_LEFT, hold=0.05):
        self.emit(EV_KEY, button, 1)
        self.syn()
        time.sleep(hold)
        self.emit(EV_KEY, button, 0)
        self.syn()
        time.sleep(0.05)


class UinputKeyboard(UinputDevice):
    def __init__(self, name="hermes-virtual-keyboard"):
        super().__init__(name, vendor=0x1234, product=0x0001)
        _ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
        for code in range(1, 250):
            _ioctl(self.fd, UI_SET_KEYBIT, code)
        self._create()

    def key_down(self, code):
        self.emit(EV_KEY, code, 1)
        self.syn()
        time.sleep(0.03)

    def key_up(self, code):
        self.emit(EV_KEY, code, 0)
        self.syn()
        time.sleep(0.03)

    def tap(self, code, hold=0.05):
        self.emit(EV_KEY, code, 1)
        self.syn()
        time.sleep(hold)
        self.emit(EV_KEY, code, 0)
        self.syn()
        time.sleep(0.05)

    def combo(self, *codes):
        for c in codes:
            self.key_down(c)
        for c in reversed(codes):
            self.key_up(c)
        time.sleep(0.05)
