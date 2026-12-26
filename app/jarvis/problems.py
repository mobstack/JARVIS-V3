"""When you say "that went wrong", the last few minutes are saved in data\\problems, on this PC only, so that the cause can be found.

This is the one place where what was said is written down, and only because you asked for it.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from .brain.quick import clean

WRONG = re.compile(r"^(?:(?:no|oh)[, ]+)?(?:that|this|it|something|the last (?:one|thing|answer|command))(?: just| has| really)? (?:went|gone) (?:all |completely |horribly )?wrong\b[,.:;! ]*(?P<a>.*)$|"
                   r"^(?:report|save|note|log) (?:a|that|this|the) (?:problem|mistake|bug|failure)\b[,.:;! ]*(?P<b>.*)$", re.I | re.S)


def complaint(text: str) -> str | None:
    """What you added after "that went wrong", "" when nothing, None when this is not a complaint."""
    m = WRONG.match(clean(text))
    return (m["a"] or m["b"] or "").strip() if m else None


def save(folder: Path, remark: str, said: list[tuple[float, str, str]], steps: list[dict], logfile: Path, minutes: float = 10) -> Path:
    now = time.time()
    said = [s for s in said if s[0] > now - 60 * minutes][-12:] or said[-4:]
    since = min((s[0] for s in said), default=now - 60 * minutes) - 5
    at = lambda t: time.strftime("%H:%M:%S", time.localtime(t))          # noqa: E731
    lines = [f"# Problem on {time.strftime('%Y-%m-%d at %H:%M')}", "", f"Remark: {remark or '(none)'}", "", "## Said", *(f"- {at(t)} {who}: {text}" for t, who, text in said), "", "## Tools"]
    lines += [f"- {at(s['at'])} {s['name']} {json.dumps(s['args'], ensure_ascii=False)[:600]} -> {'FAILED ' if s['error'] else ''}{s['ms']} ms: {s['text'][:400]!r}" for s in steps if s["at"] >= since] or ["- none"]
    lines += ["", "## Log", "```"]
    try:
        start = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(since))
        lines += [x for x in logfile.read_text("utf-8", "replace").splitlines()[-400:] if x[:19] >= start]
    except OSError:
        pass
    folder.mkdir(parents=True, exist_ok=True)
    base, n = time.strftime("%Y-%m-%d %H.%M.%S"), 1
    while (path := folder / f"{base}{f' ({n})' if n > 1 else ''}.md").exists():
        n += 1
    path.write_text("\n".join([*lines, "```", ""]), "utf-8")
    return path
