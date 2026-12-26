"""Your own spoken shortcuts: "study time" stands for several commands, kept as the sentences you would say. data\\shortcuts.json."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .brain.quick import STOP, clean, yes_or_no

flat = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())                     # noqa: E731


class Shortcuts:
    def __init__(self, path: Path):
        self.path = path
        try:
            self.all = {str(k): [str(x) for x in v] for k, v in json.loads(path.read_text("utf-8")).items() if isinstance(v, list) and v}
        except (OSError, ValueError, AttributeError):
            self.all = {}

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.all, indent=2, ensure_ascii=False), "utf-8")
        os.replace(tmp, self.path)

    def match(self, text: str) -> tuple[str, list[str]] | None:
        said = {flat(clean(text)), flat(re.sub(r"^(run|start|do|activate|it's|it is) (my |the )?", "", clean(text))), flat(text)}
        return next(((k, v) for k, v in self.all.items() if flat(k) in said), None)

    def add(self, phrase: str, steps: list[str]) -> str:
        phrase, steps = clean(phrase), [re.sub(r"\s+", " ", s).strip()[:300] for s in steps if s.strip()]
        if len(flat(phrase)) < 3 or len(phrase) > 60:
            raise ValueError("the phrase must be a few words")
        if STOP.match(phrase) or yes_or_no(phrase) is not None:
            raise ValueError("that phrase already means something else; choose another")
        if not 1 <= len(steps) <= 12:
            raise ValueError("give one to twelve steps")
        old = self.match(phrase)
        if old:
            del self.all[old[0]]
        self.all[phrase] = steps
        self._save()
        return f"Saved{' in place of the old one' if old else ''}: \"{phrase}\" now means: {'; '.join(steps)}."

    def remove(self, phrase: str) -> str:
        hit = self.match(phrase)
        if not hit:
            raise ValueError("there is no such shortcut")
        del self.all[hit[0]]
        self._save()
        return f"Removed the shortcut \"{hit[0]}\"."

    def describe(self) -> str:
        return "\n".join(f'- "{k}": {"; ".join(v)}' for k, v in self.all.items()) or "There are no shortcuts yet."
