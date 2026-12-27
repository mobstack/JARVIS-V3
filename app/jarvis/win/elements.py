"""Names and places of the buttons, fields and links in a window, from Windows' accessibility interface (UI Automation).

Runs in the helper process: a program that hangs can then only hold up the helper, and the memory is given back.
"""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W

from . import api
from .com import Com, ComError, apartment, create

KINDS = {50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "field", 50005: "link", 50007: "item", 50011: "menu item", 50013: "option", 50015: "slider", 50016: "spinner",
         50019: "tab", 50024: "tree item", 50029: "row", 50030: "document", 50031: "button"}
PLACE, KIND, NAME, ENABLED, PASSWORD, OFFSCREEN = 30001, 30003, 30005, 30010, 30019, 30022
PVP = C.POINTER(C.c_void_p)
_ole = C.WinDLL("oleaut32")
_ole.SysFreeString.argtypes = [C.c_void_p]


class VARIANT(C.Structure):
    _fields_ = [("vt", C.c_ushort), ("a", C.c_ushort), ("b", C.c_ushort), ("c", C.c_ushort), ("value", C.c_longlong), ("more", C.c_longlong)]


def _get(obj: Com, slot: int, argtypes=(), *args) -> Com:
    out = Com()
    obj.call(slot, (*argtypes, PVP), *args, C.byref(out.ptr))
    return out


def _number(obj: Com, slot: int) -> int:
    v = C.c_int()
    obj.call(slot, (C.POINTER(C.c_int),), C.byref(v))
    return v.value


def _text(obj: Com, slot: int) -> str:
    p = C.c_void_p()
    obj.call(slot, (PVP,), C.byref(p))
    try:
        return " ".join(C.wstring_at(p).split())[:120] if p.value else ""
    finally:
        _ole.SysFreeString(p)


def _automation() -> Com:
    return create("{FF48DBA4-60EF-4201-AA87-54103EEF594E}", "{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}")


def popups() -> list[int]:
    """Open menus are windows of their own and never the active one."""
    found, name = [], C.create_unicode_buffer(64)

    def each(h, _):
        if api.IsWindowVisible(h):
            C.windll.user32.GetClassNameW(W.HWND(h), name, 64)
            if name.value == "#32768":
                found.append(h)
        return True
    api.EnumWindows(api.ENUMWNDPROC(each), 0)
    return found


def listing(hwnd: int, limit: int = 400) -> list[list]:
    """[[kind, name, x, y, w, h, enabled, password], ...] of what can be used in the window, in pixels of the whole desktop."""
    out = []
    with apartment(), _automation() as ui, _get(ui, 20) as wanted:
        for p in (PLACE, KIND, NAME, ENABLED, PASSWORD):
            wanted.call(3, (C.c_int,), p)
        with _get(ui, 23, (C.c_int, VARIANT), OFFSCREEN, VARIANT(vt=11)) as visible, _get(ui, 18) as real, _get(ui, 25, (C.c_void_p, C.c_void_p), visible.ptr, real.ptr) as both:
            for h in [*popups(), hwnd]:
                try:
                    with _get(ui, 6, (W.HWND,), h) as root, _get(root, 8, (C.c_int, C.c_void_p, C.c_void_p), 4, both.ptr, wanted.ptr) as found:
                        for i in range(_number(found, 3) if found else 0):
                            with _get(found, 4, (C.c_int,), i) as e:
                                kind = KINDS.get(_number(e, 53))
                                if not kind:
                                    continue
                                r = W.RECT()
                                e.call(75, (C.POINTER(W.RECT),), C.byref(r))
                                if r.right - r.left < 3 or r.bottom - r.top < 3:
                                    continue
                                out.append([kind, _text(e, 55), r.left, r.top, r.right - r.left, r.bottom - r.top, bool(_number(e, 60)), bool(_number(e, 67))])
                                if len(out) >= limit:
                                    return out
                except ComError:                                         # the window has just closed
                    continue
    return out


def _describe(e: Com) -> list:
    return [KINDS.get(_number(e, 21), "other"), _text(e, 23), bool(_number(e, 35))] if e else ["", "", False]


def at(x: int, y: int) -> list:
    """[kind, name, password] of what lies under a point."""
    with apartment(), _automation() as ui, _get(ui, 7, (W.POINT,), W.POINT(x, y)) as e:
        return _describe(e)


def focused() -> list:
    """[kind, name, password] of what receives the keyboard."""
    with apartment(), _automation() as ui, _get(ui, 8) as e:
        return _describe(e)


def selected(hwnd: int = 0, limit: int = 12000) -> str:
    """The text you have selected in the program in front, if it tells Windows. Nothing is pressed or copied for this."""
    with apartment(), _automation() as ui, _get(ui, 6, (W.HWND,), hwnd) if hwnd else _get(ui, 8) as e:
        if not e or _number(e, 35):                                       # never from a password field
            return ""
        with _get(e, 16, (C.c_int,), 10014) as anything:
            if not anything:
                return ""
            out = []
            with anything.query("{32EBA289-3583-42C9-9C59-3B6D9A1E9B6A}") as text, _get(text, 5) as ranges:
                for i in range(_number(ranges, 3) if ranges else 0):
                    with _get(ranges, 4, (C.c_int,), i) as r:
                        p = C.c_void_p()
                        r.call(12, (C.c_int, PVP), limit, C.byref(p))
                        try:
                            out.append(C.wstring_at(p) if p.value else "")
                        finally:
                            _ole.SysFreeString(p)
            return "\n".join(out).replace("\r\n", "\n").replace("\r", "\n").strip()[:limit]
