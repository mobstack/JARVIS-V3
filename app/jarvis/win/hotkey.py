"""Global hold-to-talk.

The key press comes from RegisterHotKey, which Windows delivers in any application, even when
JARVIS has no window open. The release is read with GetAsyncKeyState, and only while the key is
down. There is deliberately no keyboard hook: a hook would see every keystroke you type, adds
latency to all of them, and Windows silently removes hooks that respond slowly.
"""
from __future__ import annotations

import ctypes as C
import time

from ..log import log
from . import api

VK = {f"f{i}": 0x6F + i for i in range(1, 25)}
VK.update({chr(c).lower(): c for c in range(0x41, 0x5B)})
VK.update({str(d): 0x30 + d for d in range(10)})
VK.update({
    "space": 0x20, "tab": 0x09, "enter": 0x0D, "backspace": 0x08, "esc": 0x1B, "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "pause": 0x13, "scrolllock": 0x91,
    "capslock": 0x14, "numlock": 0x90, "printscreen": 0x2C, "menu": 0x5D, "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD,
    "\\": 0xDC, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF, "num*": 0x6A, "num+": 0x6B, "num-": 0x6D, "num.": 0x6E, "num/": 0x6F,
})
VK.update({f"num{d}": 0x60 + d for d in range(10)})
MODS = {"ctrl": api.MOD_CONTROL, "alt": api.MOD_ALT, "shift": api.MOD_SHIFT, "win": api.MOD_WIN}
ALONE_OK = {f"f{i}" for i in range(1, 25)} | {"pause", "scrolllock", "insert", "menu", "printscreen"} | {k for k in VK if k.startswith("num")}


def parse(text: str) -> tuple[int, int]:
    """'F5' or 'ctrl+alt+j' -> (modifiers, virtual key). Raises ValueError with a readable reason."""
    parts = [p.strip().lower() for p in text.replace(" ", "").split("+") if p.strip()] if text != "+" else []
    mods, keys = 0, []
    for p in parts:
        if p in MODS:
            mods |= MODS[p]
        elif p in VK:
            keys.append(p)
        else:
            raise ValueError(f"unknown key '{p}'")
    if len(keys) != 1:
        raise ValueError("choose one main key, optionally with Ctrl, Alt, Shift or Win")
    if not mods and keys[0] not in ALONE_OK:
        raise ValueError(f"'{keys[0]}' on its own would stop you typing it; add Ctrl, Alt or Shift")
    if keys[0] == "f12" and not mods:
        raise ValueError("Windows reserves F12 for debuggers")
    return mods, VK[keys[0]]


def pretty(text: str) -> str:
    names = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win", "pageup": "Page Up", "pagedown": "Page Down", "scrolllock": "Scroll Lock"}
    return " + ".join(names.get(p, p.upper() if len(p) <= 3 else p.capitalize()) for p in text.lower().replace(" ", "").split("+") if p)


def key_down(vk: int) -> bool:
    return bool(api.GetAsyncKeyState(vk) & 0x8000)


def send_keys(events: list[tuple[int, bool]]) -> None:
    """[(vk, is_down), ...]"""
    arr = (api.INPUT * len(events))()
    for i, (vk, down) in enumerate(events):
        arr[i].type = api.INPUT_KEYBOARD
        ext = api.KEYEVENTF_EXTENDEDKEY if vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3) else 0
        arr[i].ki = api.KEYBDINPUT(vk, api.MapVirtualKeyW(vk, 0), ext | (0 if down else api.KEYEVENTF_KEYUP), 0, 0)
    api.SendInput(len(arr), arr, C.sizeof(api.INPUT))


class PushToTalk:
    POLL_MS = 10
    TAP_SECONDS = 0.25                      # shorter than this is a tap, not speech
    LIMIT_SECONDS = 90                      # a jammed key must not record for ever

    def __init__(self, host, on_press, on_release, on_tap=None, name: str = "push-to-talk", first_id: int = 1):
        """on_release(held_seconds) is called for real speech, on_tap() for a quick tap."""
        self.host, self.on_press, self.on_release, self.on_tap = host, on_press, on_release, on_tap
        self.pass_taps = True
        self.keys: dict[int, tuple[int, int, str]] = {}
        self.active: int | None = None
        self.latched = False                # True when Windows hides the key state from us (an administrator window has focus)
        self._t0 = 0.0
        self._timer = None
        self.name, self.first_id = name, first_id
        self._next = host.handlers.get(api.WM_HOTKEY)          # a second set of keys, for dictation, shares the window
        host.handlers[api.WM_HOTKEY] = self._hotkey

    def bind(self, *combos: str) -> dict[str, str]:
        """Replaces the bindings. Returns {combo: reason} for each one that could not be set."""
        self.unbind()
        failed = {}
        for i, text in enumerate((c for c in combos if c), self.first_id - 1):
            try:
                mods, vk = parse(text)
            except ValueError as e:
                failed[text] = str(e)
                continue
            if api.RegisterHotKey(self.host.hwnd, i + 1, mods | api.MOD_NOREPEAT, vk):
                self.keys[i + 1] = (mods, vk, text)
            else:
                e = C.get_last_error()
                failed[text] = "another application is already using it" if e == api.ERROR_HOTKEY_ALREADY_REGISTERED else f"Windows refused it (error {e})"
        log.info("%s bound: %s%s", self.name, ", ".join(k[2] for k in self.keys.values()) or "none", f"; failed: {failed}" if failed else "")
        return failed

    def unbind(self) -> None:
        for i in self.keys:
            api.UnregisterHotKey(self.host.hwnd, i)
        self.keys.clear()

    @property
    def held(self) -> bool:
        return self.active is not None

    def _hotkey(self, wp, lp):
        if wp not in self.keys:
            return self._next(wp, lp) if self._next else None
        if self.active is not None:
            if self.latched:                # second press ends a latched recording
                self._finish()
            return 0
        self.active, self._t0 = wp, time.perf_counter()
        self.latched = not key_down(self.keys[wp][1])
        self.on_press()
        self._timer = self.host.every(self.POLL_MS, self._poll)
        return 0

    def _poll(self):
        if self.active is None:
            return
        held = time.perf_counter() - self._t0
        if held > self.LIMIT_SECONDS or (not self.latched and not key_down(self.keys[self.active][1])):
            self._finish()

    def _finish(self):
        i, self.active = self.active, None
        self.host.cancel(self._timer)
        held = time.perf_counter() - self._t0
        if held < self.TAP_SECONDS and not self.latched:
            if self.on_tap:
                self.on_tap()
            if self.pass_taps:
                self._forward_tap(i)
        else:
            self.on_release(held)

    def _forward_tap(self, i):
        """A quick tap still reaches the application underneath, so F5 keeps refreshing web pages."""
        mods, vk, text = self.keys.get(i, (0, 0, ""))
        if mods or not vk:
            return
        api.UnregisterHotKey(self.host.hwnd, i)
        send_keys([(vk, True), (vk, False)])
        self.host.after(80, lambda: i in self.keys and api.RegisterHotKey(self.host.hwnd, i, mods | api.MOD_NOREPEAT, vk))
