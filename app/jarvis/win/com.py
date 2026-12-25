"""Calls COM objects through ctypes: enough for the Windows audio and OCR interfaces."""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W

from .api import GUID, ole32

ole32.CoInitializeEx.argtypes, ole32.CoInitializeEx.restype = [C.c_void_p, W.DWORD], C.c_long
ole32.CoCreateInstance.argtypes = [C.POINTER(GUID), C.c_void_p, W.DWORD, C.POINTER(GUID), C.POINTER(C.c_void_p)]
ole32.CoCreateInstance.restype = C.c_long
ole32.CoTaskMemFree.argtypes, ole32.CoTaskMemFree.restype = [C.c_void_p], None


class ComError(OSError):
    def __init__(self, hr: int, where: str = ""):
        self.hr = hr & 0xFFFFFFFF
        super().__init__(f"{where or 'COM call'} failed (0x{self.hr:08X})")


class Com:
    """An owned interface pointer. call(index, argtypes, *args) invokes one vtable slot and checks the result."""

    def __init__(self, ptr=None):
        self.ptr = C.c_void_p(ptr) if ptr else C.c_void_p()

    def __bool__(self):
        return bool(self.ptr.value)

    def slot(self, index: int, argtypes=(), restype=C.c_long):
        table = C.cast(self.ptr, C.POINTER(C.POINTER(C.c_void_p)))[0]
        return C.WINFUNCTYPE(restype, C.c_void_p, *argtypes)(table[index])

    def call(self, index: int, argtypes=(), *args, where: str = ""):
        hr = self.slot(index, argtypes)(self.ptr, *args)
        if hr < 0:
            raise ComError(hr, where)
        return hr

    def query(self, iid: str) -> "Com":
        out = Com()
        self.call(0, (C.POINTER(GUID), C.POINTER(C.c_void_p)), C.byref(GUID(iid)), C.byref(out.ptr), where="QueryInterface")
        return out

    def release(self):
        if self.ptr.value:
            self.slot(2, (), C.c_ulong)(self.ptr)
            self.ptr = C.c_void_p()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()


def create(clsid: str, iid: str) -> Com:
    out = Com()
    hr = ole32.CoCreateInstance(C.byref(GUID(clsid)), None, 0x17, C.byref(GUID(iid)), C.byref(out.ptr))
    if hr < 0:
        raise ComError(hr, "CoCreateInstance")
    return out


class apartment:
    """with apartment(): ... initialises COM for the current thread."""

    def __enter__(self):
        self.hr = ole32.CoInitializeEx(None, 0)            # multithreaded
        return self

    def __exit__(self, *exc):
        if self.hr >= 0:
            ole32.CoUninitialize()
