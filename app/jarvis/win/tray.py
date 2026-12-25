"""Notification-area icon. The icon itself always shows whether the microphone is live, ready or switched off."""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W

from . import api
from .gdip import Canvas
from .host import TRAY_MESSAGE

ADD, MODIFY, DELETE = 0, 1, 2
F_MESSAGE, F_ICON, F_TIP = 1, 2, 4
SEPARATOR = None


def draw_icon(state: str, size: int = 32):
    c = Canvas(size, size)
    s, m = size / 32, size / 2
    if state == "live":                                     # microphone open: a solid, unmistakable disc
        c.disc(m, m, 14.5 * s, 0xFF58D6FF)
        c.disc(m, m, 6 * s, 0xFF06131C)
    else:
        colour = 0xFF6F7E8A if state == "off" else 0xFF58D6FF
        c.disc(m, m, 15 * s, 0xFF0A0E13)
        c.ring(m, m, 12.2 * s, 2.8 * s, colour)
        if state == "off":
            c.line(8 * s, 24 * s, 24 * s, 8 * s, 2.8 * s, colour)
        else:
            c.disc(m, m, (5.2 if state == "busy" else 3.6) * s, colour)
    icon = c.icon()
    c.close()
    return icon


class Tray:
    def __init__(self, host, menu, on_open):
        """menu() returns [(label, checked, fn) | (label, [submenu]) | None]; on_open handles a double-click."""
        self.host, self.menu, self.on_open = host, menu, on_open
        self.state, self.tip = "ready", "JARVIS"
        self._icons: dict[str, object] = {}
        host.handlers[TRAY_MESSAGE] = self._event
        self._created = api.RegisterWindowMessageW("TaskbarCreated")
        host.handlers[self._created] = lambda w, l: (self._send(ADD), 0)[1]      # Explorer restarted: put the icon back
        self._send(ADD)

    def _send(self, action):
        n = api.NOTIFYICONDATAW()
        n.cbSize, n.hWnd, n.uID = C.sizeof(n), self.host.hwnd, 1
        if action != DELETE:
            if self.state not in self._icons:
                self._icons[self.state] = draw_icon(self.state)
            n.uFlags, n.uCallbackMessage = F_MESSAGE | F_ICON | F_TIP, TRAY_MESSAGE
            n.hIcon, n.szTip = self._icons[self.state], self.tip[:127]
        return api.Shell_NotifyIconW(action, C.byref(n))

    def set(self, state: str, tip: str):
        if (state, tip) != (self.state, self.tip):
            self.state, self.tip = state, tip
            self._send(MODIFY)

    def close(self):
        self._send(DELETE)
        for i in self._icons.values():
            api.DestroyIcon(i)
        self._icons.clear()

    def _event(self, wp, lp):
        if lp == api.WM_LBUTTONDBLCLK:
            self.on_open()
        elif lp == api.WM_RBUTTONUP:
            popup(self.host.hwnd, self.menu())
        return 0


def popup(hwnd, items, at=None):
    """Shows a native menu and runs the chosen entry."""
    actions: dict[int, object] = {}

    def build(entries):
        m = api.CreatePopupMenu()
        for e in entries:
            if e is None:
                api.AppendMenuW(m, 0x800, 0, None)
            elif isinstance(e[1], list):
                api.AppendMenuW(m, 0x10, build(e[1]), e[0])
            else:
                label, checked, fn = e
                i = len(actions) + 1
                actions[i] = fn
                api.AppendMenuW(m, (8 if checked else 0) | (0 if fn else 1), i, label)
        return m

    menu = build(items)
    p = W.POINT(*at) if at else W.POINT()
    if not at:
        api.GetCursorPos(C.byref(p))
    api.SetForegroundWindow(hwnd)                            # otherwise the menu would not close when clicking elsewhere
    chosen = api.TrackPopupMenu(menu, 0x100 | 0x2, p.x, p.y, 0, hwnd, None)
    api.PostMessageW(hwnd, 0, 0, 0)
    api.DestroyMenu(menu)
    fn = actions.get(chosen)
    if fn:
        fn()
    return chosen
