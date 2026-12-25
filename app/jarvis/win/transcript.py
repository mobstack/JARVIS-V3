"""The conversation as text: read it, copy from it, or type when you would rather not speak. Kept in memory only."""
from __future__ import annotations

import ctypes as C
import re
from ctypes import wintypes as W

from .. import paths
from . import api
from .gdip import Canvas

BG, PANEL, LINE = 0x0E0A07, 0x17110D, 0x2A2018                       # COLORREF is blue-green-red
SOFT, DIM, CYAN = 0xF8F2E9, 0xAFA08C, 0xFFD658
EM_SETBKGNDCOLOR, EM_SETCHARFORMAT, EM_EXSETSEL, EM_SCROLL, EM_AUTOURL = 0x443, 0x444, 0x437, 0xB5, 0x45B
EM_REPLACESEL, EM_SETSEL, EM_SETLIMITTEXT, EM_SETMARGINS, EM_SETCUEBANNER, EM_SETEVENTMASK = 0xC2, 0xB1, 0xC5, 0xD3, 0x1501, 0x445


class CHARFORMAT2W(C.Structure):
    _fields_ = [("cbSize", W.UINT), ("dwMask", W.DWORD), ("dwEffects", W.DWORD), ("yHeight", W.LONG), ("yOffset", W.LONG), ("crTextColor", W.COLORREF),
                ("bCharSet", C.c_ubyte), ("bPitch", C.c_ubyte), ("szFaceName", W.WCHAR * 32), ("wWeight", W.WORD), ("sSpacing", C.c_short), ("crBackColor", W.COLORREF),
                ("lcid", W.DWORD), ("dwReserved", W.DWORD), ("sStyle", C.c_short), ("wKerning", W.WORD), ("bUnderline", C.c_ubyte), ("bAnimation", C.c_ubyte), ("bRevAuthor", C.c_ubyte), ("bUl", C.c_ubyte)]


def dress(hwnd) -> None:
    """Our icon, and a dark title bar on Windows 10 (1809+) and 11."""
    for size, which in ((16, 0), (32, 1)):
        icon = api.LoadImageW(None, str(paths.ASSETS / "jarvis.ico"), 1, size, size, 0x10 | 0x8000)      # from file, shared
        if icon:
            api.SendMessageW(hwnd, 0x80, which, icon)
    try:
        on = W.BOOL(True)
        dwm = C.WinDLL("dwmapi")
        for attribute in (20, 19):
            if dwm.DwmSetWindowAttribute(W.HWND(hwnd), attribute, C.byref(on), 4) == 0:
                break
        dwm.DwmSetWindowAttribute(W.HWND(hwnd), 35, C.byref(W.COLORREF(BG)), 4)            # caption colour, Windows 11 only
    except OSError:
        pass


