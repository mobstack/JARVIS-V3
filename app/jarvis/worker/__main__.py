"""Helper process for the heavy work: hearing, speaking, reading text and chessboards.

It starts when the talk key goes down and is ended after a few idle minutes, so the models'
memory is given back to Windows completely. The resident JARVIS process never loads them.

Messages on stdin and stdout: 4-byte length, JSON header, then header["n"] raw bytes.
"""
from __future__ import annotations

import json
import os
import queue
import struct
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")                       # each extra thread would cost 30 MB


def _private_channel():
    """Moves our messages to private handles and points standard input and output at nothing.

    Windows serialises calls on a pipe: while one thread waits for the next message, any library that merely
    looks at standard input as it loads (NumPy and the speech engine both do) would freeze until that message came.
    """
    if sys.platform == "win32":
        import ctypes
        import msvcrt
        for fd in (0, 1):
            msvcrt.setmode(fd, os.O_BINARY)
    source, sink = os.fdopen(os.dup(0), "rb"), os.fdopen(os.dup(1), "wb")
    nothing = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1):
        os.dup2(nothing, fd)
    if sys.platform == "win32":
        k = ctypes.WinDLL("kernel32")
        k.SetStdHandle.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        for which in (0xFFFFFFF6, 0xFFFFFFF5, 0xFFFFFFF4):             # standard input, output, error
            k.SetStdHandle(which, msvcrt.get_osfhandle(nothing))
    return source, sink


_out_lock = threading.Lock()
_in = _out = None


def send(header: dict, payload: bytes = b"") -> None:
    header["n"] = len(payload)
    h = json.dumps(header).encode()
    with _out_lock:
        _out.write(struct.pack("<I", len(h)) + h + payload)
        _out.flush()


def receive():
    head = _in.read(4)
    if len(head) < 4:
        return None, b""
    h = json.loads(_in.read(struct.unpack("<I", head)[0]))
    return h, (_in.read(h["n"]) if h.get("n") else b"")


class Lane(threading.Thread):
    """Runs one kind of job at a time, in order. Speaking never delays hearing."""

    def __init__(self, name):
        super().__init__(name=name, daemon=True)
        self.jobs: queue.Queue = queue.Queue()
        self.start()

    def run(self):
        while True:
            fn, h, data = self.jobs.get()
            t = time.perf_counter()
            try:
                fn(h, data, t)
            except Exception as e:                                      # reported to JARVIS, which decides what to say
                send({"id": h.get("id"), "error": f"{type(e).__name__}: {e}"})


