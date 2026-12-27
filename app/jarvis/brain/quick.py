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


_SMALL = {**_ONES, **_TENS}
_BIG = {"thousand": 1000, "million": 10**6, "billion": 10**9}


def figure(text: str) -> float | None:
    """A complete number and nothing else: "1,250", "3.5", "minus two", "twelve hundred", "two million three hundred thousand", "three point one four"."""
    t = text.strip().lower().replace("-", " ") if not re.match(r"-\d", text.strip()) else text.strip()
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?|-?\d+(\.\d+)?", t):
        return float(t.replace(",", ""))
    ws = t.split()
    sign = -1 if ws and ws[0] in ("minus", "negative") else 1
    ws = ws[1:] if sign < 0 else ws
    if not ws:
        return None
    whole, _, part = " ".join(ws).partition(" point ")
    total = group = 0.0
    before = ""
    for w in whole.split():
        if w == "and" and before in ("hundred", *_BIG):
            continue
        if w == "a" and not before:
            group = 1
        elif w in _SMALL or re.fullmatch(r"\d+(\.\d+)?", w):
            if before and before not in ("hundred", *_BIG) and not (before in _TENS and 0 < _ONES.get(w, 0) < 10):
                return None                                             # "nineteen eighty" is a year, not 99
            group += _SMALL[w] if w in _SMALL else float(w)
        elif w == "hundred" and group:
            group *= 100
        elif w in _BIG and group:
            total, group = total + group * _BIG[w], 0.0
        else:
            return None
        before = w
    if before == "a":
        return None
    if part:
        digits = [str(_ONES[w]) if _ONES.get(w, 10) < 10 else w if w.isdigit() else None for w in part.split()]
        if None in digits:
            return None
        return sign * float(f"{int(total + group)}.{''.join(digits)}")
    return sign * (total + group)


def spoken_number(x: float) -> str:
    r = round(x, 0 if abs(x) >= 1e6 else 2 if abs(x) >= 1 else 4)
    return ("about " if abs(r - x) > 1e-9 * max(1, abs(x)) else "") + (f"{int(r):,}" if r == int(r) else f"{r:,}")


_UNIT = {"second": 1 / 60, "minute": 1, "hour": 60, "sec": 1 / 60, "min": 1, "day": 1440}


def minutes(text: str) -> float | None:
    """"ten minutes", "an hour and a half", "1 hour 20 minutes", "half an hour", "two and a half minutes". None unless all of it is a duration."""
    t = re.sub(r"\b(\w+) and a half (\w+?)s?\b", r"\1 \2 and a half", text.strip().lower().replace("-", " "))
    t = re.sub(r"\bhalf an? hour\b", "30 minutes", t)
    t = re.sub(r"\bhalf a minute\b", "30 seconds", t)
    t = re.sub(r"\b(?:a |three )?quarters? of an hour\b", lambda m: "45 minutes" if "three" in m.group() else "15 minutes", t)
    total, at = 0.0, 0
    for m in re.finditer(r"(?:\s*(?:,|and)?\s*)(.+?) (second|minute|hour|sec|min|day)s?\b( and a half)?", t):
        n = 1 if m.group(1) in ("a", "an") else figure(m.group(1))
        if m.start() != at or n is None:
            return None
        total, at = total + (n + (0.5 if m.group(3) else 0)) * _UNIT[m.group(2)], m.end()
    return total if at == len(t) and total > 0 else None


