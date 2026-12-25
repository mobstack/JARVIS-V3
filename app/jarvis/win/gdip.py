"""Antialiased drawing with GDI+, which ships with Windows. Used for the overlay, tray icon, settings and JPEGs."""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
from functools import lru_cache

from . import api
from .api import GUID

_g = C.WinDLL("gdiplus")
F = C.c_float
VP = C.c_void_p


class _Startup(C.Structure):
    _fields_ = [("version", W.UINT), ("callback", VP), ("no_thread", W.BOOL), ("no_codecs", W.BOOL)]


class RectF(C.Structure):
    _fields_ = [("x", F), ("y", F), ("w", F), ("h", F)]


class _EncoderParameter(C.Structure):
    _fields_ = [("guid", GUID), ("count", W.ULONG), ("type", W.ULONG), ("value", VP)]


class _EncoderParameters(C.Structure):
    _fields_ = [("count", W.UINT), ("param", _EncoderParameter)]


_token = C.c_size_t()
_g.GdiplusStartup(C.byref(_token), C.byref(_Startup(1, None, False, False)), None)
_ARGS = {
    "GdipCreateBitmapFromScan0": (C.c_int, C.c_int, C.c_int, C.c_int, VP, C.POINTER(VP)), "GdipGetImageGraphicsContext": (VP, C.POINTER(VP)),
    "GdipCreateSolidFill": (W.DWORD, C.POINTER(VP)), "GdipCreatePen1": (W.DWORD, F, C.c_int, C.POINTER(VP)), "GdipGraphicsClear": (VP, W.DWORD),
    "GdipSetPenLineCap197819": (VP, C.c_int, C.c_int, C.c_int), "GdipFillEllipse": (VP, VP, F, F, F, F), "GdipDrawEllipse": (VP, VP, F, F, F, F),
    "GdipDrawArc": (VP, VP, F, F, F, F, F, F), "GdipDrawLine": (VP, VP, F, F, F, F), "GdipCreatePath": (C.c_int, C.POINTER(VP)),
    "GdipAddPathArc": (VP, F, F, F, F, F, F), "GdipClosePathFigure": (VP,), "GdipFillPath": (VP, VP, VP), "GdipDrawPath": (VP, VP, VP),
    "GdipFillRectangle": (VP, VP, F, F, F, F), "GdipCreateFontFamilyFromName": (W.LPCWSTR, VP, C.POINTER(VP)), "GdipCreateFont": (VP, F, C.c_int, C.c_int, C.POINTER(VP)),
    "GdipCreateStringFormat": (C.c_int, W.WORD, C.POINTER(VP)), "GdipStringFormatGetGenericTypographic": (C.POINTER(VP),), "GdipCloneStringFormat": (VP, C.POINTER(VP)),
    "GdipSetStringFormatFlags": (VP, C.c_int), "GdipSetStringFormatAlign": (VP, C.c_int), "GdipSetStringFormatLineAlign": (VP, C.c_int), "GdipSetStringFormatTrimming": (VP, C.c_int),
    "GdipMeasureString": (VP, W.LPCWSTR, C.c_int, VP, C.POINTER(RectF), VP, C.POINTER(RectF), C.POINTER(C.c_int), C.POINTER(C.c_int)),
    "GdipDrawString": (VP, W.LPCWSTR, C.c_int, VP, C.POINTER(RectF), VP, VP), "GdipSetSmoothingMode": (VP, C.c_int), "GdipSetTextRenderingHint": (VP, C.c_int),
    "GdipSetPixelOffsetMode": (VP, C.c_int), "GdipSetInterpolationMode": (VP, C.c_int), "GdipCreateHICONFromBitmap": (VP, C.POINTER(W.HICON)),
    "GdipSaveImageToStream": (VP, VP, C.POINTER(GUID), VP), "GdipDrawImageRectRectI": (VP, VP, *([C.c_int] * 8), C.c_int, VP, VP, VP),
    "GdipSetClipRect": (VP, F, F, F, F, C.c_int), "GdipResetClip": (VP,), "GdipSetCompositingMode": (VP, C.c_int),
}
for _n, _a in _ARGS.items():
    getattr(_g, _n).argtypes = _a
for _n in ("GdipDeleteBrush", "GdipDeletePen", "GdipDeletePath", "GdipDeleteGraphics", "GdipDisposeImage", "GdipDeleteFont", "GdipDeleteFontFamily", "GdipDeleteStringFormat"):
    getattr(_g, _n).argtypes = (VP,)

