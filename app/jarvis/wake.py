"""Talking without the key: waits for "Hey Jarvis". Off unless switched on in Settings.

The microphone is then open all the time. Sound is compared with one phrase on this PC and forgotten after two seconds.
Silence is not even compared, which keeps the processor idle. What follows the phrase is recorded until you stop speaking, or say "over".
After an answer you can go on without the phrase for a few seconds. While he speaks, his own voice is taken out of the sound and he listens for "stop".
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


_ENOUGH = re.compile(r"\b(stop|be quiet|shut up|that's enough)\b", re.I)
_HEY = re.compile(r"\b(?:hey|hi|okay|ok),? (?:[jgy]|ch|tr)[ae]r?v[ie](?:s|ce|se)\b", re.I)


def wants_silence(text: str, own: str) -> str:
    """"stop", "listen" (he was called by name) or "". own: what he is saying himself, which the microphone hears too."""
    own = own.lower()
    if _HEY.search(text) and "jarvis" not in own:
        return "stop" if _ENOUGH.search(text) else "listen"
    m = _ENOUGH.search(text)
    word = m.group(1).lower().split()[-1] if m else ""
    return "stop" if m and not re.search(r"\b" + ("sto" if word == "stop" else word), own) else ""       # "Stockfish" and "the bus stops" sound like it


class WakeWord:
    SETTLE = 3                                       # tenths after his last word before he listens again

    def __init__(self, helper, busy, on_called, on_heard, on_error, recorder=Recorder, talking=lambda: False, on_lapse=lambda: None, on_over_him=lambda text: None):
        """busy() is True while he must not react. on_called(): the phrase was heard. on_heard(pcm or None): the whole request, None if nothing came.
        talking(): he is speaking. on_over_him(text): somebody spoke meanwhile. on_lapse(): nobody went on after invite()."""
        self.talking, self.on_lapse, self.on_over_him = talking, on_lapse, on_over_him
        self.unnamed = False                         # the last request came without his name, after invite()
        self._voice = 0.0                            # how loud you were in the last request
        self._sound = threading.Lock()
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
        self._invited = self._settle = self._run = 0
        self._in_talk, self._clean, self._since, self._recent = False, b"", 0, collections.deque(maxlen=3)
        with self._sound:
            self._played, self._rate, self._start, self._from, self._at = bytearray(), 0, 0.0, 0, None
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
            self._said, self._invited = None, 0

    def invite(self, seconds: float = 6) -> None:
        """For a few seconds you can go on without saying his name."""
        with self._lock:
            if self.on and self._said is None:
                self._invited, self._settle, self._run = int(seconds * 10), self.SETTLE, 0

    def _begin(self, unnamed: bool) -> None:                             # with the lock held
        self._said, self._loud, self._quiet, self._after = list(self._back), 0, 0, 0
        self._peak = max(list(self._levels)[-8:], default=0.0)
        self._checked, self._checking, self._ended = 0, False, -99
        self._invited, self.unnamed = 0, unnamed

    def _chunk(self, pcm: bytes) -> None:                                # on the microphone's own thread
        self._rest += pcm
        while len(self._rest) >= STEP:
            piece, self._rest = self._rest[:STEP], self._rest[STEP:]
            self._tenth(piece)

    def _tenth(self, piece: bytes) -> None:
        if self._said is None and self.talking():
            self._over_him(piece)
            return
        self._in_talk = False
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
                if self._quiet >= (9 if self._loud > 4 or self.unnamed else 40) or self._after > 200:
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
        busy, lapsed, begun = self.busy(), False, False
        with self._lock:
            invited = self._invited
            if invited and self._settle:
                self._settle -= 1
                self._back.clear()                                       # the end of his own voice
            elif invited:
                self._invited -= 1
                lapsed = not self._invited
                if not busy:
                    self._run = self._run + 1 if loud and v > self._voice * 0.3 else 0       # a television across the room is quieter than you
                    begun = self._run >= 2
                    if begun:
                        self._begin(True)
                        lapsed = False
        if begun:
            log.info("went on without the wake word")
            self.on_called()
            return
        if lapsed:
            self.on_lapse()
        if busy or invited:
            self._open = 0
            return
        if loud:
            piece = piece if self._open else b"".join(before) + piece
            self._open = 12
        if self._open:
            self._open -= 1
            self._ask(piece)

    def _finish(self, said: list, why: str) -> None:
        self.level, self._voice = 0.0, self._peak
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
            self._begin(False)
        log.info("wake word heard")
        self.on_called()

    # ---------------------------------------------------------------- while he speaks
    def played(self, piece: bytes, rate: int, before: int, when: float) -> None:
        """From the player: this piece will be heard at the given moment."""
        if self.on:
            with self._sound:
                if not before or rate != self._rate:
                    self._played, self._rate, self._start, self._from, self._at = bytearray(), rate, when - before / rate, before, None
                self._played += piece
                extra = len(self._played) // 2 - rate * 3
                if extra > 0:                                            # nobody is reading along
                    del self._played[:extra * 2]
                    self._from += extra

    def _playing(self) -> tuple[bytes, bool] | None:
        """The tenth of a second being played now. It runs a little ahead of the microphone, never behind; from then on both are counted, not timed."""
        with self._sound:
            if not self._rate:
                return None
            n = self._rate // 10
            now = int((time.perf_counter() - self._start) * self._rate) - n
            new = self._at is None or abs(now - self._at) > 6 * n     # a short hold-up of a busy PC is made up for
            if new:
                self._at = now
            i = self._at - self._from
            piece = bytes(2 * max(0, min(n, -i))) + bytes(self._played[2 * max(0, i): 2 * max(0, i + n)])
            self._at += n
            if i > 0:
                del self._played[:2 * i]
                self._from += i
            return piece.ljust(2 * n, b"\0"), new

    def _over_him(self, piece: bytes) -> None:
        fresh, self._in_talk = not self._in_talk, True
        self._back.clear()
        if fresh:
            self._clean, self._since, self._checking = b"", 0, False
            self._recent.clear()
        now = self._playing()
        if now:
            try:
                self.helper.unecho(piece, now[0], now[1] or fresh, self._cleaned)
            except Exception as e:
                log.info("wake word: %s", e)

    def _cleaned(self, reply) -> None:                                   # on the helper's reply thread
        if not self._in_talk or not reply.data:
            return
        self._clean = (self._clean + reply.data)[-16 * STEP:]
        word = reply.header.get("word")
        if word:                                                         # the small model is better at a single word, his real hearing at several
            self.on_over_him("stop" if word == "STOP" else "hey jarvis")
        self._recent.append(loudness(reply.data))
        self._since += 1
        if self._checking or self._since < 10 or max(self._recent) < 0.004:
            return
        self._checking, self._since = True, 0
        try:
            self.helper.hear(self._clean, self._words_over_him)
        except Exception as e:
            self._checking = False
            log.info("wake word: %s", e)

    def _words_over_him(self, reply) -> None:
        self._checking = False
        text = reply.header.get("text", "")
        if text and self._in_talk:
            self.on_over_him(text)