class Worker:
    def __init__(self, models: Path):
        self.models, self.engines = models, models.parent / "engines"
        self.ears = self.voice = self.reader = self.name = self.echo = None
        self.before = 0.0
        self.cancelled: set = set()
        self.hear, self.speak, self.see, self.touch, self.call = Lane("hear"), Lane("speak"), Lane("see"), Lane("touch"), Lane("call")

    # -- loading on demand
    def _ears(self):
        if self.ears is None:
            from .speech import Ears
            self.ears = Ears(self.models / "ears")
        return self.ears

    def _voice(self, kind):
        if self.voice is None or self.voice.kind != kind:
            from .speech import Voice
            self.voice = None
            self.voice = Voice(kind, self.models / ("voice-studio" if kind == "studio" else "voice-swift"))
        return self.voice

    # -- jobs
    def _reader(self):
        if self.reader is None:
            from .board import BoardReader
            self.reader = BoardReader()
        return self.reader

    def warm(self, h, data, t):
        if h["what"] == "ears":
            self._ears().wake()
        elif h["what"] == "voice":
            self._voice(h["voice"]).wake()
        else:
            from ..chessplay import advice                              # noqa: F401  (the import is the slow part)
            self._reader()
        send({"id": h.get("id"), "ready": h["what"], "ms": _ms(t)})

    def stt(self, h, data, t):
        ears = self._ears()
        loaded = _ms(t)
        text = ears.transcribe(data, h["rate"], h.get("plain", False))
        send({"id": h["id"], "text": text, "ms": _ms(t), "load_ms": loaded})

    def _name(self):
        if self.name is None:
            from .speech import Name
            self.name = Name(self.models / "wake")
        return self.name

    def wake(self, h, data, t):
        send({"id": h["id"], "heard": self._name().heard(data)})

    def unecho(self, h, data, t):
        """Microphone sound without JARVIS's own voice: the first h["mic"] bytes were heard while the rest was being played."""
        import numpy as np
        from .echo import Echo, at_16k
        if h["new"] or self.echo is None:
            self.echo, self.before = Echo(), 0.0
            self._name().restart()
        mic, ref = (np.frombuffer(b, np.int16).astype(np.float32) / 32768 for b in (data[:h["mic"]], data[h["mic"]:]))
        left = self.echo.clean(mic, at_16k(ref, self.before, len(mic)))
        self.before = float(ref[-1])
        send({"id": h["id"], "word": self._name().over_him(left)}, (np.clip(left, -1, 1) * 32767).astype("<i2").tobytes())

    def document(self, h, data, t):
        from .documents import read
        try:
            send({"id": h["id"], "text": read(h["path"], h["page"])})
        except ImportError:
            send({"id": h["id"], "error": "the part that reads PDF files is missing. Running Install JARVIS again adds it"})
        except ValueError as e:                                         # said as it is, without the name of the error
            send({"id": h["id"], "error": str(e)})

    def tts(self, h, data, t):
        if h["group"] in self.cancelled:
            send({"id": h["id"], "cancelled": True})
            return
        pcm, rate = self._voice(h["voice"]).say(h["text"], h.get("speed", 1.0))
        if h["group"] in self.cancelled:
            pcm = b""
        send({"id": h["id"], "rate": rate, "ms": _ms(t)}, pcm)

    def chess(self, h, data, t):
        """Reads the board in a screenshot (or takes a FEN), checks it is legal, and consults Stockfish."""
        from ..chessplay.advice import advise
        from ..chessplay.engine import start
        engine = start(self.engines)                                    # gets going while the board is being read
        try:
            if h.get("fen"):
                a = advise(self.engines, h["seconds"], fen=h["fen"], my_color=h["my_color"], engine=engine)
            else:
                import numpy as np
                r = self._reader().read(np.frombuffer(data, np.uint8).reshape(h["h"], h["w"], 4)[..., :3])
                if r is None:
                    send({"id": h["id"], "status": "no_board", "ms": _ms(t)})
                    return
                seen = _ms(t)
                a = advise(self.engines, h["seconds"], {"grid": r.grid, "confidence": r.confidence, "second": r.second, "highlights": r.highlights}, h["my_color"], h["side_to_move"], engine=engine)
                a |= {"x": float(r.board.x), "y": float(r.board.y), "square": float(r.board.square), "read_ms": seen}
        finally:
            engine.discard()
        send({"id": h["id"], "ms": _ms(t), **a})

    def ocr(self, h, data, t):
        from ..win.ocr import recognise
        lines = recognise(data, h["w"], h["h"])
        send({"id": h["id"], "lines": lines, "ms": _ms(t)})

    def ui(self, h, data, t):
        """What a window contains, what lies under a point, what has the keyboard."""
        from ..win import elements
        send({"id": h["id"], "found": getattr(elements, h["what"])(*h["args"]), "ms": _ms(t)})

    def run(self):
        lanes = {"wake": (self.call, self.wake), "unecho": (self.call, self.unecho), "document": (self.see, self.document), "ui": (self.touch, self.ui), "stt": (self.hear, self.stt), "tts": (self.speak, self.tts), "chess": (self.see, self.chess), "ocr": (self.see, self.ocr)}
        while True:
            h, data = receive()
            if h is None or h["op"] == "exit":
                return
            if h["op"] == "warm":
                {"ears": self.hear, "voice": self.speak}.get(h["what"], self.see).jobs.put((self.warm, h, data))
            elif h["op"] == "cancel":
                self.cancelled.add(h["group"])
                if len(self.cancelled) > 500:
                    self.cancelled = set(sorted(self.cancelled)[-100:])
            elif h["op"] in lanes:
                lane, fn = lanes[h["op"]]
                lane.jobs.put((fn, h, data))


def _ms(t: float) -> int:
    return int((time.perf_counter() - t) * 1000)


if __name__ == "__main__":
    _in, _out = _private_channel()
    if sys.platform == "win32":
        from ..win.api import make_dpi_aware
        make_dpi_aware()                                                # places on the screen in real pixels
    Worker(Path(sys.argv[1])).run()
    os._exit(0)