PARGB, RGB32 = 0x000E200B, 0x00022009
JPEG = GUID("{557CF401-1A04-11D3-9A73-0000F81EF32E}")
PNG = GUID("{557CF406-1A04-11D3-9A73-0000F81EF32E}")
_QUALITY = GUID("{1D5BE4B5-FA4A-452D-9CDD-5DB35105E7EB}")


@lru_cache(maxsize=48)
def _brush(argb: int):
    p = VP()
    _g.GdipCreateSolidFill(argb & 0xFFFFFFFF, C.byref(p))
    return p


@lru_cache(maxsize=48)
def _pen(argb: int, width: float, round_caps: bool):
    p = VP()
    _g.GdipCreatePen1(argb & 0xFFFFFFFF, width, 2, C.byref(p))
    if round_caps:
        _g.GdipSetPenLineCap197819(p, 2, 2, 0)
    return p


@lru_cache(maxsize=24)
def _font(name: str, px: float, bold: bool):
    for candidate in (name, "Segoe UI", "Tahoma", "Arial", "Liberation Sans", "DejaVu Sans"):
        fam = VP()
        if _g.GdipCreateFontFamilyFromName(candidate, None, C.byref(fam)) == 0:
            f = VP()
            ok = _g.GdipCreateFont(fam, px, 1 if bold else 0, 2, C.byref(f)) == 0
            _g.GdipDeleteFontFamily(fam)
            if ok:
                return f
    return VP()


@lru_cache(maxsize=16)
def _format(align: int, valign: int, wrap: bool, ellipsis: bool):
    base, f = VP(), VP()
    _g.GdipStringFormatGetGenericTypographic(C.byref(base))
    _g.GdipCloneStringFormat(base, C.byref(f))
    _g.GdipSetStringFormatFlags(f, 0x0800 | (0x2000 if wrap else 0x1000))        # measure trailing spaces; whole lines only / no wrap
    _g.GdipSetStringFormatAlign(f, align)
    _g.GdipSetStringFormatLineAlign(f, valign)
    _g.GdipSetStringFormatTrimming(f, 4 if ellipsis else 0)
    return f


class Canvas:
    """A 32-bit picture with drawing methods. Coordinates are real pixels."""

    def __init__(self, w: int, h: int, alpha: bool = True):
        self.w, self.h = max(1, int(w)), max(1, int(h))
        bi = api.BITMAPINFOHEADER(C.sizeof(api.BITMAPINFOHEADER), self.w, -self.h, 1, 32, 0, 0, 0, 0, 0, 0)
        self.bits = VP()
        self.dc = api.CreateCompatibleDC(None)
        self.bmp = api.CreateDIBSection(self.dc, C.byref(bi), 0, C.byref(self.bits), None, 0)
        self._old = api.SelectObject(self.dc, self.bmp)
        self.img, self.g = VP(), VP()
        _g.GdipCreateBitmapFromScan0(self.w, self.h, self.w * 4, PARGB if alpha else RGB32, self.bits, C.byref(self.img))
        _g.GdipGetImageGraphicsContext(self.img, C.byref(self.g))
        _g.GdipSetSmoothingMode(self.g, 4)
        _g.GdipSetPixelOffsetMode(self.g, 4)
        _g.GdipSetTextRenderingHint(self.g, 4 if alpha else 5)                    # greyscale over glass, ClearType on solid windows

    def close(self):
        if self.g.value:
            _g.GdipDeleteGraphics(self.g)
            _g.GdipDisposeImage(self.img)
            api.SelectObject(self.dc, self._old)
            api.DeleteObject(self.bmp)
            api.DeleteDC(self.dc)
            self.g = VP()

    def clear(self, argb: int = 0):
        _g.GdipGraphicsClear(self.g, argb)

    def rect(self, x, y, w, h, argb):
        _g.GdipFillRectangle(self.g, _brush(argb), x, y, w, h)

    def round(self, x, y, w, h, r, fill=None, stroke=None, width=1.0):
        r = min(r, w / 2, h / 2)
        p = VP()
        _g.GdipCreatePath(0, C.byref(p))
        d = max(0.01, 2 * r)
        for ax, ay, start in ((x, y, 180), (x + w - d, y, 270), (x + w - d, y + h - d, 0), (x, y + h - d, 90)):
            _g.GdipAddPathArc(p, ax, ay, d, d, start, 90)
        _g.GdipClosePathFigure(p)
        if fill is not None:
            _g.GdipFillPath(self.g, _brush(fill), p)
        if stroke is not None:
            _g.GdipDrawPath(self.g, _pen(stroke, width, False), p)
        _g.GdipDeletePath(p)

    def disc(self, cx, cy, r, argb):
        _g.GdipFillEllipse(self.g, _brush(argb), cx - r, cy - r, 2 * r, 2 * r)

    def ring(self, cx, cy, r, width, argb):
        _g.GdipDrawEllipse(self.g, _pen(argb, width, False), cx - r, cy - r, 2 * r, 2 * r)

    def arc(self, cx, cy, r, width, start, sweep, argb):
        _g.GdipDrawArc(self.g, _pen(argb, width, True), cx - r, cy - r, 2 * r, 2 * r, start, sweep)

    def line(self, x1, y1, x2, y2, width, argb):
        _g.GdipDrawLine(self.g, _pen(argb, width, True), x1, y1, x2, y2)

    def clip(self, x=None, y=0, w=0, h=0):
        _g.GdipResetClip(self.g) if x is None else _g.GdipSetClipRect(self.g, x, y, w, h, 0)

    def text(self, s, x, y, w, h, argb, size, *, bold=False, font="Segoe UI", align=0, valign=0, wrap=False, ellipsis=True):
        if s:
            _g.GdipDrawString(self.g, s, len(s), _font(font, size, bold), C.byref(RectF(x, y, w, h)), _format(align, valign, wrap, ellipsis), _brush(argb))

    def measure(self, s, size, *, bold=False, font="Segoe UI", width=100000.0, height=100000.0, wrap=False) -> tuple[float, float]:
        if not s:
            return 0.0, 0.0
        box = RectF()
        _g.GdipMeasureString(self.g, s, len(s), _font(font, size, bold), C.byref(RectF(0, 0, width, height)), _format(0, 0, wrap, False), C.byref(box), None, None)
        return box.w, box.h

    def pixels(self) -> bytes:
        api.GdiFlush()
        return C.string_at(self.bits, self.w * self.h * 4)

    def icon(self):
        h = W.HICON()
        _g.GdipCreateHICONFromBitmap(self.img, C.byref(h))
        return h

    def to_layered(self, hwnd, x, y, alpha=255):
        api.GdiFlush()
        api.UpdateLayeredWindow(hwnd, None, C.byref(W.POINT(int(x), int(y))), C.byref(W.SIZE(self.w, self.h)), self.dc,
                                C.byref(W.POINT(0, 0)), 0, C.byref(api.BLENDFUNCTION(0, 0, int(alpha), api.AC_SRC_ALPHA)), api.ULW_ALPHA)

    def to_dc(self, dc, x=0, y=0):
        api.GdiFlush()
        api.BitBlt(dc, x, y, self.w, self.h, self.dc, 0, 0, api.SRCCOPY)

    def encode(self, kind: GUID = PNG, quality: int = 85) -> bytes:
        return encode_image(self.img, kind, quality)


