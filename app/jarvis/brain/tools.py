"""The tools the AI may call, and the rules about when you are asked first.

Three levels:
  free     harmless or easily undone, and you just asked for it
  ask      shown to you with the exact detail; Allow, or hold the key and say yes
  strict   could destroy something or change the system: only a click on Allow counts

After the AI has read outside text in a turn (your screen, a web page, a file, the clipboard), actions
that such text could be trying to trigger are raised from "free" to "ask".
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from ..log import log
from .providers import Call

S = lambda d, **k: {"type": "string", "description": d, **k}                         # noqa: E731
E = lambda *v: {"type": "string", "enum": list(v)}                                   # noqa: E731


def _spec(tool, description, required=(), /, **props):
    return {"name": tool, "description": description, "schema": {"type": "object", "properties": props, "required": list(required)}}


SPECS = [
    _spec("look_at_screen", "Take one picture of the user's screen and see it. Use for anything they can see: errors, pages, videos, charts, apps.",
          region={"type": "array", "items": {"type": "integer"}, "description": "Optional zoom [left, top, right, bottom], each 0-1000, to read small print."},
          monitor={"type": "integer", "description": "Optional monitor number, left to right, if they name one."}),
    _spec("read_screen_text", "Exact text on screen by local OCR. Use for long passages, codes or numbers that must be copied precisely."),
    _spec("chess_advice", "Read the chessboard on screen and analyse it with Stockfish. Returns the position, best moves and evaluations.",
          my_color={**E("white", "black"), "description": "Only if the user said which side they play."},
          side_to_move={**E("white", "black"), "description": "Only if the user said whose turn it is."},
          fen=S("Optional FEN to analyse instead of the screen, for example after a hypothetical move.")),
    _spec("open_app", "Open an installed application, a Windows folder or a settings page by name.", ["name"], name=S("e.g. Chrome, Visual Studio Code, Downloads, sound settings")),
    _spec("open_website", "Open a web address or a search in the default browser.", url=S("Full address"), search=S("Search terms, instead of url")),
    _spec("window", "List open windows, or focus, minimize, maximize, restore or close one.", ["action"],
          action=E("list", "focus", "minimize", "maximize", "restore", "close"), title=S("Window or program name; omit for the current window")),
    _spec("volume", "Read or change the Windows volume.", level={"type": "integer", "description": "0-100"}, change={"type": "integer", "description": "Relative, e.g. -10"},
          mute={"type": "boolean"}),
    _spec("media", "Control whatever is playing.", ["action"], action=E("play_pause", "next", "previous", "stop")),
    _spec("type_text", "Type text at the cursor in the user's current window.", ["text"], text=S("Exactly what to type"), press_enter={"type": "boolean"}),
    _spec("press_keys", "Press a key combination in the current window.", ["keys"], keys=S("e.g. ctrl+c, alt+left, f11, space")),
    _spec("clipboard", "Read or replace the clipboard text.", ["action"], action=E("read", "write"), text=S("For write")),
    _spec("files", "Find files by name, list a folder, read a text or Word file, or open something.", ["action"], action=E("find", "list", "read", "open"),
          query=S("For find: words in the file name"), path=S("Folder or file; may start with desktop, documents or downloads")),
    _spec("change_file", "Create, append to, copy, move, rename or delete a file or folder. Deleting means the Recycle Bin.", ["action", "path"],
          action=E("create", "append", "create_folder", "copy", "move", "delete"), path=S("What to change"), to=S("Destination for copy, move or rename"), content=S("Text for create or append")),
    _spec("run_powershell", "Run one PowerShell command when no other tool fits. The user always sees it and must allow it.", ["command", "purpose"],
          command=S("The command"), purpose=S("What it does, in one plain sentence")),
    _spec("pc_status", "CPU, memory, battery, disks and the programs using most memory."),
    _spec("reminder", "Set, list or cancel a spoken reminder or timer.", ["action"], action=E("set", "list", "cancel"), text=S("What to remind them of"),
          in_minutes={"type": "number"}, at=S("Clock time HH:MM, 24-hour, instead of in_minutes"), number={"type": "integer", "description": "For cancel"}),
    _spec("recall", "Search and read the user's own notes: people, projects, plans, decisions, past days. Returns the best matching notes.",
          query=S("Words to look for; a day as YYYY-MM-DD"), note=S("Instead: the exact title of one note to read in full"),
          days={"type": "integer", "description": "Instead, or to narrow the query: only the daily notes of the last so many days"}),
    _spec("remember", "Save one lasting fact in the user's notes, or remove one.", ["action", "fact"], action=E("add", "remove"),
          fact=S("One short sentence that makes sense on its own, with real dates. To remove: the words of the fact."),
          where={**E("facts", "person", "project", "today"), "description": "facts: short and useful in any conversation. person or project: about one of them, give title. today: something that happened today."},
          title=S("Name of the person or project")),
    _spec("power", "Lock, sleep, restart, shut down or sign out.", ["action"], action=E("lock", "sleep", "restart", "shutdown", "sign_out")),
]

CALM_KEYS = {"ctrl+c", "ctrl+v", "ctrl+x", "ctrl+z", "ctrl+y", "ctrl+a", "ctrl+s", "ctrl+f", "ctrl+t", "ctrl+tab", "ctrl+shift+tab", "ctrl+shift+t", "ctrl+plus", "ctrl+=", "ctrl+-", "ctrl+0",
             "ctrl+home", "ctrl+end", "alt+left", "alt+right", "alt+tab", "space", "esc", "escape", "left", "right", "up", "down", "home", "end", "pageup", "pagedown", "tab", "f5", "f11",
             "win+d", "win+left", "win+right", "win+up", "win+down", "win+shift+s", "m", "k", "j", "l", "f", "ctrl+w"}
OUTSIDE = {"look_at_screen", "read_screen_text", "clipboard", "files", "run_powershell", "recall"}


class Declined(Exception):
    pass


class Toolbox:
    def __init__(self, pc, eyes, helper, memory, reminders, ask, config, status=lambda text: None, chess=None):
        """pc: win.actions   eyes: Eyes   ask(question, detail, strict) -> bool   status(text): short note on the overlay"""
        self.pc, self.eyes, self.helper, self.memory, self.reminders, self.ask, self.config, self.status, self.chess = pc, eyes, helper, memory, reminders, ask, config, status, chess
        self.apps = None
        self.saved = lambda where, text, gone: None                 # told about every change to the notes, so that none goes unseen

    def specs(self) -> list:
        c = self.config
        off = set()
        if not c["vision.enabled"]:
            off |= {"look_at_screen", "read_screen_text", "chess_advice"}
        elif c["vision.consent"] == "text":
            off.add("look_at_screen")
        if not c["actions.enabled"]:
            off |= {"open_app", "open_website", "window", "media", "type_text", "press_keys", "clipboard", "change_file", "run_powershell", "power", "files"}
        if not hasattr(self.memory, "recall"):
            off.add("recall")
        return [s for s in SPECS if s["name"] not in off]

    def run(self, call: Call, turn) -> dict:
        t = time.perf_counter()
        ok = True
        try:
            if call.bad:
                raise ValueError(call.bad)
            fn = getattr(self, "do_" + call.name, None)
            if fn is None or call.name not in {s["name"] for s in self.specs()}:
                raise ValueError(f"there is no tool called {call.name}")
            out = fn(turn, **{k: v for k, v in call.args.items() if v is not None})
            if call.name in OUTSIDE:
                turn.outside = True
        except Declined:
            out = "The user declined. Do not do it another way; acknowledge briefly."
        except TypeError as e:
            ok, out = False, f"Wrong arguments: {e}"
        except Exception as e:                                       # the AI gets the reason and can explain it or try differently
            ok, out = False, f"It did not work: {e}"
            if type(e).__name__ not in ("ActionError", "ValueError", "HelperError"):
                log.exception("tool %s", call.name)
        log.info("tool %s: %s in %d ms", call.name, "ok" if ok else "failed", (time.perf_counter() - t) * 1000)
        parts = out if isinstance(out, list) else [{"t": "text", "text": str(out) or "Done."}]
        return {"id": call.id, "name": call.name, "parts": parts, "error": not ok}

    def _need(self, question: str, detail: str = "", strict: bool = False):
        if not self.ask(question, detail, strict):
            raise Declined

    # -- seeing
    def do_look_at_screen(self, turn, region=None, monitor=None):
        return self.eyes.look(turn, region, monitor)

    def do_read_screen_text(self, turn):
        return self.eyes.text(turn)

    def do_chess_advice(self, turn, my_color="", side_to_move="", fen=""):
        self.status("Consulting Stockfish")
        return self.chess(turn, my_color, side_to_move, fen)

    # -- applications and windows
    def do_open_app(self, turn, name):
        return f"Opened {self.apps.launch(name)}."

    def do_open_website(self, turn, url="", search=""):
        from urllib.parse import quote_plus, urlsplit
        if search:
            if turn.outside and not turn.said_all(search):
                self._need("Shall I open this search?", search)
            self.pc.open_url("https://www.google.com/search?q=" + quote_plus(search))
            return f"Opened a search for {search}."
        if not url:
            raise ValueError("give a url or a search")
        host = urlsplit(url if "//" in url else "//" + url).hostname or url
        if len(url) > 300 or turn.outside and not turn.said(host.removeprefix("www.").split(".")[0]):
            self._need("Shall I open this page?", url[:400])
        return f"Opened {self.pc.open_url(url)}."

    def do_window(self, turn, action, title=""):
        if action == "list":
            w = self.pc.windows()
            return "Open windows, front first:\n" + "\n".join(f"- {t} ({e})" for _, t, e in w[:25]) if w else "No windows are open."
        if action == "close" and turn.outside and not turn.said("close"):
            self._need("Shall I close this window?", title or "the current window")
        return f"Done: {action} {self.pc.window_action(action, title)}."

    def do_volume(self, turn, level=None, change=None, mute=None):
        from ..win.audio import system_volume
        now, muted = system_volume()
        target = level / 100 if level is not None else now + change / 100 if change is not None else None
        if target is not None and mute is None and muted and target > 0:
            mute = False
        now, muted = system_volume(target, mute)
        return f"Volume is {round(now * 100)} percent{', muted' if muted else ''}."

    def do_media(self, turn, action):
        self.pc.media(action)
        return "Done."

    def do_type_text(self, turn, text, press_enter=False):
        if turn.outside or press_enter or "\n" in text:
            self._need("Shall I type this" + (" and press Enter?" if press_enter else "?"), text[:600])
        self.pc.type_text(text, bool(press_enter))
        return "Typed."

    def do_press_keys(self, turn, keys):
        k = keys.lower().replace(" ", "")
        if k not in CALM_KEYS or turn.outside and not turn.said("press"):
            self._need("Shall I press these keys?", keys)
        self.pc.press(k)
        return "Pressed."

    def do_clipboard(self, turn, action, text=""):
        if action == "write":
            self.pc.set_clipboard(text)
            return "Copied to the clipboard."
        return self.pc.get_clipboard()[:12000] or "The clipboard has no text."

    # -- files and system
    def do_files(self, turn, action, query="", path=""):
        if action == "find":
            hits = self.pc.find_files(query, path)
            return "Newest first:\n" + "\n".join(f"- {p}" for p in hits) if hits else "No file with that name in the usual folders."
        p = self.pc.folder(path)
        if action == "list":
            if not p.is_dir():
                raise ValueError(f"{p} is not a folder")
            items = sorted(p.iterdir(), key=lambda q: (q.is_file(), q.name.lower()))
            return f"{p} holds {len(items)} items:\n" + "\n".join(("[folder] " if q.is_dir() else "") + q.name for q in items[:120])
        if action == "open":
            if turn.outside or p.suffix.lower() in (".exe", ".bat", ".cmd", ".ps1", ".vbs", ".msi", ".js", ".scr", ".reg", ".lnk"):
                self._need("Shall I open this?", str(p), p.suffix.lower() in (".reg", ".msi", ".scr", ".vbs", ".js"))
            if not p.exists():
                raise ValueError(f"there is nothing at {p}")
            self.pc.shell_open(str(p))
            return f"Opened {p.name}."
        if turn.outside and not turn.said(p.stem):
            self._need("Shall I read this file?", str(p))
        self.status(f"Reading {p.name[:40]}")
        return f"Contents of {p}:\n{self.pc.read_text(p)}"

    def do_change_file(self, turn, action, path, to="", content=""):
        p = self.pc.resolve(path)
        target = self.pc.resolve(to) if to else None
        self.pc.guard_location(p)
        if target is not None and len(target.parts) and "\\" not in to and "/" not in to:
            target = p.parent / to                                    # a bare name means "rename it here"
        if action not in ("create", "create_folder") or turn.outside:
            q = {"delete": "Shall I move this to the Recycle Bin?", "move": "Shall I move or rename this?", "copy": "Shall I copy this?", "append": "Shall I add to this file?"}
            self._need(q.get(action, "Shall I create this?"), str(p) + (f"\nto {target}" if target else "") + (f"\n{content[:240]}" if content and action == "append" else ""))
        return self.pc.change_file(action, p, target, content)

    def do_run_powershell(self, turn, command, purpose=""):
        strict = bool(self.pc.DANGEROUS.search(command)) or len(command) > 900
        self._need((purpose.strip().rstrip(".") or "Run a command") + ". Shall I run this?", command[:1500], strict)
        self.status("Running a command")
        return self.pc.run_powershell(command)

    def do_pc_status(self, turn):
        return "\n".join(f"{k}: {v}" for k, v in self.pc.status().items() if v not in (None, {}))

    def do_reminder(self, turn, action, text="", in_minutes=None, at="", number=0):
        if action == "list":
            return self.reminders.describe()
        if action == "cancel":
            return self.reminders.cancel(int(number or 0), text)
        return self.reminders.add(text or "your reminder", in_minutes, at)

    def do_recall(self, turn, query="", note="", days=0):
        self.status("Looking in your notes")
        return self.memory.recall(query, note, days)

    def do_remember(self, turn, action, fact, where="facts", title=""):
        outside = turn.outside or getattr(turn, "searched", False)
        notes = self.memory if hasattr(self.memory, "recall") else None
        if action == "remove":
            if notes is None:
                return "Forgotten." if self.memory.remove(fact) else "I had nothing stored about that."
            hits = notes.find(fact)
            if not hits:
                return "There is nothing in the notes about that."
            if len(hits) > 1:
                return "Nothing removed yet. Ask which one they mean:\n" + "\n".join(f"- {h.text} (in {notes.label(h.path)})" for h in hits[:6])
            h = hits[0]
            if outside or not h.own:                                  # a line you wrote yourself is only removed with your consent
                self._need("Shall I remove this from your notes?", f"{h.text}\nin {notes.label(h.path)}")
            notes.delete(h)
            self.saved(notes.label(h.path), h.text, True)
            return f"Removed from {notes.label(h.path)}: {h.text}"
        if outside and not turn.said_all(fact):
            self._need("Shall I remember this?", fact)
        if notes is None:
            self.memory.add(fact)
            return "Stored."
        place, new = notes.add(fact, where or "facts", title)
        if not new:
            return f"That was already in {place}."
        self.saved(place, fact, False)
        return f"Saved in {place}. Mention it in a few words."

    def do_power(self, turn, action):
        if action != "lock":
            self._need({"sleep": "Shall I put the PC to sleep?", "restart": "Shall I restart the PC?", "shutdown": "Shall I shut down the PC?", "sign_out": "Shall I sign you out?"}[action],
                       "Unsaved work in open programs could be lost." if action != "sleep" else "")
        self.pc.power(action)
        return {"lock": "Locked.", "sleep": "Going to sleep."}.get(action, "It will happen in 20 seconds.")


class Memory:
    """Facts you asked JARVIS to keep. A plain text file you can read, edit or delete."""

    def __init__(self, path: Path):
        self.path = path

    def all(self) -> list[str]:
        try:
            return [x[2:].strip() for x in self.path.read_text("utf-8").splitlines() if x.startswith("- ")][:60]
        except OSError:
            return []

    def _save(self, facts):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("Things you asked JARVIS to remember. Edit freely, one per line, starting with a dash.\n\n" + "".join(f"- {f}\n" for f in facts), "utf-8")

    def add(self, fact: str):
        fact = re.sub(r"\s+", " ", fact).strip()[:300]
        facts = self.all()
        if fact and fact.lower() not in (f.lower() for f in facts):
            self._save(facts + [fact])

    def remove(self, about: str) -> bool:
        words = {w for w in re.findall(r"\w{3,}", about.lower())}
        facts = self.all()
        keep = [f for f in facts if len(words & set(re.findall(r"\w{3,}", f.lower()))) < max(1, min(2, len(words)))]
        if len(keep) == len(facts):
            return False
        self._save(keep)
        return True
