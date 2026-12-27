"""JARVIS's side of the helper process: starts it on demand, gives its memory back when the PC needs it, survives it crashing."""
from __future__ import annotations

import itertools
import json
import os
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

from ..log import log


TIGHT, FULL = 78, 88                                # percent of the PC's memory in use: from here the helper sleeps, from here it ends
DROWSY = 45                                         # seconds after which Windows may have moved parts of it out of memory


class HelperError(Exception):
    pass


class Reply:
    """Result of one request. Use wait(), or pass a callback when sending."""

    def __init__(self, callback=None):
        self._event = threading.Event()
        self.header: dict = {}
        self.data = b""
        self._callback = callback

    def _set(self, header, data):
        self.header, self.data = header, data
        self._event.set()
        if self._callback:
            self._callback(self)

    @property
    def error(self) -> str | None:
        return self.header.get("error")

    def wait(self, timeout: float) -> "Reply":
        if not self._event.wait(timeout):
            raise HelperError("the speech helper did not answer in time")
        if self.error:
            raise HelperError(self.error)
        return self


def tie_to_parent(proc: subprocess.Popen, job=None):
    """A job object makes Windows end the other process even if JARVIS itself is killed. Keep the returned handle."""
    import ctypes as C
    from ctypes import wintypes as W
    k = C.WinDLL("kernel32")
    k.CreateJobObjectW.restype = W.HANDLE
    k.SetInformationJobObject.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD]
    k.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
    if job is None:
        job = k.CreateJobObjectW(None, None)
        info = (C.c_ubyte * 144)()
        C.c_uint32.from_buffer(info, 16).value = 0x2000                    # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k.SetInformationJobObject(job, 9, info, 144)
    k.AssignProcessToJobObject(job, int(proc._handle))
    return job


