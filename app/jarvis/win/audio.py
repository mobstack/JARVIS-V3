"""Microphone and speakers through WASAPI, the native Windows audio interface.

Recorder  opens the microphone when told to, and closes it when told to. There is no other code
          path in JARVIS that can open it. It is used while the talk key is held and, only if you
          switch on "Hey Jarvis", by wake.py all the time.
Player    plays the voice in short pieces, and goes silent within a few milliseconds of stop().
"""
from __future__ import annotations

import array
import collections
import ctypes as C
import threading
import time
from ctypes import wintypes as W
from dataclasses import dataclass

from ..log import log
from .api import GUID
from .com import Com, ComError, apartment, create, ole32

ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
IID_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
IID_CLIENT = "{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}"
IID_CAPTURE = "{C8ADBD64-E71E-48A0-A4DE-185C395CD317}"
IID_RENDER = "{F294ACFC-3146-4483-A7BF-ADDCA7C260E2}"
IID_VOLUME = "{87CE5498-68D6-44E5-9215-6DA47EF883D8}"
IID_ENDPOINT_VOLUME = "{5CDF2C82-841E-4546-9722-0CF74078229A}"

RENDER, CAPTURE = 0, 1
AUTOCONVERT = 0x80000000 | 0x08000000             # let Windows resample to and from our format
HNS = 10_000_000                                  # 100-nanosecond units per second
MIC_RATE = 16_000


class WAVEFORMATEX(C.Structure):
    _pack_ = 1
    _fields_ = [("wFormatTag", W.WORD), ("nChannels", W.WORD), ("nSamplesPerSec", W.DWORD), ("nAvgBytesPerSec", W.DWORD),
                ("nBlockAlign", W.WORD), ("wBitsPerSample", W.WORD), ("cbSize", W.WORD)]


class PROPERTYKEY(C.Structure):
    _fields_ = [("fmtid", GUID), ("pid", W.DWORD)]


class PROPVARIANT(C.Structure):
    _fields_ = [("vt", W.WORD), ("r1", W.WORD), ("r2", W.WORD), ("r3", W.WORD), ("ptr", C.c_void_p), ("pad", C.c_void_p)]


class AudioError(Exception):
    """Message is written for the user."""

    def __init__(self, message: str, code: int = 0):
        super().__init__(message)
        self.code = code


@dataclass
class Recording:
    pcm: bytes                                     # 16 kHz, mono, 16-bit
    seconds: float
    peak: float                                    # 0..1


def _pcm16(rate: int) -> WAVEFORMATEX:
    return WAVEFORMATEX(1, 1, rate, rate * 2, 2, 16, 0)


def _device(flow: int, device_id: str = "") -> Com:
    with create(ENUMERATOR, IID_ENUMERATOR) as e:
        dev = Com()
        if device_id:
            try:
                e.call(5, (W.LPCWSTR, C.POINTER(C.c_void_p)), device_id, C.byref(dev.ptr), where="GetDevice")
                state = W.DWORD()
                dev.call(6, (C.POINTER(W.DWORD),), C.byref(state), where="GetState")
                if state.value == 1:
                    return dev
                dev.release()
            except ComError:
                pass                               # the chosen device is gone: use the default one
        e.call(4, (C.c_int, C.c_int, C.POINTER(C.c_void_p)), flow, 0, C.byref(dev.ptr), where="GetDefaultAudioEndpoint")
        return dev


def _activate(dev: Com, iid: str) -> Com:
    out = Com()
    dev.call(3, (C.POINTER(GUID), W.DWORD, C.c_void_p, C.POINTER(C.c_void_p)), C.byref(GUID(iid)), 0x17, None, C.byref(out.ptr), where="Activate")
    return out


def _open(flow: int, device_id: str, rate: int, buffer_seconds: float) -> tuple[Com, int]:
    with _device(flow, device_id) as dev:
        client = _activate(dev, IID_CLIENT)
    try:
        fmt = _pcm16(rate)
        client.call(3, (C.c_int, W.DWORD, C.c_longlong, C.c_longlong, C.c_void_p, C.c_void_p),
                    0, AUTOCONVERT, int(buffer_seconds * HNS), 0, C.byref(fmt), None, where="Initialize")
        frames = W.UINT()
        client.call(4, (C.POINTER(W.UINT),), C.byref(frames), where="GetBufferSize")
        return client, frames.value
    except ComError:
        client.release()
        raise


