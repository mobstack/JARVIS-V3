"""The morning summary: weather, reminders, calendar, mail and news in a few sentences, put together on this PC without the AI."""
from __future__ import annotations

import datetime as dt
import re
import threading

from .accounts import clock
from .log import log

ASKED = re.compile(r"^(?:(?:give|tell|read) me )?(?:my |the |a )?(?:(?:morning|daily) (?:summary|briefing|brief|report|update|overview)|brief me|briefing)$|^what(?:'s| is| does) my day (?:look )?like$|^how does my day look$", re.I)
MORNING = re.compile(r"^(?:a very |very )?good morning$", re.I)


def _listed(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def sky(text: str) -> str:
    """One spoken sentence from the weather tool's two lines."""
    now, day = re.search(r"Now (-?\d+) °C, feels like -?\d+, ([^,]+)", text), re.search(r": ([a-z ]+), (-?\d+) to (-?\d+) °C, chance of rain or snow (\d+)", text)
    if not now or not day:
        return ""
    rain = int(day.group(4))
    return f"It's {now.group(1)} degrees and {now.group(2)}, going up to {day.group(3)} today" + (f", with a {rain} percent chance of rain or snow." if rain >= 30 else ".")


def compose(config, reminders, accounts, turn=None, now: dt.datetime | None = None, weather=None, headlines=None, seconds: float = 7) -> tuple[str, str]:
    """(what is spoken, the part of it that may go to the AI for follow-up questions: without calendar and mail)"""
    if weather is None:
        from .browser import headlines, weather
    now = now or dt.datetime.now()
    web, town = config["web.enabled"], config["user.town"]
    work = {}
    if web and town:
        work["sky"] = lambda: sky(weather(town, 1))
    if web:
        work["news"] = lambda: [re.sub(r"\s+-\s+[^-]+$", "", t).strip().rstrip(".") for t, *_ in headlines("")[:3]]
    if accounts is not None and accounts.has_calendar:
        work["calendar"] = lambda: accounts.agenda(now.date(), 1, turn)
    if accounts is not None and accounts.has_mail:
        work["mail"] = lambda: accounts.mails(unread=True, count=3, turn=turn)
    got: dict = {}

    def run(name):
        try:
            got[name] = work[name]()
        except Exception as e:
            log.info("morning summary, %s: %s", name, type(e).__name__)
    threads = [threading.Thread(target=run, args=(n,), daemon=True, name="summary") for n in work]
    for t in threads:
        t.start()
    for _ in range(int(seconds * 10)):
        if not any(t.is_alive() for t in threads) or turn is not None and turn.cancelled:
            break
        next(t for t in threads if t.is_alive() or t is threads[-1]).join(0.1)
    open_, private = [got["sky"]] if got.get("sky") else [], []
    if "calendar" in work:
        if "calendar" not in got:
            private.append("I couldn't reach your calendar.")
        else:
            left = [e for e in got["calendar"] if e[2] or e[1].replace(tzinfo=None) > now]
            private.append("Your calendar is clear." if not left else f"In your calendar: {_listed([t if whole else f'{t} at {clock(s)}' for s, _, whole, t, _ in left[:5]])}{f', and {len(left) - 5} more' if len(left) > 5 else ''}.".replace("m..", "m."))
    end = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time()).timestamp()
    due = [i for i in sorted(reminders.items) if now.timestamp() < i[0] < end] if reminders is not None else []
    if due:
        open_.append(f"I'll remind you {_listed([f'at {clock(dt.datetime.fromtimestamp(t))}: {x}' for t, x, *_ in due[:4]])}.")
    if "mail" in work:
        if "mail" not in got:
            private.append("I couldn't reach your mailbox.")
        else:
            n, newest = got["mail"]
            who = list(dict.fromkeys(m["from"] for m in newest))
            private.append(f"{n} unread email{'s' if n != 1 else ''} from the last two weeks, the newest from {_listed(who)}." if n else "No unread email.")
    news = f"In the news: {'. '.join(got['news'])}." if got.get("news") else ""
    if not (open_ or private or news):
        return "I have nothing to report: no reminders, and I couldn't reach the internet." if web else "You have no reminders for today.", ""
    return " ".join(x for x in (*open_[:1 if got.get("sky") else 0], *private, *open_[1 if got.get("sky") else 0:], news) if x), " ".join(x for x in (*open_, news) if x)
