"""One hidden window and one message loop. Everything visible or timed happens on this thread.

Other threads hand work over with Host.call(); nothing here polls, so an idle JARVIS uses no CPU.
"""
from __future__ import annotations

import collections
import ctypes as C
import itertools
from ctypes import wintypes as W

from ..log import log
from . import api

_CALL = api.WM_APP + 1
TRAY_MESSAGE = api.WM_APP + 2


class Host:
    CLASS = "JarvisHost"

    def __init__(self):
        self._queue: collections.deque = collections.deque()
        self._timers: dict[int, tuple] = {}
        self._ids = itertools.count(100)
        self.handlers: dict[int, object] = {}               # message -> fn(wparam, lparam) -> result | None
        self._proc = api.WNDPROC(self._wndproc)             # keep a reference: Windows only holds a raw pointer
        api.register_class(self.CLASS, self._proc)
        self.hwnd = api.CreateWindowExW(api.WS_EX_TOOLWINDOW, self.CLASS, "JARVIS", api.WS_POPUP, 0, 0, 0, 0, None, None, api.HINST, None)
        if not self.hwnd:
            raise C.WinError(C.get_last_error())
        self.dialogs: set[int] = set()                      # windows that want Tab/Enter handling

    # -- scheduling (call() is thread-safe, the rest is for the UI thread)
    def call(self, fn, *args) -> None:
        self._queue.append((fn, args))
        api.PostMessageW(self.hwnd, _CALL, 0, 0)

    def every(self, ms: int, fn) -> int:
        return self._timer(ms, fn, True)

    def after(self, ms: int, fn) -> int:
        return self._timer(ms, fn, False)

    def _timer(self, ms, fn, repeat):
        i = next(self._ids)
        self._timers[i] = (fn, repeat)
        api.SetTimer(self.hwnd, i, max(10, int(ms)), None)
        return i

    def cancel(self, timer: int | None) -> None:
        if timer and self._timers.pop(timer, None):
            api.KillTimer(self.hwnd, timer)

    # -- loop
    def run(self) -> None:
        msg = W.MSG()
        while api.GetMessageW(C.byref(msg), None, 0, 0) > 0:
            if any(api.IsDialogMessageW(d, C.byref(msg)) for d in tuple(self.dialogs)):
                continue
            api.TranslateMessage(C.byref(msg))
            api.DispatchMessageW(C.byref(msg))

    def quit(self) -> None:
        for t in list(self._timers):
            self.cancel(t)
        api.PostQuitMessage(0)

    def _wndproc(self, hwnd, msg, wp, lp):
        try:
            if msg == _CALL:
                while self._queue:
                    fn, args = self._queue.popleft()
                    try:
                        fn(*args)
                    except Exception:
                        log.exception("error in a queued call")
                return 0
            if msg == api.WM_TIMER:
                entry = self._timers.get(wp)
                if entry:
                    if not entry[1]:
                        self.cancel(wp)
                    entry[0]()
                return 0
            h = self.handlers.get(msg)
            if h is not None:
                r = h(wp, lp)
                if r is not None:
                    return r
        except Exception:
            log.exception("error in the message loop")
            return 0
        return api.DefWindowProcW(hwnd, msg, wp, lp)
