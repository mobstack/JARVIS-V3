"""Using the PC like a person: the mouse and the buttons, fields and links of any program.

Your order gives JARVIS the mouse for that one request. If you did not clearly ask for it, he asks once.
Even then he asks before every click that sends, deletes, buys, installs, signs in or agrees to something, and a click
that pays only counts with a click of yours. Take the mouse yourself, or press the talk key, and he stops.
"""
from __future__ import annotations

import re
import time

from .quick import clean
from .vault import fold

ORDER = re.compile(r"\b(click|press|tap|scroll|drag|tick|untick|select|choose|type|fill|enter|mouse|control|take over|do it for me|go to|navigate|switch (on|off|to)|turn (on|off)|change|log|sign|search|open|play|use|set|write|put|find|close|start|add|save|submit|send|post|delete|remove|install|buy|order|continue|next|accept|confirm|move|copy|paste|play|pause)\b", re.I)
ASKING = re.compile(r"^(what|why|how|who|whose|which|when|where|is|are|was|were|does|do|did|should|shall|explain|tell me|read|summari[sz]e|describe)\b", re.I)
PAYS = re.compile(r"\b(buy|pay|purchase|checkout|check out|place (the |your )?order|order now|donate|bid|transfer|withdraw|deposit|kupit|zaplatit|platba|objednat|previest)\b")
RISKY = re.compile(r"\b(send|submit|post|publish|tweet|share|reply|delete|remove|erase|clear|empty|uninstall|install|format|reset|restore|confirm|accept|agree|allow|authori[sz]e|grant|approve|apply|subscribe|unsubscribe|sign (in|up|out)|"
                   r"log ?(in|out|off)|shut ?down|restart|overwrite|replace|discard|don'?t save|run|execute|disable|turn off|block|report|invite|call|join|merge|push|leave|yes|ok|continue|"
                   r"odoslat|poslat|zverejnit|zdielat|odpovedat|zmazat|vymazat|odstranit|odinstalovat|instalovat|potvrdit|suhlasim|prijat|povolit|prihlasit|odhlasit|registrovat|neulozit|nahradit|spustit|vypnut|ano|pokracovat)\b")
