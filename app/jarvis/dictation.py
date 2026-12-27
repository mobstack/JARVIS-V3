"""Hold the second key, speak, let go: your words are typed where the cursor is. No AI takes part, and the log does not say what they were."""
from __future__ import annotations

import re

_UM = re.compile(r"(?:(?<=^)|(?<=\s))(?:um+|uh+|uhm+|erm+)\b[,.]?\s*", re.I)


def written(text: str) -> str:
    """What was heard, as it should appear: without "um", a few words without a full stop, sentences with a space for the next one."""
    out = _UM.sub("", text).strip()
    if out and out != text.strip():
        out = out[0].upper() + out[1:]
    if len(out.split()) <= 3:
        return out.rstrip(".")
    return out + " "
