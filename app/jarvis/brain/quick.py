"""Requests that need no intelligence are answered on the spot, on this PC, with or without the internet.

Patterns are deliberately strict: the whole sentence must match, otherwise the AI handles it.
"""
from __future__ import annotations

import random
import re
import time

_ONES = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if i > 1}
_YES = re.compile(r"^(yes|yeah|yep|yup|sure|ok|okay|go ahead|do it|please do|yes please|of course|confirm(ed)?|allow( it)?|certainly|absolutely|affirmative|go on|proceed|fine|you may|carry on)\b", re.I)
_NO = re.compile(r"^(no|nope|nah|don'?t|do not|cancel|stop|deny|never ?mind|negative|leave it|forget it|absolutely not|not now)\b", re.I)


def number(text: str) -> int | None:
    m = re.search(r"\d+", text)
    if m:
        return int(m.group())
    total, seen = 0, False
    for w in re.findall(r"[a-z]+", text.lower()):
        if w in _ONES:
            total, seen = total + _ONES[w], True
        elif w in _TENS:
            total, seen = total + _TENS[w], True
        elif w == "hundred":
            total, seen = max(1, total) * 100, True
        elif w == "half" and not seen:
            return 50
        elif w in ("full", "maximum", "max") and not seen:
            return 100
    return total if seen else None


def yes_or_no(text: str) -> bool | None:
    t = clean(text)
    if _NO.match(t):
        return False
    return True if (_YES.match(t) or _YES.match(text.strip())) and not re.search(r"\b(but|no|not|don'?t|wait|cancel|instead)\b", t) else None


def clean(text: str) -> str:
    t = text.strip().lower().replace("’", "'")
    t = re.sub(r"^(hey |ok |okay |hello |hi )?jarvis\b[,.!?: ]*", "", t)
    t = re.sub(r"^(please|could you|can you|would you|will you|i want you to|i'd like you to)\b[, ]*(please )?", "", t)
    return re.sub(r"[, ]*(please|jarvis|for me|thanks|thank you|now)?[.!? ]*$", "", t).strip()


P = lambda *alts: re.compile(r"^(?:%s)$" % "|".join(alts))                          # noqa: E731
STOP = P(r"stop( talking| it)?", r"(be )?quiet", r"silence", r"shush", r"never ?mind", r"cancel( that)?", r"that's enough", r"that will do", r"enough", r"shut up")
TIME = P(r"what time is it( right)?", r"what's the time", r"what is the time", r"tell me the time", r"time")
DATE = P(r"what('s| is) (the date|today's date|the date today)", r"what day is (it|today)( today)?", r"what('s| is) today", r"what date is it( today)?")
VOL_SET = re.compile(r"^(?:set|turn|put|change|bring)?\s*(?:the |my )?(?:system |computer )?volume (?:up |down )?(?:to|at) (.+?)(?: per ?cent)?$|^(?:set|turn|put) (?:the )?volume (.+?) per ?cent$")
VOL_UP = P(r"(turn |make )?(the |it )?(volume )?(up|louder)( a (bit|little))?", r"turn (up|it up)( the volume)?( a (bit|little))?", r"increase the volume", r"volume up", r"louder")
VOL_DOWN = P(r"(turn |make )?(the |it )?(volume )?(down|quieter)( a (bit|little))?", r"turn (down|it down)( the volume)?( a (bit|little))?", r"(decrease|lower|reduce) the volume", r"volume down", r"quieter")
MUTE, UNMUTE = P(r"mute( (the )?(sound|volume|audio|computer|pc|it))?"), P(r"un ?mute( (the )?(sound|volume|audio|computer|pc|it))?")
PAUSE = P(r"(pause|resume|play)( (the )?(music|video|song|playback|media|it|that))?", r"stop the (music|video|song)", r"(play|pause) or (play|pause)")
NEXT, PREV = P(r"(play )?(the )?next( (track|song|video|one))?", r"skip( (this|the))?( (track|song|video|one))?"), P(r"(play )?(the )?(previous|last)( (track|song|video|one))", r"go back a (track|song)")
RESET = P(r"(start|begin) (a )?(new|fresh) conversation", r"new conversation", r"forget (this|our|the) conversation", r"clear (the|our) conversation", r"start over", r"let's start over", r"change the subject")
LOCK = P(r"lock( (the|my|this))?( (computer|pc|screen|laptop|workstation|machine))?")
OPEN = re.compile(r"^(?:open|launch|start|run|bring up|fire up) (?:up )?(?:the |my )?([\w .+&'#-]{2,40}?)(?: app| application| program| website| site| page)?$")
HELLO = P(r"(good (morning|afternoon|evening)|hello|hi|hey|hello there)?", r"are you (there|awake|listening|online)")
CHESS = re.compile(r"\b(chess|best move|next move|what (should|do|would|can) (i|you|we|white|black) (play|move|do) (here|now|next)|what('s| is) the (best|right|correct|strongest) (move|play)|which (move|piece)|"
                   r"(is|was) (it )?(this|that|my|\w+ to \w\d?)( move)? (a )?(good|bad|best|blunder|mistake)( move)?|who('s| is) (winning|better|ahead)|mate in|checkmate|stalemate|should i (castle|trade|take|capture|sacrifice|resign)|"
                   r"what should i play|evaluate (this|the|my) position|stockfish|(white|black) to (play|move)|am i (winning|losing|lost))\b", re.I)