def lasting(mins: float) -> str:
    s = round(mins * 60)
    parts = [(s // 3600, "hour"), (s % 3600 // 60, "minute"), (s % 60 if s < 600 else 0, "second")]
    return " and ".join(f"{n} {u}{'s' if n != 1 else ''}" for n, u in parts if n) or "a moment"


def calculate(t: str) -> str | None:
    """Arithmetic a language model might get wrong. Two numbers and one operation."""
    m = re.match(r"^(?:what(?:'s| is)|how much is|calculate|work out) (.+)$", t)
    if not m:
        return None
    q = m.group(1)
    m = re.match(r"^(.+?) ?(?:percent|per cent|%) of (.+)$", q)
    if m:
        a, b, out = figure(m.group(1)), figure(m.group(2)), lambda: a * b / 100
    elif re.match(r"^the square root of ", q):
        a = b = figure(q[19:])
        out = lambda: a ** 0.5 if a >= 0 else None                          # noqa: E731
    else:
        m = re.match(r"^(.+?) ?(\+|plus|minus|(?<= )-(?= )|times|multiplied by|(?<=[\d ])x(?=[\d ])|\*|×|divided by|over|/|÷|to the power of) ?(.+)$", q)
        if not m:
            return None
        a, b, op = figure(m.group(1)), figure(m.group(3)), m.group(2)
        out = {"+": lambda: a + b, "plus": lambda: a + b, "minus": lambda: a - b, "-": lambda: a - b, "divided by": lambda: a / b if b else None, "over": lambda: a / b if b else None, "/": lambda: a / b if b else None,
               "÷": lambda: a / b if b else None, "to the power of": lambda: a ** b if abs(a) <= 1000 and 0 <= b <= 12 else None}.get(op, lambda: a * b)
    if a is None or b is None:
        return None
    r = out()
    return None if r is None or abs(r) >= 1e15 else spoken_number(r)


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
REPEAT = P(r"(say|repeat) (that|it)( again)?", r"repeat (that|yourself)", r"what did you (just )?say", r"come again", r"(sorry|pardon)( me)?", r"i (didn't|did not) (hear|catch) (that|you)", r"once more", r"one more time")
TIMER = (re.compile(r"^(?:set|start|give me|create|make|put on) (?:a |an |the |another )?(?:timer|alarm|countdown) (?:for|of) (.+)$"), re.compile(r"^(?:set|start|give me|create|make|put on) (?:a |an |another )?(.+?) (?:timer|countdown)$"), re.compile(r"^(?:timer|countdown)(?: for)? (.+)$"))
REMIND = (re.compile(r"^remind me in (?P<t>.+?) (?P<x>(?:to|about|that) .+)$"), re.compile(r"^remind me (?P<x>(?:to|about|that) .+) in (?P<t>.+?)$"))
LEFT = P(r"how (much time|much|long) (is |do i have |have i got )?(left|remaining)( on (the|my) timer)?", r"how (much time|much|long) is left on (the|my) timer", r"how long (until|till) (the|my) (timer|alarm)( goes off| is done| ends)?")
SNOOZE = re.compile(r"^(?:snooze(?: (?:it|that))?|remind me again)(?: (?:for|in) (.+))?$")
BATTERY = P(r"(what's|what is|how's|how is|check) (the|my) battery( level| doing| percentage)?", r"how much battery (do i have|is left|have i got)( left)?", r"battery( level)?")
DESKTOP = P(r"show( me)? (the|my) desktop", r"minimi[sz]e (everything|all( (the )?windows)?)")
UNDO = P(r"undo( (that|it|this|the last (thing|one|change|action)))?", r"(put|bring) (it|that) back", r"take (it|that) back", r"undo what you (just )?did")
JOB_STOP = P(r"(stop|cancel|abort|end) (the|that|this|my) job")
SCROLL = re.compile(r"^scroll (?:the page )?(up|down)(?: the page)?( a (?:bit|little)| a lot| more| further)?$")
_A_BIT = r"( a (bit|little))?"
BRIGHT_SET = re.compile(r"^(?:set|turn|put|change|bring|dim)?\s*(?:the |my )?(?:screen(?:'s)? |display )?(?:brightness|screen) (?:up |down )?(?:to |at )?(.+?)(?: per ?cent)?$")
BRIGHT_UP = P(r"(turn |put )?(up )?(the |my )?(screen |display )?brightness( up)" + _A_BIT, r"(turn up|increase|raise) (the |my )?(screen |display )?brightness" + _A_BIT, r"(make )?(the |my )?(screen |display |it )?brighter" + _A_BIT, r"brighten (the|my) (screen|display)" + _A_BIT)
BRIGHT_DOWN = P(r"(turn |put )?(the |my )?(screen |display )?brightness down" + _A_BIT, r"(turn down|decrease|lower|reduce) (the |my )?(screen |display )?brightness" + _A_BIT, r"(make )?(the |my )?(screen |display |it )?(darker|dimmer)" + _A_BIT, r"dim (the|my) (screen|display)" + _A_BIT)
DONE = re.compile(r"^(?:(?:ok|okay|no|great|perfect|good|all right|alright)?,? ?(?:thanks|thank you|thank you very much|thanks a lot|that's all|that is all|that's it|that will be all|goodbye|good ?bye|bye|nothing|nothing else|never ?mind|stop|cancel|no)(?:,? (?:jarvis|sir|for now|that's all|thanks|thank you))?)[.!? ]*$", re.I)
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


_WRITING = r"(?:text|paragraph|sentence|word|phrase|line|passage|part|bit|message|e-?mail|code|comment|quote|note|reply)s?"
MARKED = re.compile(r"\b(?:selected|selection|highlighted)\b", re.I)
REWORK = re.compile(r"^(?:make|rewrite|rephrase|reword|shorten|simplify|improve|polish|correct|fix|proofread|tidy up|turn) (?:this|these)(?: " + _WRITING + r")?(?= |$|,)(?! (?:" + _THING + r"|off|on|up|down)\b)", re.I)
ABOUT = re.compile(r"^(?:translate|summari[sz]e|explain|define|read) (?:me )?(?:this|these)(?: " + _WRITING + r")?(?= |$|,)(?! " + _THING + r"\b)", re.I)


def about_selection(t: str) -> int:
    """Could "this" be the text you have selected? 2: very likely, so the program may be asked to copy it. 1: only if Windows can tell at once. 0: no."""
    c = clean(t)
    return 2 if MARKED.search(c) or REWORK.match(c) else 1 if ABOUT.match(c) else 0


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

    def __init__(self, pc, apps, volume, config, reset, reminders=None, last=lambda: "", jobs=None, undo=None):
        self.pc, self.apps, self.volume, self.config, self.reset, self.reminders, self.last, self.jobs, self.undo = pc, apps, volume, config, reset, reminders, last, jobs, undo

    def _timers(self, t: str) -> str | None:
        r = self.reminders
        for p in TIMER:
            m = p.match(t)
            n = minutes(m.group(1)) if m else None
            if n:
                r.add(f"your timer for {lasting(n)} is up", n)
                return f"{lasting(n).capitalize()}, starting now."
        for p in REMIND:
            m = p.match(t)
            n = minutes(m["t"]) if m else None
            if n:
                what = re.sub(r"\bmyself\b", "yourself", re.sub(r"\bi'm\b", "you're", re.sub(r"\bi am\b", "you are", re.sub(r"\bi\b", "you", re.sub(r"\bmy\b", "your", re.sub(r"^(to|that) ", "", m["x"]))))))
                r.add(what, n)
                return f"I'll remind you in {lasting(n)}{self._sir()}."
        m = SNOOZE.match(t)
        if m and r.last:
            n = minutes(m.group(1)) if m.group(1) else 10
            if n:
                r.add(r.last, n)
                return f"Again in {lasting(n)}."
        if LEFT.match(t):
            left = sorted(i[0] for i in r.items if i[1].startswith("your timer"))
            return f"{lasting((left[0] - time.time()) / 60).capitalize()}." if left else "There's no timer running."
        if re.match(r"^(cancel|stop|delete|clear) (the|my) (timer|countdown)$", t):
            running = [i for i in r.items if i[1].startswith("your timer")]
            if len(running) > 1:
                return None
            if running:
                r.cancel(0, running[0][1])
            return "Timer cancelled." if running else "There's no timer running."
        return None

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
        if REPEAT.match(t):
            return self.last() or None
        sum_ = calculate(t)
        if sum_:
            return f"{sum_[0].upper()}{sum_[1:]}."
        if self.reminders is not None:
            reply = self._timers(t)
            if reply:
                return reply
        if JOB_STOP.match(t) and self.jobs is not None:
            return "The job is stopped. What it had already changed stays." if self.jobs.stop() else "No job is running."
        if UNDO.match(t) and self.undo is not None and self.undo.fresh and self.config["actions.enabled"]:      # otherwise it means something in the program in front
            try:
                return self.undo.undo()
            except OSError as e:
                return f"I couldn't undo that: {e.strerror or e}."
            except Exception as e:
                return str(e)
        if BATTERY.match(t):
            b = self.pc.battery()
            return f"{b[0]} percent{', charging' if b[1] else ''}." if b else "This PC has no battery."
        if not self.config["actions.enabled"]:
            return None
        m = SCROLL.match(t)
        if m:
            self.pc.scroll((1 if m.group(1) == "up" else -1) * {" a bit": 3, " a little": 3, " a lot": 20}.get(m.group(2), 7))
            return ""
        if DESKTOP.match(t):
            self.pc.press("win+d")
            return ""
        m = VOL_SET.match(t)
        if m:
            n = number(m.group(1) or m.group(2))
            if n is not None and 0 <= n <= 100:
                return f"Volume at {round(self.volume(n / 100, False)[0] * 100)} percent."
        if VOL_UP.match(t) or VOL_DOWN.match(t):
            now_, _ = self.volume()
            v, _ = self.volume(now_ + (0.1 if VOL_UP.match(t) else -0.1), False)
            return f"{round(v * 100)} percent."
        if BRIGHT_UP.match(t) or BRIGHT_DOWN.match(t):
            return f"Brightness at {self.pc.brightness(None, 15 if BRIGHT_UP.match(t) else -15)} percent."
        m = BRIGHT_SET.match(t)
        n = number(m.group(1)) if m else None
        if n is not None and 0 <= n <= 100:
            return f"Brightness at {self.pc.brightness(round(n))} percent."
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