PROGRAM = re.compile(r"\.(exe|bat|cmd|ps1|msi|vbs|js|scr|reg|lnk)$", re.I)
SEARCH = re.compile(r"\b(search|find|hladat|vyhladat|hladaj|vyhladavanie)")
TERMINALS = {"cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "conhost.exe", "mintty.exe", "bash.exe", "wsl.exe", "python.exe", "code.exe", "regedit.exe", "taskmgr.exe", "mmc.exe"}
SHOWN = 90
POINTING = re.compile(r"\b(click|press|tap|tick|untick|check (?=(the|this|that|my) [\w ]*?(box|option|item))|uncheck|type|fill|select|choose|scroll|switch (on|off)|turn (on|off)|enable|disable|submit|go to the (next|previous|last|first))(\b|(?<=check ))", re.I)


def ordered(heard: str) -> bool:
    return bool(ORDER.search(heard)) and not ASKING.match(clean(heard))


def points_at_window(heard: str) -> bool:
    """Clearly about something in the window in front, so that it is worth reading before the AI is asked."""
    return bool(POINTING.search(heard)) and not ASKING.match(clean(heard))


class Hands:
    def __init__(self, box, mouse, pc):
        """box: the Toolbox, for its permission questions, status line, helper and eyes"""
        self.box, self.mouse, self.pc = box, mouse, pc
        self.controls: dict[str, list] = {}
        self.window = (0, "", "")
        self._count = 0
        self._left_at: tuple[int, int] | None = None
        self._turn = None
        self._woken: set[int] = set()
        self._brief = False                                              # in the middle of several steps: no list in between

    # ---------------------------------------------------------------- may he?
    def allowed(self, turn, what: str) -> None:
        if self._turn is not turn:
            self._turn, self._left_at, self.controls = turn, None, {}
        if not getattr(turn, "control", False):
            if not ordered(turn.heard):
                self._need("Shall I use the mouse and keyboard for this?", what)
            turn.control = True
        self._still_wanted(turn)

    def _still_wanted(self, turn) -> None:
        if turn.cancelled:
            raise ValueError("interrupted")
        if self._left_at:
            (x, y), (a, b) = self.mouse.position(), self._left_at
            if abs(x - a) + abs(y - b) > 60:
                self._left_at = None
                turn.control = False
                turn.heard = ""                                          # the order is used up: going on needs a yes
                raise ValueError("the user has taken the mouse, so stop here and say how far you got")

    def _need(self, question: str, detail: str, strict: bool = False) -> None:
        self.box._need(question, detail, strict)
        self._left_at = None                                             # answering may have moved the mouse

    def careful(self, turn, names: list[str], verb: str = "click") -> None:
        """Asks when a click could do something that cannot be taken back. names: what Windows calls it, and what the AI calls it."""
        text = fold(" / ".join(n for n in names if n))
        where = f"{names[0] or names[-1] or 'something without a name'}\nin {self.window[1][:90]}"
        if PAYS.search(text):
            self._need(f"Shall I {verb} this? It may cost money.", where, True)
        elif RISKY.search(text) or PROGRAM.search(names[0]):
            by_name = names[0] and turn.said(names[0]) and re.search(r"\b(click|press|tap|hit)\b", turn.heard, re.I)
            if not by_name:
                self._need(f"Shall I {verb} this?", where)

    def may_type(self, turn, text: str, enter: bool) -> bool:
        """During a request that has the mouse, plain typing needs no question. Enter does, except for a search you asked for."""
        if not getattr(turn, "control", False):
            return False
        self._still_wanted(turn)
        kind, name, secret = self.box.helper.focused()
        if secret:
            raise ValueError("this is a password field. The user has to type passwords themselves")
        if "\n" in text or enter and not (SEARCH.search(fold(name)) and self.pc.front()[2].lower() not in TERMINALS and turn.said_all(text)):
            return False
        return True

    def may_press(self, turn, keys: str) -> bool:
        """space would press whatever button has the focus, and a terminal runs what is pasted into it."""
        if not getattr(turn, "control", False):
            return False
        self._still_wanted(turn)
        return keys != "space" and self.pc.front()[2].lower() not in TERMINALS

    # ---------------------------------------------------------------- doing
    def show(self, turn, note: str = "") -> str:
        """What can be used in the window in front, each with a ref."""
        self.window = h, title, exe = self.pc.front()
        found, seen, raw = [], set(), self.box.helper.controls(h)
        if len(raw) < 20 and any(c[0] == "document" for c in raw) and h not in self._woken and not turn.wait(0.5):
            raw = self.box.helper.controls(h)                            # browsers only begin to describe a page once somebody asks
        self._woken.add(h)
        for c in raw:
            key = (c[0], c[1], c[2] // 4, c[3] // 4)
            if key not in seen and (c[1] or c[0] in ("field", "combobox", "document")):
                seen.add(key)
                found.append(c)
        rank = {"field": 0, "combobox": 0, "document": 0, "menu item": 1, "button": 1, "checkbox": 1, "option": 1, "tab": 1, "link": 2}
        best = sorted(range(len(found)), key=lambda i: (rank.get(found[i][0], 3), i))[:SHOWN]
        known = {(c[0], c[1], *c[2:6]): r for r, c in self.controls.items()}     # what has not changed keeps its ref, so that several steps can be planned at once
        self.controls, lines = {}, []
        for i in sorted(best):
            c = found[i]
            ref = known.get((c[0], c[1], *c[2:6]))
            if ref is None or ref in self.controls:
                self._count += 1
                ref = f"c{self._count}"                                  # never given to something else, so that an old ref cannot hit the wrong thing
            self.controls[ref] = c
            lines.append(f"{ref} {c[0]} \"{c[1][:80]}\"" + ("" if c[6] else " (greyed out)") + (" (password)" if c[7] else ""))
        more = f"\n({len(found) - len(best)} more are not shown)" if len(found) > len(best) else ""
        return (note + "\n" if note else "") + f"Window in front: {title} ({exe})\n" + ("\n".join(lines) + more if lines else "This program does not tell what it contains. Use look_at_screen, then x and y.")

    def _target(self, ref, x, y, what) -> tuple[int, int, list[str]]:
        if ref:
            c = self.controls.get(ref)
            if c is None:
                raise ValueError("that ref is out of date; use action controls again")
            if not c[6]:
                raise ValueError(f"{c[1]} is greyed out")
            px, py, names = c[2] + c[4] // 2, c[3] + c[5] // 2, [c[1], what]
            under = self.box.helper.element_at(px, py)[1]                # the window may have changed since the list was made
            if under and under != c[1]:
                names.append(under)
        else:
            f = getattr(self.box.eyes, "frame", None)
            if f is None or x is None or y is None:
                raise ValueError("give a ref from action controls, or take a picture with look_at_screen first and give x and y in it")
            if not (0 <= x <= 1000 and 0 <= y <= 1000):
                raise ValueError("x and y go from 0 to 1000")
            px, py = f[0] + int(x * f[2] / 1000), f[1] + int(y * f[3] / 1000)
            names = [self.box.helper.element_at(px, py)[1], what]
        if self.mouse.is_ours(px, py):
            raise ValueError("that belongs to JARVIS himself, which only the user may operate")
        return px, py, names

    def act(self, turn, action, ref="", x=None, y=None, to_x=None, to_y=None, what="", text="", direction="down", amount=5) -> str:
        self.allowed(turn, what or action)
        if not self.window[0] or action == "controls":
            self.window = self.pc.front()
        if action == "controls":
            self.box.status("Looking at the window")
            return self.show(turn)
        if action == "scroll":
            px, py = self._target(ref, x, y, what)[:2] if ref or x is not None else self.pc.middle(self.window[0])
            if self.mouse.is_ours(px, py):
                raise ValueError("JARVIS's own window is in the way")
            self.mouse.scroll(px, py, (1 if direction == "up" else -1) * max(1, min(30, int(amount))))
            return self._done(turn, "Scrolled.")
        px, py, names = self._target(ref, x, y, what)
        label = (names[0] or what or "it")[:50]
        if action == "drag":
            qx, qy, _ = self._target("", to_x, to_y, what)
            self._need("Shall I drag this?", f"{label}\nin {self.window[1][:90]}")
            self._still_wanted(turn)
            self.mouse.drag(px, py, qx, qy)
            return self._done(turn, "Dragged.")
        if action == "fill":
            c = self.controls.get(ref)
            if not c or c[0] not in ("field", "combobox"):
                raise ValueError("fill needs the ref of a field; for a document click it and use type_text")
            if c[7]:
                raise ValueError("this is a password field. The user has to type passwords themselves")
            if "\n" in text:
                raise ValueError("one line only")
            self.box.status(f"Filling in {label}")
            self.mouse.click(px, py)
            self._left_at = self.mouse.position()
            if self.box.helper.focused()[2]:
                raise ValueError("this is a password field. The user has to type passwords themselves")
            self.pc.press("ctrl+a")
            self.pc.type_text(text)
            return self._done(turn, f"Filled in {label}. Nothing has been sent yet.")
        if action not in ("click", "double_click", "right_click"):
            raise ValueError("unknown action")
        if action != "right_click":
            self.careful(turn, names, action.replace("_", "-"))
        self._still_wanted(turn)
        self.box.status(f"Clicking {label}")
        self.mouse.click(px, py, "right" if action == "right_click" else "left", 2 if action == "double_click" else 1)
        return self._done(turn, f"Clicked {label}.")

    def _done(self, turn, note: str) -> str:
        """Every step returns what the window looks like now, so that the next one is not a guess."""
        self._left_at = self.mouse.position()
        if self._brief:
            turn.wait(0.08)
            return note
        self._settle(turn)
        return note if turn.cancelled else self.show(turn, note)

    def _settle(self, turn, seconds: float = 1.2) -> None:
        """Waits until the window has stopped changing, and no longer."""
        before, end = None, time.monotonic() + seconds
        while time.monotonic() < end and not turn.wait(0.1):
            h = self.pc.front()[0]
            now = (h, self.box.helper.controls(h))
            if now == before:
                return
            before = now

    def steps(self, turn, steps: list) -> str:
        """Several steps in one go. Stops at the first that fails, is refused, or whose target is no longer where it was."""
        from .tools import Declined
        done: list[str] = []
        self._brief = True
        try:
            for s in steps[:20]:
                s = {k: v for k, v in s.items() if v is not None}
                if done and s.get("ref"):
                    self.show(turn)
                    if s["ref"] not in self.controls:                    # perhaps still loading
                        self._settle(turn)
                        self.show(turn)
                done.append(self.act(turn, s.pop("action", "click"), **s))
        except Declined:
            done.append("The user declined the next step. Do not do it another way; acknowledge briefly.")
        except (ValueError, TypeError, OSError) as e:
            if turn.cancelled or not done:
                raise
            done.append(f"Then it stopped: {e}. The steps after that were not done.")
        finally:
            self._brief = False
        self._settle(turn)
        return self.show(turn, " ".join(done))