_THING = (r"(?:error|page|article|video|image|picture|photo|chart|graph|diagram|table|message|e-?mail|window|code|text|paragraph|sentence|word|line|document|website|site|post|tweet|comment|question|problem|exercise|"
          r"equation|formula|pop ?up|dialog(?:ue)?|warning|game|map|menu|button|icon|screenshot|slide|spreadsheet|form|program|traceback|log|title|thumbnail|channel|function|file|list|price|product|recipe|review)s?")
SCREEN = re.compile(r"\b(?:(?:my|the|this) (?:screen|display)|on (?:my|the|this) (?:monitor|page)|(?:first|second|third|left|right|other|main) (?:screen|monitor|display)|looking at|look at (?:this|that|my|the)|in front of me|"
                    r"(?:this|these) (?:\w+ )?" + _THING + r"|what(?:'s| is| are| does| do| am i)? (?:this|these|here|i'?m (?:looking|seeing)|i (?:looking|seeing))|what does this (?:say|mean)|(?:happening|going on|wrong) (?:here|with this)|"
                    r"(?:can|do) you see (?:this|that|my|the|what|it)|who(?:'s| is| are) (?:this|these)|(?:what|where|which \w+) (?:do|should|can) i (?:click|press|select)|(?:right|over) here|why am i (?:getting|seeing))\b", re.I)
SCREEN_ORDER = re.compile(r"^(?:read|explain|translate|summari[sz]e|describe|solve|check|fix|answer|identify|proofread|transcribe|correct|rephrase|reply to|respond to) (?:to )?(?:me )?"
                          r"(?:this|these|here|the (?:\w+ )?" + _THING + r"(?=$|,| and| on| in| here| for| to me| aloud| out| into))\b", re.I)
NOT_SCREEN = re.compile(r"^(?:remind|set|turn|open|close|minimi[sz]e|maximi[sz]e|pause|play|resume|mute|start|stop|launch|switch|lock|skip|delete|move|rename|wake)\b", re.I)
MONITOR = re.compile(r"\b(?:(first|second|third|left|right|other)(?: |-hand )(?:screen|monitor|display)|(?:screen|monitor|display) (?:number )?(one|two|three|[1-9]))\b", re.I)
FOLLOW = re.compile(r"\b(explain (that|it) (more|again|better|simply|in)|more simply|what do you mean|say that again|repeat that|go on|tell me more|you (just )?said|your (last|previous)|shorter|in other words|simpler)\b", re.I)
SIDE = re.compile(r"\b(?:i'?m|i am|playing|play|as|with|i have|i've got)(?: the| as| playing)? (white|black)\b", re.I)
TURN = re.compile(r"\b(white|black)(?:'s)? (?:to (?:play|move)|turn)\b|\bit'?s (white|black)'?s? (?:move|turn)\b", re.I)


