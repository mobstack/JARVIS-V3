"""API keys, the calendar address and the mail password live in Windows Credential Manager, encrypted for your Windows account. Never in a file or in the code."""
from __future__ import annotations

import ctypes as C
import os
from ctypes import wintypes as W

_ENV = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY", "openrouter": "OPENROUTER_API_KEY"}


class _CREDENTIAL(C.Structure):
    _fields_ = [("Flags", W.DWORD), ("Type", W.DWORD), ("TargetName", W.LPWSTR), ("Comment", W.LPWSTR), ("LastWritten", W.FILETIME),
                ("CredentialBlobSize", W.DWORD), ("CredentialBlob", C.c_void_p), ("Persist", W.DWORD), ("AttributeCount", W.DWORD),
                ("Attributes", C.c_void_p), ("TargetAlias", W.LPWSTR), ("UserName", W.LPWSTR)]


def _api():
    a = C.WinDLL("advapi32", use_last_error=True)
    a.CredWriteW.argtypes, a.CredWriteW.restype = [C.POINTER(_CREDENTIAL), W.DWORD], W.BOOL
    a.CredReadW.argtypes, a.CredReadW.restype = [W.LPCWSTR, W.DWORD, W.DWORD, C.POINTER(C.POINTER(_CREDENTIAL))], W.BOOL
    a.CredDeleteW.argtypes, a.CredDeleteW.restype = [W.LPCWSTR, W.DWORD, W.DWORD], W.BOOL
    a.CredFree.argtypes = [C.c_void_p]
    return a


def load(provider: str) -> str:
    a, p = _api(), C.POINTER(_CREDENTIAL)()
    if a.CredReadW(f"JARVIS/{provider}", 1, 0, C.byref(p)):
        try:
            return C.string_at(p.contents.CredentialBlob, p.contents.CredentialBlobSize).decode("utf-8", "replace")
        finally:
            a.CredFree(p)
    return os.environ.get(_ENV.get(provider, ""), "") if provider in _ENV else ""


def save(provider: str, key: str) -> None:
    a, key = _api(), key.strip()
    if not key:
        a.CredDeleteW(f"JARVIS/{provider}", 1, 0)
        return
    raw = key.encode()
    buf = C.create_string_buffer(raw, len(raw))
    c = _CREDENTIAL(Type=1, TargetName=f"JARVIS/{provider}", Comment="Used by JARVIS", CredentialBlobSize=len(raw),
                    CredentialBlob=C.cast(buf, C.c_void_p), Persist=2, UserName="JARVIS")
    if not a.CredWriteW(C.byref(c), 0):
        raise C.WinError(C.get_last_error())