def _service(client: Com, iid: str) -> Com:
    out = Com()
    client.call(14, (C.POINTER(GUID), C.POINTER(C.c_void_p)), C.byref(GUID(iid)), C.byref(out.ptr), where="GetService")
    return out


def microphone_blocked() -> bool:
    """True when Windows privacy settings keep desktop apps away from the microphone."""
    import winreg
    base = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    for root, sub in ((winreg.HKEY_LOCAL_MACHINE, base), (winreg.HKEY_CURRENT_USER, base), (winreg.HKEY_CURRENT_USER, base + r"\NonPackaged")):
        try:
            with winreg.OpenKey(root, sub) as k:
                if winreg.QueryValueEx(k, "Value")[0] == "Deny":
                    return True
        except OSError:
            pass
    return False


def explain(e: ComError, mic: bool) -> str:
    what = "microphone" if mic else "speakers"
    if mic and (e.hr == 0x80070005 or microphone_blocked()):
        return "Windows is blocking the microphone. Open Settings, Privacy, Microphone, and allow desktop apps."
    return {
        0x80070490: f"I can't find any {what}. Is it plugged in and enabled?",
        0x88890004: f"The {what} was disconnected.",
        0x8889000A: f"Another application has exclusive use of the {what}.",
        0x88890010: "The Windows audio service isn't running.",
        0x8889000F: f"Windows could not start the {what}. Check it isn't disabled in Sound settings.",
    }.get(e.hr, f"The {what} could not be opened (0x{e.hr:08X}).")


def _level(pcm: bytes) -> float:
    """Loudness 0..1 from a sparse sample, cheap enough for every packet."""
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) & ~1])
    s = a[::7]
    if not s:
        return 0.0
    rms = (sum(v * v for v in s) / len(s)) ** 0.5 / 32768
    return min(1.0, (rms * 9) ** 0.65) if rms > 0.0008 else 0.0


class Recorder:
    """start() opens the microphone, stop() closes it and returns what was said."""

    def __init__(self, on_live=None, on_error=None, on_chunk=None, pace: float = 0.012):
        """on_chunk: gets the sound piece by piece; nothing is kept then."""
        self.on_live, self.on_error, self.on_chunk, self.pace = on_live, on_error, on_chunk, pace
        self.level = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._data = bytearray()
        self._error: AudioError | None = None
        self.opened_ms = 0.0

    @property
    def active(self) -> bool:
        return self._thread is not None

    def start(self, device_id: str = "") -> None:
        if self._thread:
            return
        self._stop.clear()
        self._data = bytearray()
        self._error = None
        self.level = 0.0
        self._thread = threading.Thread(target=self._run, args=(device_id,), name="microphone", daemon=True)
        self._thread.start()

    def stop(self) -> Recording:
        """Raises AudioError if the microphone could not be used."""
        t, self._thread = self._thread, None
        self._stop.set()
        if t:
            t.join(1.5)
        self.level = 0.0
        if self._error and not self._data:
            raise self._error
        pcm = bytes(self._data)
        self._data = bytearray()
        a = array.array("h")
        a.frombytes(pcm[: len(pcm) & ~1])
        return Recording(pcm, len(pcm) / 2 / MIC_RATE, (max(max(a), -min(a)) / 32768) if a else 0.0)

    def _run(self, device_id):
        t0 = time.perf_counter()
        try:
            with apartment():
                client, _ = _open(CAPTURE, device_id, MIC_RATE, 0.5)
                with client, _service(client, IID_CAPTURE) as cap:
                    client.call(10, where="Start")
                    self.opened_ms = (time.perf_counter() - t0) * 1000
                    if self.on_live:
                        self.on_live()
                    try:
                        while not self._stop.wait(self.pace):
                            self._drain(cap)
                        self._drain(cap)           # what was said up to the moment of release
                    finally:
                        client.call(11, where="Stop")
        except ComError as e:
            self._error = AudioError(explain(e, True), e.hr)
            log.warning("microphone: %s", e)
            if self.on_error:
                self.on_error(self._error)

    def _drain(self, cap: Com):
        n, data, frames, flags = W.UINT(), C.c_void_p(), W.UINT(), W.DWORD()
        while True:
            cap.call(5, (C.POINTER(W.UINT),), C.byref(n), where="GetNextPacketSize")
            if not n.value:
                return
            cap.call(3, (C.POINTER(C.c_void_p), C.POINTER(W.UINT), C.POINTER(W.DWORD), C.c_void_p, C.c_void_p),
                     C.byref(data), C.byref(frames), C.byref(flags), None, None, where="GetBuffer")
            size = frames.value * 2
            chunk = bytes(size) if flags.value & 2 or not data.value else C.string_at(data, size)
            cap.call(4, (W.UINT,), frames.value, where="ReleaseBuffer")
            if self.on_chunk:
                self.on_chunk(chunk)
                continue
            self._data += chunk
            self.level = max(_level(chunk), self.level * 0.82)