def wants_chess(t: str) -> bool:
    return bool(CHESS.search(t))


def wants_screen(t: str) -> bool:
    """Only clear cases: a picture is taken when the question is plainly about the screen. In doubt the AI decides, and can ask to look."""
    c = clean(t)
    return bool(SCREEN.search(t) or SCREEN_ORDER.match(c)) and not FOLLOW.search(t) and not NOT_SCREEN.match(c)


def which_monitor(t: str) -> str:
    """'2', 'left', 'right', 'other', or '' when no particular monitor is meant."""
    m = MONITOR.search(t)
    w = (m.group(1) or m.group(2)).lower() if m else ""
    return {"first": "1", "second": "2", "third": "3", "one": "1", "two": "2", "three": "3"}.get(w, w)


def chess_hints(t: str) -> tuple[str, str]:
    side, turn = SIDE.search(t), TURN.search(t)
    return (side.group(1).lower() if side else ""), ((turn.group(1) or turn.group(2)).lower() if turn else "")


class Quick:
    """answer(text) returns a spoken reply, "" when nothing needs saying, or None when the AI should take over."""

    def __init__(self, pc, apps, volume, config, reset):
        self.pc, self.apps, self.volume, self.config, self.reset = pc, apps, volume, config, reset

    def _sir(self, p: float = 0.35) -> str:
        a = self.config["user.address"].strip()
        return f", {a}" if a and random.random() < p else ""

    def answer(self, text: str, now: time.struct_time | None = None) -> str | None:
        t = clean(text)
        now = now or time.localtime()
        if STOP.match(t):
            return ""
        if TIME.match(t):
            return f"It's {now.tm_hour % 12 or 12}:{now.tm_min:02d} {'a.m.' if now.tm_hour < 12 else 'p.m.'}".removesuffix(".") + self._sir() + "."
        if DATE.match(t):
            d = now.tm_mday
            suffix = "th" if 11 <= d <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(d % 10, "th")
            return f"It's {time.strftime('%A', now)}, the {d}{suffix} of {time.strftime('%B', now)}{self._sir()}."
        if HELLO.match(t) and len(text) > 2:
            part = "Good morning" if 4 <= now.tm_hour < 12 else "Good afternoon" if 12 <= now.tm_hour < 18 else "Good evening"
            return f"{part}{self._sir(1.0)}. " + random.choice(("What can I do for you?", "At your service.", "How may I help?"))
        if RESET.match(t):
            self.reset()
            return random.choice(("A clean slate, then.", "Very well. Starting afresh.", "Forgotten."))
        if not self.config["actions.enabled"]:
            return None
        m = VOL_SET.match(t)
        if m:
            n = number(m.group(1) or m.group(2))
            if n is not None and 0 <= n <= 100:
                return f"Volume at {round(self.volume(n / 100, False)[0] * 100)} percent."
        if VOL_UP.match(t) or VOL_DOWN.match(t):
            now_, _ = self.volume()
            v, _ = self.volume(now_ + (0.1 if VOL_UP.match(t) else -0.1), False)
            return f"{round(v * 100)} percent."
        if MUTE.match(t):
            self.volume(None, True)
            return ""
        if UNMUTE.match(t):
            self.volume(None, False)
            return "Sound restored."
        for pattern, action in ((PAUSE, "play_pause"), (NEXT, "next"), (PREV, "previous")):
            if pattern.match(t):
                self.pc.media(action)
                return ""
        if LOCK.match(t):
            self.pc.power("lock")
            return ""
        m = OPEN.match(t)
        if m:
            want = m.group(1).strip()
            if want in self.pc.SITES:
                self.pc.open_url(self.pc.SITES[want])
                return f"Opening {want.capitalize() if '.' not in want else want}{self._sir(0.2)}."
            hit = self.apps.find(want, sure=True)
            if hit:
                self.pc.shell_open(hit[1])
                return f"Opening {hit[0]}{self._sir(0.2)}."
        return None
