"""Spoken reminders and timers. They survive a restart; one Windows timer waits for the next one due."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

REPEATS = {"daily": "every day", "weekdays": "every weekday", "weekly": "every week"}


def following(t: float, repeat: str, now: float) -> float:
    """The next time a repeating reminder is due. Counted in days, so that it keeps its hour when the clocks change."""
    when = dt.datetime.fromtimestamp(t)
    while when.timestamp() <= now or repeat == "weekdays" and when.weekday() > 4:
        when += dt.timedelta(days=7 if repeat == "weekly" else 1)
    return when.timestamp()


class Reminders:
    def __init__(self, path: Path, host, announce):
        self.path, self.host, self.announce = path, host, announce
        self._timer = None
        self.last = ""                                                   # the one announced most recently, for "snooze"
        try:
            self.items = [(float(i[0]), str(i[1]), i[2] if len(i) > 2 and i[2] in REPEATS else "") for i in json.loads(path.read_text("utf-8"))]
        except (OSError, ValueError, TypeError, IndexError):
            self.items = []

    def start(self):
        now = dt.datetime.now().timestamp()
        missed = self._take(now - 60)
        if missed:
            self.announce("While I was away: " + "; ".join(missed[:3]) + ".")
        self._arm()

    def _take(self, until: float) -> list[str]:
        """Removes what was due by then, and puts repeating ones back for their next time."""
        due = [i for i in self.items if i[0] <= until]
        if due:
            now = dt.datetime.now().timestamp()
            self.items = [i for i in self.items if i[0] > until] + [(following(t, r, max(now, t)), x, r) for t, x, r in due if r]
            self._save()
        return [x for _, x, _ in due]

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(sorted(self.items), ensure_ascii=False), "utf-8")
        os.replace(tmp, self.path)

    def _arm(self):
        self.host.cancel(self._timer)
        self._timer = None
        if self.items:
            wait = min(i[0] for i in self.items) - dt.datetime.now().timestamp()
            self._timer = self.host.after(int(max(0.05, min(wait, 86400)) * 1000), self._due)

    def _due(self):
        for x in self._take(dt.datetime.now().timestamp() + 0.5):
            self.last = x
            self.announce(x)
        self._arm()

    # The methods below are called from conversation threads.
    def add(self, text: str, in_minutes=None, at: str = "", date: str = "", repeat: str = "") -> str:
        now = dt.datetime.now()
        if repeat and repeat not in REPEATS:
            raise ValueError("repeat must be daily, weekdays or weekly")
        if at:
            h, m = (int(v) for v in at.split(":")[:2])
            when = now.replace(hour=h, minute=m, second=0, microsecond=0)
            if date:
                day = dt.date.fromisoformat(date)
                when = when.replace(year=day.year, month=day.month, day=day.day)
                if when <= now and not repeat:
                    raise ValueError("that time has already passed")
            elif when <= now:
                when += dt.timedelta(days=1)
            if repeat:
                when = dt.datetime.fromtimestamp(following(when.timestamp(), repeat, now.timestamp()))
        elif date or repeat:
            raise ValueError("give the clock time as well")
        elif in_minutes is not None and 0 < float(in_minutes) <= 60 * 24 * 366:
            when = now + dt.timedelta(minutes=float(in_minutes))
        else:
            raise ValueError("give in_minutes or a time")
        self.items.append((when.timestamp(), text.strip(), repeat))
        self._save()
        self.host.call(self._arm)
        return f"Reminder set for {self._when(when)}{', ' + REPEATS[repeat] if repeat else ''}: {text}"

    @staticmethod
    def _when(when: dt.datetime) -> str:
        days = (when.date() - dt.date.today()).days
        return f"{when:%H:%M}" + ("" if days == 0 else " tomorrow" if days == 1 else when.strftime(" on %A") if days < 7 else when.strftime(" on %A %d %B"))

    def describe(self) -> str:
        if not self.items:
            return "There are no reminders."
        return "\n".join(f"{i}. {self._when(dt.datetime.fromtimestamp(t))}{', ' + REPEATS[r] if r else ''}: {x}" for i, (t, x, r) in enumerate(sorted(self.items), 1))

    def cancel(self, number: int = 0, text: str = "") -> str:
        items = sorted(self.items)
        hit = items[number - 1] if 0 < number <= len(items) else next((i for i in items if text and text.lower() in i[1].lower()), items[0] if len(items) == 1 else None)
        if not hit:
            raise ValueError("no such reminder; list them first")
        self.items.remove(hit)
        self._save()
        self.host.call(self._arm)
        return f"Cancelled: {hit[1]}"
