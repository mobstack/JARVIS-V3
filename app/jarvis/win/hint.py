"""A brief, click-through arrow drawn over the chessboard on screen, showing the recommended move."""
from __future__ import annotations

import ctypes as C
import math
from ctypes import wintypes as W

from . import api
from .gdip import Canvas

SECONDS = 9


class BoardHint:
    def __init__(self, host):
        self.host = host
        self.hwnd = None
        self._timer = None
        self._proc = api.WNDPROC(lambda h, m, w, l: api.DefWindowProcW(h, m, w, l))

    def show(self, monitor, x: float, y: float, square: float, start, end) -> None:
        """start and end are (column, row) as seen on screen, from the top left."""
        self.hide()
        if self.hwnd is None:
            api.register_class("JarvisHint", self._proc)
            ex = api.WS_EX_LAYERED | api.WS_EX_TOPMOST | api.WS_EX_TOOLWINDOW | api.WS_EX_NOACTIVATE | api.WS_EX_TRANSPARENT
            self.hwnd = api.CreateWindowExW(ex, "JarvisHint", "JARVIS move", api.WS_POPUP, 0, 0, 10, 10, None, None, api.HINST, None)
            getattr(api.user32, "SetWindowDisplayAffinity")(W.HWND(self.hwnd), api.WDA_EXCLUDEFROMCAPTURE)
        n = int(square * 8)
        c = Canvas(n, n)
        paint(c, square, start, end)
        c.to_layered(self.hwnd, monitor.x + int(x), monitor.y + int(y), 255)
        c.close()
        api.ShowWindow(self.hwnd, api.SW_SHOWNOACTIVATE)
        self._timer = self.host.after(SECONDS * 1000, self.hide)

    def hide(self) -> None:
        self.host.cancel(self._timer)
        self._timer = None
        if self.hwnd:
            api.ShowWindow(self.hwnd, api.SW_HIDE)


def paint(c: Canvas, s: float, start, end) -> None:
    c.clear(0)
    for col, row in (start, end):
        c.round(col * s + 1.5, row * s + 1.5, s - 3, s - 3, s * 0.08, None, 0xD058D6FF, max(2.0, s * 0.045))
    x1, y1 = (start[0] + 0.5) * s, (start[1] + 0.5) * s
    x2, y2 = (end[0] + 0.5) * s, (end[1] + 0.5) * s
    d = math.hypot(x2 - x1, y2 - y1) or 1
    ux, uy = (x2 - x1) / d, (y2 - y1) / d
    x1, y1, x2, y2 = x1 + ux * s * 0.30, y1 + uy * s * 0.30, x2 - ux * s * 0.12, y2 - uy * s * 0.12
    for width, colour in ((s * 0.17, 0x90061018), (s * 0.10, 0xF058D6FF)):
        c.line(x1, y1, x2, y2, width, colour)
        for side in (1, -1):
            a = math.atan2(uy, ux) + math.pi - side * 0.52
            c.line(x2, y2, x2 + math.cos(a) * s * 0.30, y2 + math.sin(a) * s * 0.30, width, colour)
