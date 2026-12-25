"""Spoken reminders and timers. They survive a restart; one Windows timer waits for the next one due."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path


class Reminders:
    def __init__(self, path: Path, host, announce):
        self.path, self.host, self.announce = path, host, announce
        self._timer = None
        try:
            self.items = [(float(t), str(x)) for t, x in json.loads(path.read_text("utf-8"))]
        except (OSError, ValueError):
            self.items = []

    def start(self):
        now = dt.datetime.now().timestamp()
        missed = [x for t, x in self.items if t < now - 60]
        self.items = [(t, x) for t, x in self.items if t >= now - 60]
        if missed:
            self._save()
            self.announce("While I was away: " + "; ".join(missed[:3]) + ".")
        self._arm()

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(sorted(self.items), ensure_ascii=False), "utf-8")

    def _arm(self):
        self.host.cancel(self._timer)
        self._timer = None
        if self.items:
            wait = min(t for t, _ in self.items) - dt.datetime.now().timestamp()
            self._timer = self.host.after(int(max(0.05, min(wait, 86400)) * 1000), self._due)

    def _due(self):
        now = dt.datetime.now().timestamp()
        due = [x for t, x in self.items if t <= now + 0.5]
        if due:
            self.items = [(t, x) for t, x in self.items if t > now + 0.5]
            self._save()
            for x in due:
                self.announce(x)
        self._arm()

    # The methods below are called from conversation threads.
    def add(self, text: str, in_minutes=None, at: str = "") -> str:
        now = dt.datetime.now()
        if at:
            h, m = (int(v) for v in at.split(":")[:2])
            when = now.replace(hour=h, minute=m, second=0, microsecond=0)
            if when <= now:
                when += dt.timedelta(days=1)
        elif in_minutes is not None and 0 < float(in_minutes) <= 60 * 24 * 30:
            when = now + dt.timedelta(minutes=float(in_minutes))
        else:
            raise ValueError("give in_minutes or a time")
        self.items.append((when.timestamp(), text.strip()))
        self._save()
        self.host.call(self._arm)
        return f"Reminder set for {when:%H:%M}{'' if when.date() == now.date() else when.strftime(' on %A')}: {text}"

    def describe(self) -> str:
        if not self.items:
            return "There are no reminders."
        return "\n".join(f"{i + 1}. {dt.datetime.fromtimestamp(t):%a %H:%M} {x}" for i, (t, x) in enumerate(sorted(self.items)))

    def cancel(self, number: int = 0, text: str = "") -> str:
        items = sorted(self.items)
        hit = items[number - 1] if 0 < number <= len(items) else next((i for i in items if text and text.lower() in i[1].lower()), items[0] if len(items) == 1 else None)
        if not hit:
            raise ValueError("no such reminder; list them first")
        self.items.remove(hit)
        self._save()
        self.host.call(self._arm)
        return f"Cancelled: {hit[1]}"