class TranscriptWindow:
    def __init__(self, app):
        self.app = app
        api.kernel32.LoadLibraryW("msftedit.dll")
        self._proc = api.WNDPROC(self._wndproc)
        self._entry_proc = api.WNDPROC(self._entryproc)
        self.brush, self.panel = api.CreateSolidBrush(BG), api.CreateSolidBrush(PANEL)
        api.register_class("JarvisTranscript", self._proc, background=self.brush)
        m = api.MonitorFromPoint(W.POINT(0, 0), 1)
        s = self.s = api.dpi_scale(m)
        w, h = int(560 * s), int(620 * s)
        info = api.MONITORINFOEXW()
        info.cbSize = C.sizeof(info)
        api.GetMonitorInfoW(m, C.byref(info))
        r = info.rcWork
        style = api.WS_CAPTION | api.WS_SYSMENU | api.WS_THICKFRAME | api.WS_MINIMIZEBOX | api.WS_CLIPCHILDREN
        self.hwnd = api.CreateWindowExW(api.WS_EX_APPWINDOW, "JarvisTranscript", "JARVIS conversation", style, r.right - w - int(24 * s), r.bottom - h - int(24 * s), w, h, None, None, api.HINST, None)
        dress(self.hwnd)
        self.font = api.CreateFontW(-int(15 * s), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        self.view = api.CreateWindowExW(0, "RICHEDIT50W", "", api.WS_CHILD | api.WS_VISIBLE | api.WS_VSCROLL | 0x0004 | 0x0040 | 0x0800, 0, 0, 10, 10, self.hwnd, None, api.HINST, None)
        self.entry = api.CreateWindowExW(0, "EDIT", "", api.WS_CHILD | api.WS_VISIBLE | api.WS_TABSTOP | 0x0080, 0, 0, 10, 10, self.hwnd, W.HMENU(1), api.HINST, None)
        api.SendMessageW(self.entry, api.WM_SETFONT, self.font, 1)
        api.SendMessageW(self.entry, EM_SETCUEBANNER, 1, C.cast(C.c_wchar_p("Type to JARVIS and press Enter"), C.c_void_p))
        api.SendMessageW(self.view, EM_SETBKGNDCOLOR, 0, BG)
        api.SendMessageW(self.view, EM_AUTOURL, 0, 0)
        self._old = api.SetWindowLongPtrW(self.entry, api.GWL_WNDPROC, C.cast(self._entry_proc, C.c_void_p).value)
        self._resize()
        for who, text in app.history:
            self.add(who, text)

    def show(self):
        api.ShowWindow(self.hwnd, api.SW_RESTORE if api.IsIconic(self.hwnd) else api.SW_SHOW)
        api.SetForegroundWindow(self.hwnd)
        api.SetFocus(self.entry)

    def _write(self, text, colour, *, bold=False, mono=False, size=11):
        f = CHARFORMAT2W()
        f.cbSize, f.dwMask, f.dwEffects = C.sizeof(f), 0x1 | 0x40000000 | 0x20000000 | 0x80000000, 1 if bold else 0
        f.yHeight, f.crTextColor, f.szFaceName = int(size * 20), colour, "Consolas" if mono else "Segoe UI"
        api.SendMessageW(self.view, EM_SETSEL, 0xFFFFFFFF, C.c_void_p(-1))
        api.SendMessageW(self.view, EM_SETCHARFORMAT, 1, C.cast(C.byref(f), C.c_void_p))
        api.SendMessageW(self.view, EM_REPLACESEL, 0, C.cast(C.c_wchar_p(text), C.c_void_p))

    def add(self, who, text):
        self._write(("" if api.GetWindowTextLengthW(self.view) == 0 else "\n\n") + who + "\n", CYAN if who == "JARVIS" else DIM, bold=True, size=9)
        gap = ""
        for i, part in enumerate(re.split(r"```(?:[\w+#.-]*\n)?", text)):                 # every second part is code
            if part.strip():
                self._write(gap + (part.strip("\r\n") if i % 2 else part.strip()), SOFT, mono=bool(i % 2), size=10 if i % 2 else 11)
                gap = "\n\n"
        api.SendMessageW(self.view, 0x115, 7, None)                         # scroll to the end

    def clear(self):
        api.SetWindowTextW(self.view, "")

    def _resize(self):
        r, s = W.RECT(), self.s
        api.GetClientRect(self.hwnd, C.byref(r))
        bar = int(46 * s)
        api.MoveWindow(self.view, int(18 * s), int(14 * s), r.right - int(24 * s), max(10, r.bottom - bar - int(22 * s)), True)
        api.MoveWindow(self.entry, int(18 * s), r.bottom - bar + int(12 * s), r.right - int(36 * s), int(22 * s), True)
        api.InvalidateRect(self.hwnd, None, True)

    def _wndproc(self, hwnd, msg, wp, lp):
        if msg == api.WM_SIZE and hasattr(self, "entry"):
            self._resize()
            return 0
        if msg == api.WM_PAINT and hasattr(self, "entry"):
            ps = api.PAINTSTRUCT()
            dc = api.BeginPaint(hwnd, C.byref(ps))
            r = W.RECT()
            api.GetClientRect(hwnd, C.byref(r))
            top = r.bottom - int(46 * self.s)
            api.FillRect(dc, C.byref(W.RECT(0, 0, r.right, top)), self.brush)
            api.FillRect(dc, C.byref(W.RECT(0, top, r.right, r.bottom)), self.panel)
            api.EndPaint(hwnd, C.byref(ps))
            return 0
        if msg in (api.WM_CTLCOLOREDIT, api.WM_CTLCOLORSTATIC):
            api.SetTextColor(W.HDC(wp), SOFT)
            api.SetBkColor(W.HDC(wp), PANEL)
            return self.panel or 0
        if msg == api.WM_CLOSE:
            api.ShowWindow(hwnd, api.SW_HIDE)
            return 0
        return api.DefWindowProcW(hwnd, msg, wp, lp)

    def _entryproc(self, hwnd, msg, wp, lp):
        if msg == api.WM_CHAR and wp == 13:
            text = api.window_text(hwnd).strip()
            if text:
                api.SetWindowTextW(hwnd, "")
                self.app.submit(text)
            return 0
        if msg == api.WM_CHAR and wp == 27:
            api.ShowWindow(self.hwnd, api.SW_HIDE)
            return 0
        return api.CallWindowProcW(self._old, hwnd, msg, wp, lp)
