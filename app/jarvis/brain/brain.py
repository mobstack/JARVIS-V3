"""The conversation: remembers it, streams replies, runs tools, and stops the moment you interrupt."""
from __future__ import annotations

import ssl
import threading
import time

from ..log import log
from .net import HttpError
from .providers import Call, Done, Status, Text

MAX_MESSAGES = 40
MAX_ROUNDS = 8
MAX_STEPS = 40                             # when working inside a program with the mouse, which takes many small steps
SLOW = 6.0                                 # seconds of silence before the overlay says that we are still waiting


class Interrupted(Exception):
    pass


class BrainError(Exception):
    """The message is ready to be spoken to the user."""

    def __init__(self, spoken: str, kind: str = ""):
        super().__init__(spoken)
        self.kind = kind


def friendly(e: Exception, company: str) -> BrainError:
    if isinstance(e, HttpError):
        m = e.message.lower()
        if e.status in (401, 403) and "region" not in m:
            return BrainError(f"{company} rejected the API key. Please check it in Settings.", "key")
        if e.status == 402 or "credit balance" in m or "billing" in m or "insufficient_quota" in (m + e.kind):
            return BrainError(f"The {company} account has run out of credit.", "billing")
        if e.status == 404 or "model" in m and ("not found" in m or "does not exist" in m or "not_found" in e.kind):
            return BrainError("That AI model isn't available to your account. Choose another one in Settings.", "model")
        if e.status == 429:
            return BrainError(f"{company} is asking me to slow down. Try again in a moment.", "rate")
        if e.status == 413:
            return BrainError("That was too much to send at once.", "size")
        if e.status >= 500:
            return BrainError(f"{company} is having trouble at the moment. Try again shortly.", "server")
        return BrainError(f"{company} didn't accept the request: {e.message[:140]}", "request")
    if isinstance(e, ssl.SSLCertVerificationError):
        return BrainError(f"I couldn't verify that I was really talking to {company}, so I sent nothing. Antivirus programs that inspect web traffic can cause this, and so can a wrong clock.", "network")
    if isinstance(e, TimeoutError):
        return BrainError(f"{company} took too long to answer.", "network")
    if isinstance(e, OSError):
        return BrainError(f"I can't reach {company}. Is the internet connection up?", "network")
    return BrainError("Something went wrong on my side. The details are in the log.", "bug")


def rehearse(provider, system: str, tools: list, picture: bytes) -> bool:
    """One request shaped exactly like a real conversation, so that problems show up in Settings and not in the middle of a sentence.

    Raises if the service cannot be used; returns whether the model can see pictures.
    """
    words = {"t": "text", "text": "This is a connection test. Use no tools. Reply with one word: Ready."}

    def run(parts):
        for _ in provider.stream(system, [{"role": "user", "parts": parts}], tools, 2048):
            pass

    provider.check()                                                 # key and model first: the clearest errors
    try:
        run([{"t": "image", "media": "image/jpeg", "data": picture}, words])
        return True
    except HttpError as e:
        if e.status not in (400, 404, 415, 422):
            raise
        log.info("the model did not take a picture: %s", e.message[:200])
        run([words])
        return False


def sample_picture() -> bytes:
    from ..win.gdip import JPEG, Canvas
    c = Canvas(320, 200, alpha=False)
    c.clear(0xFF101820)
    c.disc(160, 100, 60, 0xFF58D6FF)
    try:
        return c.encode(JPEG, 80)
    finally:
        c.close()


