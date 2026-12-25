"""Turns a streamed reply into sentences that sound right when spoken."""
from __future__ import annotations

import re

_ABBREV = {"e.g.", "i.e.", "mr.", "mrs.", "ms.", "dr.", "prof.", "vs.", "etc.", "no.", "st.", "approx.", "fig.", "inc.", "ltd.", "jr.", "sr.", "a.m.", "p.m.", "u.s.", "u.k."}
_PIECES = {"K": "king", "Q": "queen", "R": "rook", "B": "bishop", "N": "knight"}
_END = re.compile(r"[.!?…]+[\"'”’)\]]*(?=\s)|\n+")
_SOFT = re.compile(r"[;:,—–](?=\s)")


def san_to_words(m: re.Match) -> str:
    piece, origin, takes, square, promo, check = m.groups()
    out = _PIECES[piece] + (f" from {origin}" if origin else "") + (" takes " if takes else " to ") + square
    if promo:
        out += " promoting to " + _PIECES[promo[1]]
    return out + {"+": ", check", "#": ", checkmate"}.get(check or "", "")


def pawn_to_words(m: re.Match) -> str:
    frm, square, promo, check = m.groups()
    out = (f"{frm} takes " if frm else "") + square + (" promoting to " + _PIECES[promo[1]] if promo else "")
    return out + {"+": ", check", "#": ", checkmate"}.get(check or "", "")


