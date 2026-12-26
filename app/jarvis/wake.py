"""Talking without the key: waits for "Hey Jarvis". Off unless switched on in Settings.

The microphone is then open all the time. Sound is compared with one phrase on this PC and forgotten after two seconds.
Silence is not even compared, which keeps the processor idle. What follows the phrase is recorded until you stop speaking, or say "over".
"""
from __future__ import annotations

import array
import collections
import re
import threading
import time

from .log import log
from .win.audio import MIC_RATE, Recorder

STEP = MIC_RATE // 10 * 2                            # bytes in a tenth of a second
BACK = 18                                            # tenths kept from before the phrase was noticed, so that nothing said is lost


def loudness(pcm: bytes) -> float:
    a = array.array("h")
    a.frombytes(pcm)
    s = a[::5]
    return (sum(v * v for v in s) / max(1, len(s))) ** 0.5 / 32768


_KEEP = re.compile(r"^(?:(?:hey )?jarvis\W+)?(?:is|was|are|isn't|when is|when's|when does|when will|tell me when)\b.{0,40}$|"
                   r"\b(?:turn|move|come|hand|take|roll|flip|go|think|fall|pull|switch|get|look|bend|knock|bring|carry)(?: it| that| this| them| me)?$|\b(?:start|left|all|it's|that's)$", re.I)
OVER = re.compile(r"\bover[\s.!?]*$", re.I)


def without_over(text: str) -> str:
    """Removes the "over" that only meant "I have finished", but not the one in "is the game over"."""
    m = re.search(r"([\s,.;:!?-]*)\bover[\s.!?]*$", text, re.I)
    if not m or not m.start() or not re.search(r"[,.;:!?-]", m.group(1)) and _KEEP.search(text[:m.start()]):
        return text
    return text[:m.start()] + (m.group(1).strip()[:1].replace(",", "") or ".")


class WakeWord:
    def __init__(self, helper, busy, on_called, on_heard, on_error, recorder=Recorder):
        """busy() is True while he must not react. on_called(): the phrase was heard. on_heard(pcm or None): the whole request, None if nothing came."""
        self.helper, self.busy, self.on_called, self.on_heard = helper, busy, on_called, on_heard
        self.recorder = recorder(on_error=on_error, on_chunk=self._chunk, pace=0.05)
        self.level = 0.0
        self.on = False
        self._lock = threading.Lock()
        self._reset()

    def _reset(self):
        self._rest, self._back, self._said = b"", collections.deque(maxlen=BACK), None
        self._levels, self._peak = collections.deque(maxlen=40), 0.0
        self._checked, self._checking, self._ended = 0, False, -99
        self._floor, self._open, self._loud, self._quiet, self._after = 0.004, 0, 0, 0, 0

    def start(self, device: str = "") -> None:
        if not self.on:
            self._reset()
            self.on = True
            self.recorder.start(device)

    def stop(self) -> None:
        if self.on:
            self.on = False
            try:
                self.recorder.stop()
            except Exception as e:
                log.info("wake word: %s", e)
            self._reset()

    @property
    def hearing(self) -> bool:
        return self._said is not None

    def cancel(self) -> None:
        with self._lock:
            self._said = None

    def _chunk(self, pcm: bytes) -> None:                                # on the microphone's own thread
        self._rest += pcm
        while len(self._rest) >= STEP:
            piece, self._rest = self._rest[:STEP], self._rest[STEP:]
            self._tenth(piece)

    def _tenth(self, piece: bytes) -> None:
        v = loudness(piece)
        self._floor = max(0.0008, min(v, self._floor * 1.02) if v < self._floor * 3 else self._floor * 1.004)     # the room's own noise, followed slowly
        loud = v > max(0.0035, self._floor * 2.2)
        self._levels.append(v)
        with self._lock:
            said, why, check = self._said, "", False
            if said is not None:
                said.append(piece)
                self._peak = max(self._peak, v)
                room = sorted(self._levels)[len(self._levels) // 6]      # a fan or a street is steady; speech rises well above it and has gaps
                loud = v > max(0.0035, room * 2, self._peak * 0.15)
                self.level = min(1.0, (v * 9) ** 0.65)
                self._after += 1
                self._loud += loud
                self._quiet = 0 if loud else self._quiet + 1
                if self._quiet >= (9 if self._loud > 4 else 40) or self._after > 200:
                    why = "silence" if self._quiet >= 9 else "the limit"
                    self._said = None
                else:                                                    # at a short pause, and now and then if the room is never quiet, he checks for "over"
                    check = not self._checking and self._loud > 2 and (self._quiet == 3 or self._after - self._checked >= 8 and self._quiet == 0)
                    if check:
                        self._checking, self._checked = True, self._after
                        tail = b"".join(said[-30:])
        if said is not None:
            if why:
                self._finish(said, why)
            elif check:
                try:
                    self.helper.hear(tail, lambda reply, mine=said, at=self._after: self._is_over(reply, mine, at))
                except Exception as e:
                    log.info("wake word: %s", e)
            return
        before = list(self._back)[-3:]
        self._back.append(piece)
        if self.busy():
            self._open = 0
            return
        if loud:
            piece = piece if self._open else b"".join(before) + piece
            self._open = 12
        if self._open:
            self._open -= 1
            self._ask(piece)

    def _finish(self, said: list, why: str) -> None:
        self.level = 0.0
        log.info("listened for %.1f s, until %s", self._after / 10, why)
        self.on_heard(b"".join(said))

    def _is_over(self, reply, said: list, at: int) -> None:              # on the helper's reply thread
        with self._lock:
            self._checking = False
            if self._said is not said:
                return
            if not OVER.search(reply.header.get("text", "")):
                self._ended = -99
                return
            if self._quiet < 2 and at - self._ended > 20:                # "move it over there" is not the end: in a noisy room it must be the last word twice
                self._ended = at
                return
            self._said = None
        self._finish(said, "over")

    def _ask(self, piece: bytes) -> None:
        try:
            self.helper.listen(piece, self._answer)
        except Exception as e:
            log.info("wake word: %s", e)
            time.sleep(0.2)

    def _answer(self, reply) -> None:                                    # on the helper's reply thread
        if not reply.header.get("heard") or self.busy():
            return
        with self._lock:
            if self._said is not None or not self.on:
                return
            self._said, self._loud, self._quiet, self._after = list(self._back), 0, 0, 0
            self._peak = max(list(self._levels)[-8:], default=0.0)
            self._checked, self._checking, self._ended = 0, False, -99
        log.info("wake word heard")
        self.on_called()