class Brain:
    def __init__(self, provider, company: str, system, toolbox):
        """system() returns the current system prompt; toolbox offers .specs() and .run(call, turn)."""
        self.provider, self.company, self.system, self.toolbox = provider, company or "the AI service", system, toolbox
        self.messages: list[dict] = []
        self.last_used = 0.0
        self._lock = threading.Lock()

    def forget(self):
        with self._lock:
            self.messages = []

    def warm(self):
        self.provider.link.warm()

    def note(self, user: str, reply: str):
        """Keeps exchanges that were answered locally in the conversation, so follow-ups still make sense."""
        with self._lock:
            self.messages += [{"role": "user", "parts": [{"t": "text", "text": user}]}, {"role": "assistant", "text": reply}]

    def ask(self, parts: list, turn, on_text, on_status) -> str:
        """Runs one exchange. turn.cancelled is checked throughout; on_text gets the reply as it streams."""
        with self._lock:
            if self.messages and time.monotonic() - self.last_used > 45 * 60:
                self.messages = []                                  # a new sitting, a fresh conversation
            start = len(self.messages)
            self.messages.append({"role": "user", "parts": parts})
            try:
                return self._loop(turn, on_text, on_status)
            except Interrupted:
                self._settle(start, "(interrupted)")
                raise
            except Exception:
                del self.messages[start:]                            # a failed exchange must not poison the next one
                raise
            finally:
                self.last_used = time.monotonic()
                self._trim()

    def _loop(self, turn, on_text, on_status) -> str:
        said: list[str] = []
        tools = self.toolbox.specs()
        rounds = 0
        while rounds < (MAX_STEPS if getattr(turn, "control", False) else MAX_ROUNDS):
            rounds += 1
            calls, done, spoke = [], None, False
            for ev in self._attempt(turn, tools, on_status):
                if turn.cancelled:
                    self.provider.link.abort()
                    raise Interrupted
                if isinstance(ev, Text):
                    if said and not spoke:
                        on_text("\n")                                # words before and after a tool call are separate sentences
                    spoke = True
                    said.append(ev.text)
                    on_text(ev.text)
                elif isinstance(ev, Status):
                    turn.searched = True                             # so far only a web search reports itself this way
                    on_status(ev.text)
                elif isinstance(ev, Call):
                    calls.append(ev)
                elif isinstance(ev, Done):
                    done = ev
            if turn.cancelled:
                raise Interrupted
            if done is None:
                raise OSError("the reply ended early")
            self.messages.append(done.message)
            log.info("reply: %s, %d tool call(s), %s", done.reason, len(calls), {k: v for k, v in done.usage.items() if isinstance(v, int)})
            if done.reason == "continue":
                continue
            if done.reason == "refused" and not "".join(said).strip():
                text = "I'm afraid that's not something I can help with."
                self.messages[-1] = {"role": "assistant", "text": text}
                on_text(text)
                return text
            if not calls:
                return "".join(said)
            results = []
            for c in calls:
                if turn.cancelled:
                    raise Interrupted
                results.append(self.toolbox.run(c, turn))
            self.messages.append({"role": "tool", "results": results})
            self._age_pictures()
            self._age_lists()
        on_text(" That took more steps than it should have, so I've stopped there.")
        return "".join(said)

    def _attempt(self, turn, tools, on_status):
        """One request, repeated on brief overloads and once on silence, as long as nothing has been said yet."""
        link = self.provider.link
        patience = link.patience
        for attempt in range(3):
            if turn.cancelled:
                raise Interrupted
            spoken = False
            slow = threading.Timer(SLOW, lambda: None if turn.cancelled else on_status(f"Still waiting for {self.company}"))
            slow.daemon = True
            slow.start()
            try:
                for ev in self.provider.stream(self.system(), self.messages, tools):
                    slow.cancel()
                    spoken = spoken or isinstance(ev, Text)
                    yield ev
                return
            except HttpError as e:
                if spoken or attempt == 2 or e.status not in (429, 500, 502, 503, 529) or e.retry_after > 6 or turn.cancelled:
                    raise
                log.info("AI service busy (%s), retrying", e.status)
                if turn.wait(max(e.retry_after, 0.7 * (attempt + 1))):
                    raise Interrupted from None
            except (OSError, ValueError, AttributeError) as e:
                if turn.cancelled:                                   # the connection was closed on purpose
                    raise Interrupted from None
                if spoken or attempt or not isinstance(e, TimeoutError):
                    raise
                log.info("no answer from the AI service, asking again")
                link.patience = patience * 2.5
            finally:
                slow.cancel()
                if attempt or turn.cancelled:
                    link.patience = patience

    # -- keeping the conversation small and valid
    def _age_pictures(self, keep: int = 1):
        """Only the newest picture stays; older ones become a line of text."""
        seen = 0
        for m in reversed(self.messages):
            groups = [m["parts"]] if m["role"] == "user" else [r["parts"] for r in m["results"]] if m["role"] == "tool" else []
            for parts in groups:
                for i in range(len(parts) - 1, -1, -1):
                    if parts[i]["t"] == "image":
                        seen += 1
                        if seen > keep:
                            parts[i] = {"t": "text", "text": "(an earlier picture of the screen, no longer attached)"}

    def _age_lists(self):
        """Of the lists of buttons and fields only the newest is of use; the others keep their first line."""
        old = [r for m in self.messages if m["role"] == "tool" for r in m["results"] if r["name"] == "control"][:-1]
        for r in old:
            r["parts"] = [{"t": "text", "text": p["text"].split("\n", 1)[0]} if p["t"] == "text" else p for p in r["parts"]]

    def _settle(self, start: int, note: str):
        """Leaves a valid conversation behind after an interruption."""
        tail = self.messages[start:]
        while tail and tail[-1]["role"] == "tool" or tail and tail[-1].get("calls"):
            tail.pop()
        if len(tail) == 1:
            tail.append({"role": "assistant", "text": note})
        self.messages[start:] = tail

    def _trim(self):
        self._age_pictures()
        if len(self.messages) > MAX_MESSAGES:
            cut = len(self.messages) - MAX_MESSAGES + 8
            while cut < len(self.messages) and self.messages[cut]["role"] != "user":
                cut += 1
            if cut == len(self.messages):                            # one long job fills it all: keep that job from its beginning
                cut = max((i for i, m in enumerate(self.messages) if m["role"] == "user"), default=0)
            self.messages = self.messages[cut:]
        for m in self.messages[:-12]:
            raw = m.get("raw")
            if raw and not m.get("calls"):
                m.pop("raw")                                         # old search results and thinking are dead weight

    def has_recent_picture(self) -> bool:
        return any(p["t"] == "image" for m in self.messages[-6:] for p in
                   (m["parts"] if m["role"] == "user" else [q for r in m["results"] for q in r["parts"]] if m["role"] == "tool" else []))