_RULES: list[tuple[re.Pattern, object]] = [(re.compile(p, f), r) for p, f, r in (
    (r"!?\[([^\]]*)\]\([^)]*\)", 0, r"\1"),                                                     # links: keep the words
    (r"https?://(?:www\.)?([\w.-]+)\S*", 0, r"\1"),
    (r"\*\*(.+?)\*\*", re.S, r"\1"), (r"(?<!\w)[*_](\S(?:.*?\S)?)[*_](?!\w)", 0, r"\1"), (r"`([^`]*)`", 0, r"\1"),
    (r"^\s{0,3}#{1,6}\s*", re.M, ""), (r"^\s*[-*•]\s+", re.M, ""), (r"^\s*>\s?", re.M, ""), (r"\|", 0, ", "),
    (r"[A-Za-z]:\\(?:[^\\\s\"]+\\)*([^\\\s\",;]+)", 0, r"\1"),                                  # paths: just the last name
    (r"\bO-O-O\b|\b0-0-0\b", 0, "castles queenside"), (r"\bO-O\b|\b0-0\b", 0, "castles kingside"),
    (r"(?<![A-Za-z])(\d+)\.(?:\.\.)?\s*(?=[KQRBN]?[a-h]?x?[a-h][1-8]\b)", 0, r""),             # move numbers
    (r"\b([KQRBN])([a-h]?[1-8]?)(x?)([a-h][1-8])(=[QRBN])?([+#])?(?!\w)", 0, san_to_words),
    (r"\b(?:([a-h])x)?([a-h][1-8])(=[QRBN])([+#])?(?!\w)", 0, pawn_to_words),
    (r"\b([a-h])x([a-h][1-8])()([+#])?(?!\w)", 0, pawn_to_words),
    (r"\b(Ctrl|Control)\s*\+\s*", re.I, "Control "), (r"\b(Alt|Shift)\s*\+\s*", re.I, r"\1 "), (r"\bWin(dows)?\s*\+\s*", re.I, "Windows "),
    (r"\be\.g\.,?", re.I, "for example,"), (r"\bi\.e\.,?", re.I, "that is,"), (r"\bvs\.?(?=\s)", re.I, "versus"), (r"\betc\.", re.I, "et cetera."),
    (r"(\d)\s*[–—-]\s*(\d)", 0, r"\1 to \2"), (r"\s*(?:->|→|⇒)\s*", 0, " to "), (r"≈|~(?=\d)", 0, "about "), (r"\s&\s", 0, " and "), (r"°\s*C\b", 0, " degrees"), (r"°\s*F\b", 0, " degrees Fahrenheit"), (r"°", 0, " degrees"),
    (r"(?<=\d)\s?GB\b", 0, " gigabytes"), (r"(?<=\d)\s?MB\b", 0, " megabytes"), (r"(?<=\d)\s?KB\b", 0, " kilobytes"), (r"(?<=\d)\s?GHz\b", 0, " gigahertz"),
    (r"\s+[—–]\s+", 0, ", "), (r"[—–]", 0, ", "), (r"\.{3,}|…", 0, "."), (r"[“”\"]", 0, ""),
    (r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]", 0, ""), (r"[*_#`~^<>{}\[\]\\]", 0, " "), (r"\s+([,.!?;:])", 0, r"\1"), (r",\s*,", 0, ","), (r"\s+", 0, " "),
)]


def speakable(text: str) -> str:
    for pattern, repl in _RULES:
        text = pattern.sub(repl, text)
    return text.strip(" ,;:-")


class Chunker:
    """Feed it text as it streams in; it hands back sentences as soon as they are complete.

    Anything between ``` fences is kept out of the speech and collected in .blocks for display.
    """

    def __init__(self, eager: bool = False):
        self.eager = eager                      # start speaking at the first comma: worth it for the slower voice
        self.buf = ""
        self.blocks: list[str] = []
        self._code: list[str] | None = None
        self._first = True

    def feed(self, delta: str) -> list[str]:
        self.buf += delta
        return self._drain(False)

    def end(self) -> list[str]:
        out = self._drain(True)
        if self._code is not None:
            self.blocks.append("".join(self._code) + self.buf)
            self._code = None
        elif self.buf.strip():
            out.append(self.buf.strip())
        self.buf = ""
        return out

    def _drain(self, final: bool) -> list[str]:
        out: list[str] = []
        while True:
            if self._code is not None:
                i = self.buf.find("```")
                if i < 0:
                    keep = 0 if final else 2                    # a fence may be split across two deltas
                    cut = max(0, len(self.buf) - keep)
                    self._code.append(self.buf[:cut])
                    self.buf = self.buf[cut:]
                    return out
                self._code.append(self.buf[:i])
                self.blocks.append(re.sub(r"^[\w+#.-]*\n", "", "".join(self._code)).rstrip())
                self._code, self.buf = None, self.buf[i + 3:]
                continue
            i = self.buf.find("```")
            head = self.buf if i < 0 else self.buf[:i]
            if i < 0 and not final and self.buf.endswith("`"):
                head = head.rstrip("`")
            taken = 0
            while True:
                j = self._break(head, taken)
                if j is None:
                    break
                s = head[taken:j].strip()
                taken = j
                if s:
                    out.append(s)
                    self._first = False
            if i >= 0:
                if head[taken:].strip():
                    out.append(head[taken:].strip())
                    self._first = False
                self._code, self.buf = [], self.buf[i + 3:]
                continue
            self.buf = self.buf[taken:]
            return out

    def _break(self, s: str, start: int) -> int | None:
        for m in _END.finditer(s, start):
            if m.group().startswith("\n"):
                return m.end()
            word = s[start:m.end()].rsplit(None, 1)[-1].lower().lstrip("(\"'")
            if word in _ABBREV or re.fullmatch(r"(?:[a-z]\.)+", word) or re.fullmatch(r"\d+\.", word):
                continue
            if m.end() - start < 12 and not self._first:       # keep very short sentences with what follows
                continue
            return m.end()
        n = len(s) - start
        if self.eager and self._first and n > 34:
            m = _SOFT.search(s, start + 18)
            if m:
                return m.end()
        if n > 260:
            cut = [m.end() for m in _SOFT.finditer(s, start + 60) if m.end() < start + 250]
            if cut:
                return cut[-1]
        return None
