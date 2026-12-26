"""Takes one screenshot of one monitor when asked. There is no timer, stream or history here."""
from __future__ import annotations

import ctypes as C
import math
from ctypes import wintypes as W
from dataclasses import dataclass

from . import api
from .gdip import JPEG, scaled


@dataclass(frozen=True)
class Monitor:
    number: int                       # 1, 2, 3 ... from left to right
    x: int
    y: int
    w: int
    h: int
    primary: bool
    scale: float
    handle: int

    @property
    def label(self) -> str:
        return f"Monitor {self.number} ({self.w} x {self.h}{', main' if self.primary else ''})"


class Frame:
    """Pixels of a screenshot in memory: width x height, 4 bytes each, blue first."""

    def __init__(self, monitor: Monitor):
        self.monitor, self.w, self.h = monitor, monitor.w, monitor.h
        bi = api.BITMAPINFOHEADER(C.sizeof(api.BITMAPINFOHEADER), self.w, -self.h, 1, 32, 0, 0, 0, 0, 0, 0)
        self.bits = C.c_void_p()
        screen = api.GetDC(None)
        mem = api.CreateCompatibleDC(screen)
        self._bmp = api.CreateDIBSection(screen, C.byref(bi), 0, C.byref(self.bits), None, 0)
        if not self._bmp:
            api.DeleteDC(mem)
            api.ReleaseDC(None, screen)
            raise OSError("not enough memory for a screenshot")
        old = api.SelectObject(mem, self._bmp)
        ok = api.BitBlt(mem, 0, 0, self.w, self.h, screen, monitor.x, monitor.y, api.SRCCOPY | api.CAPTUREBLT)
        err = C.get_last_error()
        api.GdiFlush()
        api.SelectObject(mem, old)
        api.DeleteDC(mem)
        api.ReleaseDC(None, screen)
        if not ok:
            self.close()
            raise OSError(f"Windows refused the screenshot (error {err})")

    def close(self):
        if self._bmp:
            api.DeleteObject(self._bmp)
            self._bmp = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def raw(self) -> bytes:
        return C.string_at(self.bits, self.w * self.h * 4)

    def fingerprint(self) -> bytes:
        """64 x 36 thumbnail used to notice that the screen has not changed."""
        c = scaled(self.bits, self.w, self.h, (0, 0, self.w, self.h), 64, 36)
        try:
            return c.pixels()
        finally:
            c.close()

    def jpeg(self, max_edge: int = 2560, max_patches: int = 4700, region=None, quality: int = 86) -> tuple[bytes, int, int]:
        """JPEG sized for the vision model. region is (x0, y0, x1, y1) in thousandths of the screen."""
        x, y, w, h = 0, 0, self.w, self.h
        if region:
            x, y, w, h = part(self.monitor, region)
            x, y = x - self.monitor.x, y - self.monitor.y
        ow, oh = fit(w, h, max_edge, max_patches)
        if region and max(ow, oh) < 1100:                                  # enlarge small crops so that fine print is legible
            k = min(2.0, 1100 / max(ow, oh))
            ow, oh = int(ow * k), int(oh * k)
        c = scaled(self.bits, self.w, self.h, (x, y, w, h), ow, oh)
        try:
            return c.encode(JPEG, quality), ow, oh
        finally:
            c.close()


def part(m: Monitor, region) -> tuple[int, int, int, int]:
    """x, y, width and height on the desktop of a region given in thousandths of the monitor."""
    a, b, c, d = (max(0, min(1000, int(v))) for v in region)
    a, c, b, d = min(a, c), max(a, c), min(b, d), max(b, d)
    x, y = a * m.w // 1000, b * m.h // 1000
    w, h = max(64, (c - a) * m.w // 1000), max(64, (d - b) * m.h // 1000)
    return m.x + x, m.y + y, min(w, m.w - x), min(h, m.h - y)


def fit(w: int, h: int, max_edge: int, max_patches: int) -> tuple[int, int]:
    """Largest size within the model's limits (one patch is 28 x 28 pixels). Never enlarges."""
    k = min(1.0, max_edge / max(w, h))
    if math.ceil(w * k / 28) * math.ceil(h * k / 28) > max_patches:
        k = min(k, math.sqrt(max_patches * 784 / (w * h)))
        while math.ceil(w * k / 28) * math.ceil(h * k / 28) > max_patches:
            k *= 0.995
    return max(1, int(w * k)), max(1, int(h * k))


def same_picture(a: bytes | None, b: bytes | None) -> bool:
    """True when two fingerprints differ by no more than a clock digit or a blinking cursor."""
    if not a or not b or len(a) != len(b):
        return False
    if a == b:
        return True
    changed = sum(1 for i in range(1, len(a), 4) if abs(a[i] - b[i]) > 6)
    return changed <= 2


def monitors() -> list[Monitor]:
    found = []

    def each(handle, dc, rect, lparam):
        info = api.MONITORINFOEXW()
        info.cbSize = C.sizeof(info)
        api.GetMonitorInfoW(handle, C.byref(info))
        r = info.rcMonitor
        found.append((r.left, r.top, r.right - r.left, r.bottom - r.top, bool(info.dwFlags & 1), handle))
        return True

    api.EnumDisplayMonitors(None, None, api.MONITORENUMPROC(each), 0)
    found.sort(key=lambda m: (m[0], m[1]))
    return [Monitor(i + 1, x, y, w, h, p, api.dpi_scale(hd), hd) for i, (x, y, w, h, p, hd) in enumerate(found)]


def choose(setting: str | int = "auto") -> Monitor:
    """'auto' is the monitor with the window you are using; a number, 'left', 'right' or 'other' picks a particular one."""
    all_ = monitors()
    if not all_:
        raise OSError("no monitor is attached")
    if setting in ("left", "right"):
        return all_[0 if setting == "left" else -1]
    if setting == "other":
        used = choose("auto")
        return next((m for m in all_ if m.number != used.number), used)
    if str(setting).isdigit():
        for m in all_:
            if m.number == int(setting):
                return m
    fg = api.GetForegroundWindow()
    handle = None
    if fg and api.window_text(fg):
        handle = api.MonitorFromWindow(fg, api.MONITOR_DEFAULTTONEAREST)
    else:
        p = W.POINT()
        api.GetCursorPos(C.byref(p))
        handle = api.MonitorFromPoint(p, api.MONITOR_DEFAULTTONEAREST)
    return next((m for m in all_ if m.handle == handle), next((m for m in all_ if m.primary), all_[0]))
