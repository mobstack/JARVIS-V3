"""Local text recognition with the engine built into Windows 10 and 11. Pictures never leave the PC.

The engine is a Windows Runtime component, called here through its binary interface so that no extra packages are needed.
"""
from __future__ import annotations

import ctypes as C
import time
from ctypes import wintypes as W

from .api import GUID
from .com import Com, ComError

_co = None
VP, PVP, U32 = C.c_void_p, C.POINTER(C.c_void_p), C.c_uint32


def _runtime():
    global _co
    if _co is None:
        _co = C.WinDLL("combase")
        _co.WindowsCreateString.argtypes = [W.LPCWSTR, U32, PVP]
        _co.WindowsDeleteString.argtypes = [VP]
        _co.WindowsGetStringRawBuffer.argtypes, _co.WindowsGetStringRawBuffer.restype = [VP, C.POINTER(U32)], VP
        _co.RoGetActivationFactory.argtypes, _co.RoGetActivationFactory.restype = [VP, C.POINTER(GUID), PVP], C.c_long
        _co.RoInitialize(1)
    return _co


def _factory(name: str, iid: str) -> Com:
    co, s, out = _runtime(), VP(), Com()
    co.WindowsCreateString(name, len(name), C.byref(s))
    hr = co.RoGetActivationFactory(s, C.byref(GUID(iid)), C.byref(out.ptr))
    co.WindowsDeleteString(s)
    if hr < 0:
        raise ComError(hr, name)
    return out


def _get(obj: Com, slot: int) -> Com:
    out = Com()
    obj.call(slot, (PVP,), C.byref(out.ptr))
    return out


def _string(obj: Com, slot: int) -> str:
    co, s, n = _runtime(), VP(), U32()
    obj.call(slot, (PVP,), C.byref(s))
    p = co.WindowsGetStringRawBuffer(s, C.byref(n))
    text = C.wstring_at(p, n.value) if p and n.value else ""
    co.WindowsDeleteString(s)
    return text


def recognise(bgra: bytes, w: int, h: int) -> list[str]:
    """Lines of text in reading order."""
    from .gdip import scaled
    with _factory("Windows.Media.Ocr.OcrEngine", "{5BFFA85A-3384-3540-9940-699120D428A8}") as statics:
        limit = U32()
        statics.call(6, (C.POINTER(U32),), C.byref(limit), where="MaxImageDimension")
        engine = _get(statics, 10)                                         # from the languages in the user's profile
    if not engine:
        raise RuntimeError("Windows has no text recognition language installed (Settings, Time & language, Language)")
    k = min(2.0, limit.value / max(w, h))                                   # small print is read much better when enlarged
    ow, oh = int(w * k), int(h * k)
    buf = C.create_string_buffer(bgra, len(bgra))
    canvas = scaled(C.cast(buf, VP), w, h, (0, 0, w, h), ow, oh)
    data = canvas.pixels()
    canvas.close()
    del buf
    with engine:
        with _factory("Windows.Security.Cryptography.CryptographicBuffer", "{320B7E22-3CB0-4CDF-8663-1D28910065EB}") as cb:
            ibuf = Com()
            cb.call(9, (U32, C.c_char_p, PVP), len(data), data, C.byref(ibuf.ptr), where="CreateFromByteArray")
        with ibuf, _factory("Windows.Graphics.Imaging.SoftwareBitmap", "{DF0385DB-672F-4A9D-806E-C2442F343E86}") as sb:
            bmp = Com()
            sb.call(10, (VP, C.c_int, C.c_int, C.c_int, C.c_int, PVP), ibuf.ptr, 87, ow, oh, 2, C.byref(bmp.ptr), where="CreateCopyWithAlphaFromBuffer")
        with bmp:
            op = Com()
            engine.call(6, (VP, PVP), bmp.ptr, C.byref(op.ptr), where="RecognizeAsync")
            with op, op.query("{00000036-0000-0000-C000-000000000046}") as info:
                state, end = C.c_int(), time.monotonic() + 20
                while True:
                    info.call(7, (C.POINTER(C.c_int),), C.byref(state), where="Status")
                    if state.value or time.monotonic() > end:
                        break
                    time.sleep(0.01)
                if state.value != 1:
                    raise RuntimeError(f"text recognition did not finish (state {state.value})")
                result = _get(op, 8)
    out = []
    with result, _get(result, 6) as lines:
        n = U32()
        lines.call(7, (C.POINTER(U32),), C.byref(n))
        for i in range(n.value):
            line = Com()
            lines.call(6, (U32, PVP), i, C.byref(line.ptr))
            with line:
                out.append(_string(line, 7))
    return out