class Helper:
    def __init__(self, models: Path, idle_seconds: float = 240):
        self.models, self.idle_seconds = models, idle_seconds
        self._ids = itertools.count(1)
        self._lock = threading.RLock()
        self._pending: dict[int, Reply] = {}
        self._proc: subprocess.Popen | None = None
        self._job = None
        self.last_used = time.monotonic()
        self.warmed: set[str] = set()
        self.asleep = False
        self.needed = False                                              # "Hey Jarvis" is on: it may sleep but must not end
        self._woken: dict[str, float] = {}

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self.running else None

    def _start(self):
        exe = sys.executable
        if os.name == "nt" and exe.lower().endswith("python.exe") and os.path.exists(exe[:-10] + "pythonw.exe"):
            exe = exe[:-10] + "pythonw.exe"
        flags = 0x08000000 if os.name == "nt" else 0                      # no console window
        self._proc = subprocess.Popen([exe, "-m", "jarvis.worker", str(self.models)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, creationflags=flags)
        if os.name == "nt":
            self._job = tie_to_parent(self._proc, self._job)
        self.warmed.clear()
        self._woken.clear()
        self.asleep = False
        threading.Thread(target=self._reader, args=(self._proc,), name="helper-replies", daemon=True).start()
        log.info("speech helper started (pid %s)", self._proc.pid)

    def _reader(self, proc):
        try:
            while True:
                head = proc.stdout.read(4)
                if len(head) < 4:
                    break
                h = json.loads(proc.stdout.read(struct.unpack("<I", head)[0]))
                data = proc.stdout.read(h["n"]) if h.get("n") else b""
                if "ready" in h:
                    self.warmed.add(h["ready"])
                    log.info("%s ready in %d ms", h["ready"], h["ms"])
                if "heard" not in h:
                    self.last_used = time.monotonic()
                r = self._pending.pop(h.get("id"), None)
                if r:
                    r._set(h, data)
        except (OSError, ValueError):
            pass
        with self._lock:
            if self._proc is proc:
                self._proc = None
            waiting, self._pending = self._pending, {}
        for r in waiting.values():
            r._set({"error": "the speech helper stopped unexpectedly"}, b"")

    def send(self, header: dict, payload: bytes = b"", callback=None, expect: bool = True, use: bool = True) -> Reply:
        """use=False: background work that does not count as somebody using the helper."""
        r = Reply(callback)
        with self._lock:
            if use:
                self.last_used = time.monotonic()
                if expect:
                    self.asleep = False
            if not self.running:
                self._start()
            i = next(self._ids)
            if expect:
                self._pending[i] = r
            header = {**header, "id": i, "n": len(payload)}
            h = json.dumps(header).encode()
            try:
                self._proc.stdin.write(struct.pack("<I", len(h)) + h)
                if payload:
                    self._proc.stdin.write(payload)
                self._proc.stdin.flush()
            except OSError as e:
                self._pending.pop(i, None)
                raise HelperError("the speech helper stopped") from e
        return r

    # -- requests
    def warm(self, what: str, voice: str = "") -> None:
        """Loads a part, or wakes it: a tiny trial run brings back what Windows has moved out of memory, while you are still speaking."""
        now = time.monotonic()
        if what not in self.warmed or not self.running or self.asleep or now - self._woken.get(what, -DROWSY) >= DROWSY:
            self._woken[what] = now
            self.send({"op": "warm", "what": what, "voice": voice})

    def transcribe(self, pcm: bytes, rate: int, timeout: float = 40, plain: bool = False) -> dict:
        return self.send({"op": "stt", "rate": rate, "plain": plain}, pcm).wait(timeout).header

    def hear(self, pcm: bytes, callback) -> None:
        """Like transcribe, but without waiting for it."""
        self.send({"op": "stt", "rate": 16000}, pcm, callback)

    def listen(self, pcm: bytes, callback) -> None:
        """Compares a little sound with "Hey Jarvis"."""
        self.send({"op": "wake"}, pcm, callback, use=False)

    def unecho(self, mic: bytes, played: bytes, new: bool, callback) -> None:
        """Takes what was being played out of what the microphone heard. new: the two have been lined up afresh."""
        self.send({"op": "unecho", "mic": len(mic), "new": new}, mic + played, callback)

    def document(self, path: str, page: int = 1, timeout: float = 60) -> str:
        return self.send({"op": "document", "path": path, "page": page}).wait(timeout).header["text"]

    def speak(self, text: str, voice: str, speed: float, group: int, callback) -> None:
        self.send({"op": "tts", "text": text, "voice": voice, "speed": speed, "group": group}, callback=callback)

    def cancel(self, group: int) -> None:
        if self.running:
            self.send({"op": "cancel", "group": group}, expect=False)

    def chess(self, raw: bytes, w: int, h: int, my_color: str = "", side_to_move: str = "", seconds: float = 1.5, fen: str = "", timeout: float = 45) -> dict:
        return self.send({"op": "chess", "w": w, "h": h, "my_color": my_color, "side_to_move": side_to_move, "seconds": seconds, "fen": fen}, raw).wait(timeout).header

    def ocr(self, raw: bytes, w: int, h: int, timeout: float = 25) -> list:
        return self.send({"op": "ocr", "w": w, "h": h}, raw).wait(timeout).header["lines"]

    def controls(self, window: int, timeout: float = 12) -> list:
        return self.send({"op": "ui", "what": "listing", "args": [window]}).wait(timeout).header["found"]

    def element_at(self, x: int, y: int, timeout: float = 5) -> list:
        return self.send({"op": "ui", "what": "at", "args": [x, y]}).wait(timeout).header["found"]

    def focused(self, timeout: float = 5) -> list:
        return self.send({"op": "ui", "what": "focused", "args": []}).wait(timeout).header["found"]

    def selected(self, timeout: float = 3) -> str:
        return self.send({"op": "ui", "what": "selected", "args": []}).wait(timeout).header["found"]

    # -- lifetime
    @property
    def idle(self) -> bool:
        return (self.needed or not self._pending) and time.monotonic() - self.last_used > self.idle_seconds

    def rest_if_idle(self, memory_in_use: int) -> bool:
        """After a quiet spell the helper stays ready as long as the PC has memory to spare: loading it again takes seconds. Returns True when nothing is left running."""
        if not self.running:
            return True
        if self.idle and memory_in_use >= FULL and not self.needed:
            log.info("speech helper idle and memory is short (%d percent in use): ending it", memory_in_use)
            self.stop()
            return True
        if self.idle and memory_in_use >= TIGHT and not self.asleep:
            log.info("speech helper idle and memory is getting short (%d percent in use): putting it to sleep", memory_in_use)
            self.sleep()
        return False

    def sleep(self) -> None:
        """Lets Windows give the helper's memory to other programs. It stays loaded."""
        import ctypes as C
        with self._lock:
            if self.running:
                k = C.WinDLL("kernel32")
                k.SetProcessWorkingSetSize.argtypes = [C.c_void_p, C.c_size_t, C.c_size_t]
                k.SetProcessWorkingSetSize(int(self._proc._handle), C.c_size_t(-1).value, C.c_size_t(-1).value)
                self.asleep = True

    def stop(self) -> None:
        with self._lock:
            p, self._proc = self._proc, None
        if p and p.poll() is None:
            try:
                p.stdin.close()
                p.wait(1.0)
            except (OSError, subprocess.TimeoutExpired):
                p.kill()
        self.warmed.clear()