class Player:
    """Queue of voice fragments, played back to back.

    prepare() opens the speakers early and feeds them silence: many Bluetooth, HDMI and USB outputs
    swallow the first half second after waking up, and that must not be the start of a sentence.
    """

    BUFFER = 0.20
    PATIENCE = 25.0                                # a prepared stream that is never used closes itself

    def __init__(self, on_started=None, on_finished=None, on_fragment=None):
        self.on_started, self.on_finished, self.on_fragment = on_started, on_finished, on_fragment
        self.on_play = None                        # fn(piece, rate, samples written before it, when it will be heard)
        self.volume = 1.0
        self.level = 0.0
        self.speaking = False                      # real voice queued or being heard, as opposed to prepared silence
        self._cv = threading.Condition()
        self._queue: collections.deque = collections.deque()
        self._thread: threading.Thread | None = None
        self._ended = False
        self._epoch = 0                            # raised by stop(); a running thread leaves when it changes

    def _ensure_thread(self, rate):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, args=(self._epoch, rate), name="voice", daemon=True)
            self._thread.start()

    def prepare(self, rate: int) -> None:
        with self._cv:
            if self._thread is None:
                self._ended = False
            self._ensure_thread(rate)

    def feed(self, pcm: bytes, rate: int, tag=None) -> None:
        """tag is handed to on_fragment at the moment this fragment starts to be heard."""
        with self._cv:
            self._ended, self.speaking = False, True
            self._queue.append((pcm, rate, tag))
            self._ensure_thread(rate)
            self._cv.notify_all()

    def finish(self) -> None:
        """No more fragments are coming; on_finished fires when the queue has been heard."""
        with self._cv:
            self._ended = True
            idle = self._thread is None
            self._cv.notify_all()
        if idle:
            self.speaking = False
            if self.on_finished:
                self.on_finished()

    def stop(self) -> None:
        """Silence now."""
        with self._cv:
            self._epoch += 1
            self._queue.clear()
            self._ended, self._thread, self.speaking = True, None, False
            self._cv.notify_all()
        self.level = 0.0

    def _run(self, epoch, rate):
        try:
            with apartment():
                while rate and self._epoch == epoch:
                    rate = self._stream(epoch, rate)
        except ComError as e:
            log.warning("speakers: %s", e)
        with self._cv:
            natural = self._epoch == epoch
            if natural:
                self._queue.clear()
                self._thread, self.speaking = None, False
            ended = self._ended
        self.level = 0.0
        if natural and ended and self.on_finished:
            self.on_finished()

    def _stream(self, epoch, rate) -> int:
        """Plays every fragment of one sample rate. Returns the next rate, or 0 when there is nothing left to play."""
        client, size = _open(RENDER, "", rate, self.BUFFER)
        with client, _service(client, IID_RENDER) as out, _service(client, IID_VOLUME) as vol:
            pad, ptr = W.UINT(), C.c_void_p()
            vol.call(3, (C.c_float, C.c_void_p), max(0.0, min(1.0, self.volume)), None, where="SetMasterVolume")
            pcm, pos, written, marks, running = b"", 0, 0, collections.deque(), False
            idle_since, following = time.monotonic(), 0
            try:
                while self._epoch == epoch:
                    client.call(6, (C.POINTER(W.UINT),), C.byref(pad), where="GetCurrentPadding")
                    heard = written - pad.value
                    while marks and marks[0][0] <= heard:                    # what is being heard right now, not what was queued
                        _, level, tag, first = marks.popleft()
                        self.level = level
                        if first and self.on_fragment:
                            self.on_fragment(tag)
                    first, tag = False, None
                    if pos >= len(pcm) - 1:
                        with self._cv:
                            nxt = self._queue[0] if self._queue else None
                            if nxt and nxt[1] == rate:
                                self._queue.popleft()
                            elif nxt:
                                following, nxt = nxt[1], None                # other rate: let this stream run dry first
                            elif self._ended:
                                following = -1
                        if nxt:
                            pcm, pos, first, tag = nxt[0], 0, True, nxt[2]
                    room = size - pad.value
                    if pos < len(pcm) - 1 and room > 0:
                        n = min(room, (len(pcm) - pos) // 2, rate // 40)
                        piece, real = pcm[pos:pos + n * 2], True
                        pos += n * 2
                        idle_since = time.monotonic()
                    elif pos >= len(pcm) - 1 and not following and pad.value < rate // 12:
                        if time.monotonic() - idle_since > self.PATIENCE:
                            return 0
                        n = min(room, rate // 50)                            # nothing to say yet: keep the device awake with a little silence
                        piece, real = bytes(n * 2), False
                    else:
                        if following and pad.value == 0:
                            return max(0, following)
                        time.sleep(0.008)
                        continue
                    out.call(3, (W.UINT, C.POINTER(C.c_void_p)), n, C.byref(ptr), where="GetBuffer")
                    C.memmove(ptr, piece, n * 2)
                    out.call(4, (W.UINT, W.DWORD), n, 0, where="ReleaseBuffer")
                    marks.append((written, _level(piece) if real else 0.0, tag, first))
                    if self.on_play:
                        self.on_play(piece, rate, written, time.perf_counter() + pad.value / rate)
                    written += n
                    if first and self.on_started:
                        self.on_started()
                    if not running:
                        client.call(10, where="Start")
                        running = True
                return 0
            finally:
                try:
                    client.call(11, where="Stop")
                except ComError:
                    pass


# ---- system volume and device lists -------------------------------------------

def system_volume(level: float | None = None, mute: bool | None = None) -> tuple[float, bool]:
    """Reads, and optionally sets, the main Windows volume (0..1)."""
    with apartment(), _device(RENDER) as dev, _activate(dev, IID_ENDPOINT_VOLUME) as v:
        if level is not None:
            v.call(7, (C.c_float, C.c_void_p), max(0.0, min(1.0, level)), None, where="SetMasterVolumeLevelScalar")
        if mute is not None:
            v.call(14, (W.BOOL, C.c_void_p), mute, None, where="SetMute")
        now, m = C.c_float(), W.BOOL()
        v.call(9, (C.POINTER(C.c_float),), C.byref(now), where="GetMasterVolumeLevelScalar")
        v.call(15, (C.POINTER(W.BOOL),), C.byref(m), where="GetMute")
        return now.value, bool(m.value)


def devices(flow: int = CAPTURE) -> list[tuple[str, str]]:
    """[(device id, friendly name)] of the active devices."""
    out = []
    key = PROPERTYKEY(GUID("{A45C254E-DF1C-4EFD-8020-67D146A850E0}"), 14)
    try:
        with apartment(), create(ENUMERATOR, IID_ENUMERATOR) as e:
            col = Com()
            e.call(3, (C.c_int, W.DWORD, C.POINTER(C.c_void_p)), flow, 1, C.byref(col.ptr), where="EnumAudioEndpoints")
            with col:
                n = W.UINT()
                col.call(3, (C.POINTER(W.UINT),), C.byref(n))
                for i in range(n.value):
                    dev = Com()
                    col.call(4, (W.UINT, C.POINTER(C.c_void_p)), i, C.byref(dev.ptr))
                    with dev:
                        p = C.c_void_p()
                        dev.call(5, (C.POINTER(C.c_void_p),), C.byref(p))
                        ident = C.wstring_at(p.value)
                        ole32.CoTaskMemFree(p)
                        store, var = Com(), PROPVARIANT()
                        dev.call(4, (W.DWORD, C.POINTER(C.c_void_p)), 0, C.byref(store.ptr))
                        with store:
                            store.call(5, (C.POINTER(PROPERTYKEY), C.POINTER(PROPVARIANT)), C.byref(key), C.byref(var))
                        out.append((ident, C.wstring_at(var.ptr) if var.vt == 31 and var.ptr else "Audio device"))
                        ole32.PropVariantClear(C.byref(var))
    except ComError as e:
        log.warning("device list: %s", e)
    return out