def encode_image(img, kind: GUID = JPEG, quality: int = 85) -> bytes:
    from .com import Com, ole32
    ole32.CreateStreamOnHGlobal.argtypes = [W.HGLOBAL, W.BOOL, C.POINTER(VP)]
    ole32.GetHGlobalFromStream.argtypes = [VP, C.POINTER(W.HGLOBAL)]
    s = Com()
    ole32.CreateStreamOnHGlobal(None, True, C.byref(s.ptr))
    q = C.c_long(quality)
    params = _EncoderParameters(1, _EncoderParameter(_QUALITY, 1, 4, C.cast(C.byref(q), VP)))
    try:
        rc = _g.GdipSaveImageToStream(img, s.ptr, C.byref(kind), C.byref(params) if kind is JPEG else None)
        if rc:
            raise OSError(f"image encoding failed (GDI+ status {rc})")
        end = C.c_ulonglong()
        s.call(5, (C.c_longlong, W.DWORD, C.POINTER(C.c_ulonglong)), 0, 2, C.byref(end))         # IStream::Seek to the end gives the size
        h = W.HGLOBAL()
        ole32.GetHGlobalFromStream(s.ptr, C.byref(h))
        p = api.GlobalLock(h)
        try:
            return C.string_at(p, end.value)
        finally:
            api.GlobalUnlock(h)
    finally:
        s.release()


def scaled(bits, w: int, h: int, box, out_w: int, out_h: int) -> Canvas:
    """Resamples the region `box` (x, y, w, h) of a BGRX buffer into a new Canvas."""
    src = VP()
    _g.GdipCreateBitmapFromScan0(w, h, w * 4, RGB32, bits, C.byref(src))
    out = Canvas(out_w, out_h, alpha=False)
    _g.GdipSetInterpolationMode(out.g, 7)                                                           # high-quality bicubic
    _g.GdipSetCompositingMode(out.g, 1)
    _g.GdipDrawImageRectRectI(out.g, src, 0, 0, out_w, out_h, *[int(v) for v in box], 2, None, None, None)
    _g.GdipDisposeImage(src)
    return out
