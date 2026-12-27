"""The only thing JARVIS normally shows: a small dark capsule with a ring, a waveform and a caption.

It exists on screen only while something is happening. Hidden, it costs nothing. It never takes
focus, lets clicks fall through (except on Allow and Deny), and is left out of screenshots.
"""
from __future__ import annotations

import ctypes as C
import time
from ctypes import wintypes as W

from . import api
from .gdip import Canvas

INK, EDGE, FILL = 0xF20A0E13, 0x2658D6FF, 0xFF141B23
CYAN, DEEP, SOFT, DIM, AMBER, GREEN = 0xFF58D6FF, 0xFF2A8FD0, 0xFFE9F2F8, 0xFF8CA0AF, 0xFFFFB454, 0xFF6FE3B4
MAX_TEXT_W, MAX_LINES = 440, 6
FRAME_MS = 33


def _fade(argb: int, k: float) -> int:
    return (int((argb >> 24) * max(0.0, min(1.0, k))) << 24) | (argb & 0xFFFFFF)


class Overlay:
    def __init__(self, host, level=lambda: 0.0):
        self.host, self.level = host, level
        self.state = "hidden"                  # hidden listening thinking speaking resting notice confirm
        self.text = self.note = self.status = self._remark = ""
        self.tone = CYAN
        self.enabled_captions = True
        self.position = "bottom"
        self.on_answer = None                  # fn(bool) while a confirmation is showing
        self.hint = "or hold F5 and say yes or no"
        self._detail = ""
        self._live = False
        self._buttons: list[tuple[float, float, float, float, bool]] = []
        self._hover: bool | None = None
        self._bars = [0.0] * 14
        self._t0 = self._shown = 0.0
        self._timer = self._hide_timer = None
        self._alpha = 0.0
        self._target = 0.0
        self._canvas: Canvas | None = None
        self._layout = None
        self._place = (0, 0, 1.0)
        self._proc = api.WNDPROC(self._wndproc)
        api.register_class("JarvisOverlay", self._proc)
        self._ex = api.WS_EX_LAYERED | api.WS_EX_TOPMOST | api.WS_EX_TOOLWINDOW | api.WS_EX_NOACTIVATE | api.WS_EX_TRANSPARENT
        self.hwnd = api.CreateWindowExW(self._ex, "JarvisOverlay", "JARVIS overlay", api.WS_POPUP, 0, 0, 10, 10, None, None, api.HINST, None)
        self.hidden_from_capture = bool(getattr(api.user32, "SetWindowDisplayAffinity")(W.HWND(self.hwnd), api.WDA_EXCLUDEFROMCAPTURE))

    # -- what the rest of JARVIS calls ----------------------------------------
    def listening(self):
        """The key is down. The ring lights up when live() reports that the microphone is really open."""
        self._bars, self._live = [0.0] * len(self._bars), False
        self._set("listening", "", "", "")

    def live(self):
        self._live = True

    def thinking(self, heard: str = "", status: str = ""):
        self._set("thinking", heard, "", status)

    def set_status(self, status: str):
        if self.state in ("thinking", "speaking"):
            self.status = status
            self._relayout()

    def remark(self, text: str):
        """Something worth knowing while the answer is given, next to the note about a shared screen if there is one."""
        self._remark = text
        self.set_status(" \u00b7 ".join(p for p in (self.status if self.status.startswith("Screen") else "", text) if p))

    def speaking(self, text: str):
        if self.state != "speaking":
            keep = self.status if self.status.startswith("Screen") else ""
            if self._remark and self._remark not in keep:
                keep = " \u00b7 ".join(p for p in (keep, self._remark) if p)
            self._remark = ""
            self._set("speaking", text, "", keep)
        elif text != self.text:
            self.text = text
            self._relayout()

    def rest(self, seconds: float | None = None):
        """The voice has finished: leave the caption up long enough to read, then fade."""
        if self.state in ("hidden", "confirm", "listening"):
            return
        if not self.text or not self.enabled_captions:
            self.hide()
            return
        self.state, self.status = "resting", ""
        self._relayout()
        self._later(seconds if seconds is not None else min(9.0, 1.6 + len(self.text) / 38))

    def invite(self):
        """He listens on for a moment. The answer stays readable; without one, the listening ring shows it."""
        if self.state == "resting":
            self._cancel_hide()
            self.status = "Listening"
            self._relayout()
        elif self.state != "notice":                                     # an error message stays readable
            self.listening()
            self.live()

    def end_invite(self):
        if self.state == "resting" and self.status == "Listening" or self.state == "listening":
            self.hide()

    def notice(self, text: str, seconds: float = 6.0, warn: bool = True):
        self._set("notice", text, "", "")
        self.tone = AMBER if warn else CYAN
        self._draw()
        self._later(seconds)

    def confirm(self, question: str, detail: str, on_answer, danger: bool = False):
        self._set("confirm", question, detail, "")
        self.tone = AMBER if danger else CYAN
        self.on_answer = on_answer
        self._clickable(True)
        self._relayout()

    def end_confirm(self):
        if self.state == "confirm":
            self.on_answer = None
            self._clickable(False)
            self.hide()

    def hide(self):
        self._cancel_hide()
        self._clickable(False)
        self._target = 0.0
        self._animate()

    def blank(self, on: bool):
        """Steps out of the picture for a moment on Windows versions that cannot exclude a window from screenshots."""
        if self.state != "hidden":
            api.ShowWindow(self.hwnd, api.SW_HIDE if on else api.SW_SHOWNOACTIVATE)

    # -- internals -------------------------------------------------------------
    def _set(self, state, text, detail, status):
        self._cancel_hide()
        if self.state == "confirm" and state != "confirm":
            self._clickable(False)
            self.on_answer = None
        fresh = self.state == "hidden" or self._alpha <= 0.01
        self.state, self.text, self._detail, self.status, self.tone = state, text, detail, status, CYAN
        self._t0 = time.perf_counter()
        self._target = 1.0
        if fresh:
            self._shown = self._t0
            self._pick_monitor()
        self._relayout()
        api.ShowWindow(self.hwnd, api.SW_SHOWNOACTIVATE)
        self._animate()

    def _clickable(self, on: bool):
        ex = self._ex & ~api.WS_EX_TRANSPARENT if on else self._ex
        api.SetWindowLongPtrW(self.hwnd, api.GWL_EXSTYLE, ex)

    def _later(self, seconds):
        self._cancel_hide()
        self._hide_timer = self.host.after(int(seconds * 1000), self.hide)

    def _cancel_hide(self):
        self.host.cancel(self._hide_timer)
        self._hide_timer = None

    def _pick_monitor(self):
        p = W.POINT()
        api.GetCursorPos(C.byref(p))
        m = api.MonitorFromPoint(p, api.MONITOR_DEFAULTTONEAREST)
        info = api.MONITORINFOEXW()
        info.cbSize = C.sizeof(info)
        api.GetMonitorInfoW(m, C.byref(info))
        r = info.rcWork
        self._place = (r.left, r.top, r.right, r.bottom, api.dpi_scale(m))

    def _relayout(self):
        """Works out the capsule size for the current text."""
        s = self._place[4]
        size, pad, ring = 14.5 * s, 15 * s, 13 * s
        c = self._canvas or Canvas(8, 8)
        show_text = self.text if (self.enabled_captions or self.state in ("notice", "confirm")) else ""
        left = pad + 2 * ring + 13 * s
        lines_h = tw = 0.0
        line = c.measure("Ag", size)[1]
        if show_text:
            tw, lines_h = c.measure(show_text, size, width=MAX_TEXT_W * s, wrap=True)
            lines_h = min(lines_h, line * MAX_LINES + 1)
        status_w = c.measure(self.status, 12 * s)[0] if self.status else 0
        wave = 62 * s if self.state in ("listening", "speaking") and not show_text else 0
        body = max(tw + 3 * s, status_w + 3 * s, wave)
        h = max(2 * pad + 2 * ring - 6 * s, 2 * pad + lines_h + (17 * s if self.status else 0))
        detail_h = 0.0
        if self.state == "confirm":
            dw, detail_h = c.measure(self._detail, 12.5 * s, font="Consolas", width=MAX_TEXT_W * s, wrap=True)
            detail_h = min(detail_h, 5 * 16 * s)
            hint_w = c.measure(self.hint, 11.5 * s)[0]
            body = max(body, dw + 26 * s, 188 * s + hint_w + 6 * s)
            h = 2 * pad + lines_h + (detail_h + 20 * s if self._detail else 0) + 46 * s
        w = left + body + pad + (4 * s)
        x0, y0, x1, y1, _ = self._place
        x = x0 + (x1 - x0 - w) / 2
        y = y1 - h - 26 * s if self.position == "bottom" else y0 + 26 * s
        self._layout = (int(w), int(h), int(x), int(y), left, pad, ring, line, lines_h, detail_h, show_text, wave)
        if not self._canvas or (self._canvas.w, self._canvas.h) != (int(w), int(h)):
            if self._canvas:
                self._canvas.close()
            self._canvas = Canvas(w, h)
        self._draw()

    def _animate(self):
        if self._timer is None:
            self._timer = self.host.every(FRAME_MS, self._tick)

    def _tick(self):
        step = 0.28 if self._target > self._alpha else -0.14
        if abs(self._target - self._alpha) > 0.01:
            self._alpha = max(0.0, min(1.0, self._alpha + step))
        moving = self.state in ("listening", "speaking", "thinking")
        if self._alpha <= 0.0 and self._target == 0.0:
            self._stop_timer()
            self.state, self.text, self.status = "hidden", "", ""
            api.ShowWindow(self.hwnd, api.SW_HIDE)
            if self._canvas:
                self._canvas.close()
                self._canvas = None
            return
        if self.state in ("listening", "speaking"):
            self._bars = self._bars[1:] + [self.level()]
        self._draw()
        if not moving and abs(self._target - self._alpha) <= 0.01:
            self._stop_timer()                                      # nothing moves any more: no more frames

    def _stop_timer(self):
        self.host.cancel(self._timer)
        self._timer = None

    def _draw(self):
        if not self._layout or not self._canvas:
            return
        c, s = self._canvas, self._place[4]
        self.paint(c, s)
        c.to_layered(self.hwnd, self._layout[2], self._layout[3], int(255 * self._alpha))

    def paint(self, c: Canvas, s: float):
        w, h, _, _, left, pad, ring, line, lines_h, detail_h, text, wave = self._layout
        now = time.perf_counter()
        c.clear(0)
        c.round(0.5, 0.5, w - 1, h - 1, min(20 * s, h / 2), INK, EDGE, 1.0)
        one_line = lines_h <= line * 1.3 and self.state != "confirm" and not self.status
        cx, cy = pad + ring, h / 2 if one_line or not text else pad + max(ring - 3 * s, line / 2)
        r = ring - 1.5 * s
        # the ring: the single place to look for what JARVIS is doing
        if self.state == "listening" and not self._live:
            c.ring(cx, cy, r, 1.6 * s, _fade(CYAN, 0.30))
        elif self.state == "listening":
            k = min(1.0, self.level())
            c.disc(cx, cy, r + 1.2 * s, _fade(CYAN, 0.10 + 0.16 * k))
            c.ring(cx, cy, r, 2.2 * s, CYAN)
            c.disc(cx, cy, (3.4 + 4.6 * k) * s, CYAN)
        elif self.state == "thinking":
            c.ring(cx, cy, r, 1.6 * s, _fade(CYAN, 0.22))
            c.arc(cx, cy, r, 2.2 * s, (now - self._t0) * 300 % 360 - 90, 84, CYAN)
        elif self.state == "speaking":
            k = min(1.0, self.level())
            c.ring(cx, cy, r, 1.6 * s, _fade(CYAN, 0.55 + 0.45 * k))
            for i, m in enumerate((0.55, 1.0, 0.7)):
                b = (2.0 + 7.0 * k * m) * s
                x = cx + (i - 1) * 4.6 * s
                c.line(x, cy - b / 2, x, cy + b / 2, 2.2 * s, CYAN)
        else:
            c.ring(cx, cy, r, 1.6 * s, _fade(self.tone, 0.9 if self.state in ("notice", "confirm") else 0.4))
            if self.state in ("notice", "confirm"):
                c.line(cx, cy - 4.6 * s, cx, cy + 1.2 * s, 2 * s, self.tone)
                c.disc(cx, cy + 5 * s, 1.25 * s, self.tone)
            else:
                c.disc(cx, cy, 2.2 * s, _fade(self.tone, 0.6))
        if wave:                                                    # a dozen bars, newest on the right
            n, step = len(self._bars), wave / len(self._bars)
            for i, v in enumerate(self._bars):
                b = max(2.2 * s, v * 24 * s)
                x = left + (i + 0.5) * step
                c.line(x, cy - b / 2, x, cy + b / 2, 2.4 * s, _fade(CYAN, 0.35 + 0.65 * (i + 1) / n))
            return
        y = (h - lines_h - (17 * s if self.status else 0)) / 2 if self.state != "confirm" else pad
        colour = DIM if self.state == "thinking" else SOFT
        c.text(text, left, y, w - left - pad + 3 * s, lines_h + 2 * s, colour, 14.5 * s, wrap=True)
        if self.status:
            c.text(self.status, left, y + lines_h + (3 * s if text else 0), w - left - pad + 3 * s, 17 * s, CYAN if self.status.startswith("Screen") else DIM, 12 * s)
        if self.state == "confirm":
            y += lines_h + 8 * s
            if self._detail:
                c.round(left, y, w - left - pad, detail_h + 12 * s, 7 * s, FILL)
                c.text(self._detail, left + 10 * s, y + 6 * s, w - left - pad - 20 * s, detail_h + 2 * s, SOFT, 12.5 * s, font="Consolas", wrap=True)
                y += detail_h + 20 * s
            bw, bh = 84 * s, 30 * s
            self._buttons = []
            for i, (label, yes) in enumerate((("Allow", True), ("Deny", False))):
                bx, by = left + i * (bw + 8 * s), h - pad - bh
                hot = self._hover is yes
                c.round(bx, by, bw, bh, 8 * s, _fade(self.tone, 0.95 if hot else 0.85) if yes else (0xFF26313C if hot else 0xFF1C252E))
                c.text(label, bx, by, bw, bh, 0xFF06131C if yes else SOFT, 13 * s, bold=yes, align=1, valign=1)
                self._buttons.append((bx, by, bw, bh, yes))
            c.text(self.hint, left + 2 * (bw + 8 * s) + 4 * s, h - pad - bh, 260 * s, bh, DIM, 11.5 * s, valign=1)

    def _hit(self, lp):
        x, y = api.lparam_xy(lp)
        for bx, by, bw, bh, yes in self._buttons:
            if bx <= x <= bx + bw and by <= y <= by + bh:
                return yes
        return None

    def _wndproc(self, hwnd, msg, wp, lp):
        if self.state == "confirm" and self.on_answer:
            if msg == api.WM_MOUSEMOVE:
                hit = self._hit(lp)
                if hit is not self._hover:
                    self._hover = hit
                    self._draw()
                api.SetCursor(api.LoadCursorW(None, C.c_void_p(api.IDC_HAND if hit is not None else api.IDC_ARROW)))
                return 0
            if msg == api.WM_SETCURSOR:
                return 1
            if msg == api.WM_LBUTTONUP:
                hit = self._hit(lp)
                if hit is not None:
                    fn, self.on_answer = self.on_answer, None
                    self.host.call(fn, hit)
                return 0
        return api.DefWindowProcW(hwnd, msg, wp, lp)
