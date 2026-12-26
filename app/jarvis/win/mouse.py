"""The mouse: moving, clicking, scrolling, dragging. Whether it may is decided in brain/hands.py."""
from __future__ import annotations

import ctypes as C
import os
import time
from ctypes import wintypes as W

from . import api

DOWN_UP = {"left": (0x02, 0x04), "right": (0x08, 0x10)}


def _send(*events: tuple[int, int]) -> None:
    arr = (api.INPUT * len(events))()
    for i, (flags, data) in enumerate(events):
        arr[i].type = api.INPUT_MOUSE
        arr[i].mi = api.MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0)
    if api.SendInput(len(arr), arr, C.sizeof(api.INPUT)) != len(arr):
        raise OSError("Windows did not accept the mouse input. The program may be running as administrator")


def position() -> tuple[int, int]:
    p = W.POINT()
    api.GetCursorPos(C.byref(p))
    return p.x, p.y


def move(x: int, y: int) -> None:
    api.SetCursorPos(int(x), int(y))
    time.sleep(0.03)


def click(x: int, y: int, button: str = "left", times: int = 1) -> None:
    move(x, y)
    down, up = DOWN_UP[button]
    for _ in range(times):
        _send((down, 0), (up, 0))
        time.sleep(0.04)


def scroll(x: int, y: int, notches: int) -> None:
    """Positive is up."""
    move(x, y)
    for _ in range(abs(notches)):
        _send((0x0800, 120 if notches > 0 else -120))
        time.sleep(0.015)


def drag(x: int, y: int, x2: int, y2: int) -> None:
    move(x, y)
    _send((0x02, 0))
    try:
        for i in range(1, 13):
            move(x + (x2 - x) * i // 12, y + (y2 - y) * i // 12)
    finally:
        _send((0x04, 0))


def is_ours(x: int, y: int) -> bool:
    """JARVIS must never press his own buttons: Allow, or a switch in his settings."""
    user = C.WinDLL("user32")
    user.WindowFromPoint.argtypes, user.WindowFromPoint.restype = [W.POINT], W.HWND
    pid = W.DWORD()
    api.GetWindowThreadProcessId(user.WindowFromPoint(W.POINT(int(x), int(y))), C.byref(pid))
    return pid.value == os.getpid()
