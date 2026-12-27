"""The tools the AI may call, and the rules about when you are asked first.

Three levels:
  free     harmless or easily undone, and you just asked for it
  ask      shown to you with the exact detail; Allow, or hold the key and say yes
  strict   could destroy something or change the system: only a click on Allow counts

After the AI has read outside text in a turn (your screen, a web page, a file, the clipboard), actions
that such text could be trying to trigger are raised from "free" to "ask".
"""
from __future__ import annotations

import collections
import re
import time
from pathlib import Path

from ..log import log
from ..undo import Undo
from .hands import Hands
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
    _spec("browse", "Read the web yourself in a separate browser without a window or the user's sign-ins. search first, then open a result by number when the results alone do not answer. "
          "To use a page: controls lists what can be clicked or filled in.", ["action"], action=E("search", "open", "more", "controls", "fill", "click"), query=S("For search"),
          page=S("For open: the number of a search result, or a web address"), ref=S("For fill and click: the ref from controls"), text=S("For fill")),
    _spec("weather", "Current weather and forecast. Use this and not browse for any weather question.", place=S("Town; omit for where the user lives"),
          days={"type": "integer", "description": "1 to 7, default 3"}, home={"type": "boolean", "description": "true when the user has just said that they live there"}),
    _spec("open_website", "Show a page or a search in the user's own browser. Only when they ask you to open or show something: you cannot read it there. To find something out, use browse.", url=S("Full address"), search=S("Search terms, instead of url")),
    _spec("window", "List open windows, or focus, minimize, maximize, restore or close one.", ["action"],
          action=E("list", "focus", "minimize", "maximize", "restore", "close"), title=S("Window or program name; omit for the current window")),
    _spec("volume", "Read or change the Windows volume.", level={"type": "integer", "description": "0-100"}, change={"type": "integer", "description": "Relative, e.g. -10"},
          mute={"type": "boolean"}),
    _spec("brightness", "Read or change the brightness of the built-in screen.", level={"type": "integer", "description": "0-100"}, change={"type": "integer", "description": "Relative, e.g. -15"}),
    _spec("media", "Control whatever is playing.", ["action"], action=E("play_pause", "next", "previous", "stop")),
    _spec("type_text", "Type text at the cursor in the user's current window.", ["text"], text=S("Exactly what to type"), press_enter={"type": "boolean"}),
    _spec("press_keys", "Press a key combination in the current window.", ["keys"], keys=S("e.g. ctrl+c, alt+left, f11, space")),
    _spec("control", "Use the mouse inside any program on the user's PC, step by step, when they ask you to do something there. controls lists the buttons, fields and links of the window in front, each with a ref; "
          "then give all the steps you can foresee at once in steps, in order; the answer has the new list. If something is not listed, take a picture with look_at_screen and give x and y. Opening programs and web pages has its own tools.",
          steps={"type": "array", "description": "One or more steps, instead of the single action below", "items": {"type": "object", "required": ["action"], "properties": {
              "action": E("click", "double_click", "right_click", "fill", "scroll"), "ref": S("From the latest list"), "text": S("For fill"), "what": S("The thing you mean, in a few words"), "direction": E("down", "up"), "amount": {"type": "integer"}}}},
          action=E("controls", "click", "double_click", "right_click", "fill", "scroll", "drag"), ref=S("From the latest list, e.g. c12"),
          x={"type": "integer", "description": "Instead of ref: position in the latest picture, 0 (left) to 1000 (right)"}, y={"type": "integer", "description": "0 (top) to 1000 (bottom)"},
          to_x={"type": "integer", "description": "For drag"}, to_y={"type": "integer", "description": "For drag"}, what=S("The thing you mean, in a few words, e.g. Save button"), text=S("For fill: replaces what is in the field"),
          direction=E("down", "up"), amount={"type": "integer", "description": "For scroll: wheel steps, default 5"}),
    _spec("job", "Hand a bigger job to Claude Code, which works on its own on this PC for minutes: anything with a GitHub repository, programming, installing or setting up software from source, running and testing a project, "
          "or changing many files. JARVIS reports by himself when it is done. Not for what a single other tool can do.", ["action"], action=E("start", "continue", "status", "stop"),
          task=S("For start and continue: the whole job in the user's words, with every detail they gave, including what to run, test and report"),
          folder=S("For start: name or path of the existing project folder to work in; omit only for something new")),
    _spec("selected_text", "Text the user has selected in the window in front. read it when they say 'this' about a text or mention the selection. replace puts your text in its place, exactly as given: "
          "use it only when they want the text itself changed, such as 'make this polite' or 'fix the spelling'. When they want to know something about it, such as its meaning or a translation, just answer.", ["action"],
          action=E("read", "replace"), text=S("For replace: only the new text, without comments or quotation marks")),
    _spec("clipboard", "Read or replace the clipboard text.", ["action"], action=E("read", "write"), text=S("For write")),
    _spec("files", "Find files by name, list a folder, read a text, PDF, Word, Excel or PowerPoint file, or open something. The title of the window in front often names the file they mean by 'this PDF': find it by that name.", ["action"], action=E("find", "list", "read", "open"),
          query=S("For find: words in the file name"), path=S("Folder or file; may start with desktop, documents or downloads"), page={"type": "integer", "description": "For read: where to go on in a long document, as its end says"}),
    _spec("change_file", "Create, append to, copy, move, rename or delete a file or folder. Deleting means the Recycle Bin.", ["action", "path"],
          action=E("create", "append", "create_folder", "copy", "move", "delete"), path=S("What to change"), to=S("Destination for copy, move or rename"), content=S("Text for create or append")),
    _spec("run_powershell", "Run one PowerShell command when no other tool fits. The user always sees it and must allow it. Open a program, script or game with Start-Process, so that the command does not wait for it to be closed.", ["command", "purpose"],
          command=S("The command"), purpose=S("What it does, in one plain sentence")),
    _spec("pc_status", "CPU, memory, battery, disks and the programs using most memory."),
    _spec("reminder", "Set, list or cancel a spoken reminder or timer.", ["action"], action=E("set", "list", "cancel"), text=S("What to remind them of"),
          in_minutes={"type": "number"}, at=S("Clock time HH:MM, 24-hour, instead of in_minutes"),
          date=S("With at: the day as YYYY-MM-DD, if not the next time that hour comes"), repeat={**E("daily", "weekdays", "weekly"), "description": "With at, only if it should come back"}, number={"type": "integer", "description": "For cancel"}),
    _spec("calendar", "Read the user's calendar. It cannot be changed from here.", start=S("First day as YYYY-MM-DD; omit for today"), days={"type": "integer", "description": "How many days, 1 to 62; default 1"}),
    _spec("mail", "Read the user's inbox without marking anything as read. list gives senders and subjects, newest first; read gives one message in full. It cannot send, delete or change mail.", ["action"],
          action=E("list", "read"), unread={"type": "boolean", "description": "Only unread ones"}, query=S("For list: words to look for"), id={"type": "integer", "description": "For read: the id from the list"}),
    _spec("shortcut", "The user's own spoken shortcuts: a phrase that stands for several commands. add when they say something like 'when I say study time, open my notes and set the volume to 20'.", ["action"],
          action=E("add", "remove", "list"), phrase=S("The words they will say"), steps={"type": "array", "items": {"type": "string"}, "description": "For add: one short spoken command per step, in the user's words, such as 'set the volume to 20'"}),
    _spec("undo", "Take back the last thing you did to a file: moved, renamed, copied, created, added to or deleted. Not for changes inside a program; there, press ctrl+z."),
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
OUTSIDE = {"look_at_screen", "read_screen_text", "clipboard", "files", "run_powershell", "recall", "browse", "control", "calendar", "mail", "selected_text"}
REWORDING = re.compile(r"\b(?:make|rewrite|rephrase|reword|shorten|simplify|improve|polish|correct|fix|proofread|tidy|replace|change|turn|put|format|translate|expand|edit|write)\b", re.I)


def _from(step: str, heard: str) -> bool:
    """Is this step made of the user's own words? "45 minutes" may have been "forty five minute"."""
    said = {w[:5] for w in re.findall(r"[a-z]+", heard.lower())}
    words = [w[:5] for w in re.findall(r"[a-z]+", step.lower()) if len(w) > 3]
    return bool(words) and sum(w in said for w in words) >= 0.6 * len(words)


class Declined(Exception):
    pass


class Toolbox:
    def __init__(self, pc, eyes, helper, memory, reminders, ask, config, status=lambda text: None, chess=None):
        """pc: win.actions   eyes: Eyes   ask(question, detail, strict) -> bool   status(text): short note on the overlay"""
        self.pc, self.eyes, self.helper, self.memory, self.reminders, self.ask, self.config, self.status, self.chess = pc, eyes, helper, memory, reminders, ask, config, status, chess
        self.apps = self.web = self.jobs = self.accounts = self.shortcuts = None
        self.undo = Undo()
        self.trace: collections.deque = collections.deque(maxlen=40)      # the last steps, for "that went wrong"; memory only
        from ..win import mouse
        self.hands = Hands(self, mouse, pc)
        self.saved = lambda where, text, gone: None                 # told about every change to the notes, so that none goes unseen

    def specs(self) -> list:
        c = self.config
        off = set()
        if not c["vision.enabled"]:
            off |= {"look_at_screen", "read_screen_text", "chess_advice", "control"}
        elif c["vision.consent"] == "text":
            off.add("look_at_screen")
        if not c["actions.enabled"]:
            off |= {"open_app", "open_website", "window", "media", "type_text", "press_keys", "clipboard", "change_file", "run_powershell", "power", "files", "control", "undo", "selected_text", "brightness"}
        if self.accounts is None or not self.accounts.has_calendar:
            off.add("calendar")
        if self.accounts is None or not self.accounts.has_mail:
            off.add("mail")
        if self.shortcuts is None:
            off.add("shortcut")
        if self.jobs is None or not self.jobs.available or not c["actions.enabled"]:
            off.add("job")
        if not hasattr(self.memory, "recall"):
            off.add("recall")
        if not c["web.enabled"]:
            off |= {"browse", "weather"}
        elif self.web is None or not self.web.available:
            off.add("browse")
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
                turn.only_web = call.name == "browse" and (not turn.outside or getattr(turn, "only_web", False))
                turn.outside = True
        except Declined:
            out = "The user declined. Do not do it another way; acknowledge briefly."
        except TypeError as e:
            ok, out = False, f"Wrong arguments: {e}"
        except Exception as e:                                       # the AI gets the reason and can explain it or try differently
            ok, out = False, f"It did not work: {e}"
            if type(e).__name__ not in ("ActionError", "ValueError", "HelperError", "BrowserError", "JobError", "AccountError"):
                log.exception("tool %s", call.name)
        log.info("tool %s: %s in %d ms", call.name, "ok" if ok else "failed", (time.perf_counter() - t) * 1000)
        parts = out if isinstance(out, list) else [{"t": "text", "text": str(out) or "Done."}]
        self.trace.append({"at": time.time(), "name": call.name, "args": call.args, "text": " ".join(p.get("text", "(picture)") for p in parts), "error": not ok, "ms": int((time.perf_counter() - t) * 1000)})
        if call.name in ("type_text", "press_keys", "control") or call.name == "selected_text" and call.args.get("action") == "replace":
            self.undo.fresh = False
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

    # -- the web
    def do_browse(self, turn, action, query="", page="", ref="", text=""):
        """Reading is free. What could carry something of yours to a stranger is not: see _visit, and filling in or pressing anything."""
        w = self.web
        if action == "search":
            if not query.strip():
                raise ValueError("give a query")
            if turn.outside and not getattr(turn, "only_web", False) and not turn.said_all(query):
                self._need("Shall I search the web for this?", query[:400])     # it may contain words from the screen, a file or the notes
            self.status("Searching the web")
            return w.search(query, turn) + "\n(These are only snippets and may be out of date. For an exact fact, read a page: browse, action open, page = the number or the address of the site they named.)"
        if action == "open":
            n = str(page).strip().rstrip(".")
            if n.isdigit():
                if not 0 < int(n) <= len(w.results):
                    raise ValueError("there is no result with that number")
                page = w.results[int(n) - 1][1]
            return self._visit(turn, page)
        if action == "more":
            return w.more()
        if not w.url:
            raise ValueError("open a page first")
        if action == "controls":
            return w.list_controls(turn)
        name = w.controls.get(ref)
        if name is None:
            raise ValueError("no such ref; use controls first")
        if action == "fill":
            self._need("Shall I fill this in?", f"{text[:400]}\nin {name[:120]}\non {w.url[:200]}")
            return w.fill(ref, text, turn)
        if action != "click":
            raise ValueError("unknown action")
        link = w.link_of(ref, turn)
        if link:
            return self._visit(turn, link)
        self._need("Shall I press this?", f"{name[:200]}\non {w.url[:200]}")
        return w.click(ref, turn)

    def _visit(self, turn, url):
        """An address can smuggle data out, so once outside text has been read only addresses that were found on a page, or that you named, are free."""
        from urllib.parse import urlsplit
        w = self.web
        if not url:
            raise ValueError("give a page")
        host = urlsplit(url if "//" in url else "//" + url).hostname or url
        named = turn.said(host.removeprefix("www.").split(".")[0])
        if url not in w.seen and (len(url) > 300 or turn.outside and not named):
            self._need("Shall I read this page?", url[:400])
        self.status(f"Reading {host.removeprefix('www.')[:40]}")
        return w.open(url, turn)

    def do_weather(self, turn, place="", days=3, home=False):
        from ..browser import weather
        place = place.strip()
        if not place and not self.config["user.town"]:
            raise ValueError("it is not known where the user lives. Ask for the town, then call this again with place and home=true")
        self.status("Checking the weather")
        out = weather(place or self.config["user.town"], days or 3)
        if home and place and turn.said(place.split(",")[0]):
            self.config.set(user__town=place)
        return out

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

    def do_brightness(self, turn, level=None, change=0):
        return f"Brightness is {self.pc.brightness(level, change or 0)} percent."

    def do_media(self, turn, action):
        self.pc.media(action)
        return "Done."

    def do_type_text(self, turn, text, press_enter=False):
        if not self.hands.may_type(turn, text, bool(press_enter)) and (turn.outside or press_enter or "\n" in text):
            self._need("Shall I type this" + (" and press Enter?" if press_enter else "?"), text[:600])
        self.pc.type_text(text, bool(press_enter))
        return "Typed."

    def do_press_keys(self, turn, keys):
        k = keys.lower().replace(" ", "")
        if k not in CALM_KEYS or turn.outside and not turn.said("press") and not self.hands.may_press(turn, k):
            self._need("Shall I press these keys?", keys)
        self.pc.press(k)
        return "Pressed."

    def do_job(self, turn, action, task="", folder=""):
        from .. import paths
        from ..jobs import find_folder, named_folder
        j = self.jobs
        if action == "status":
            return j.describe()
        if action == "stop":
            return "Stopped. What it had already changed stays." if j.stop() else "No job was running."
        if not task.strip():
            raise ValueError("say what the job is")
        more = action == "continue"
        if more and j.folder is None:
            raise ValueError("there is no earlier job; use start")
        folder = folder.strip() or named_folder(turn.heard) if not more else ""
        if turn.heard.strip() and turn.heard.strip() not in task:
            task = f"{task.strip()}\n\nThe user's own words, which count if the above leaves something out: {turn.heard.strip()}"
        home = paths.Path.home()
        where = j.folder if more else find_folder(folder, [paths.PROJECTS, home / "Documents", home / "Desktop", home / "Downloads", home / "jarvis", home], paths.PROJECTS)
        self.pc.guard_location(where / "x")
        if where == home:
            raise ValueError("the whole user folder is too much for a job; choose one project folder")
        own = where == paths.HOME or where in paths.HOME.parents or paths.HOME in where.parents
        self._need("Shall I hand this job to Claude Code?" + (" It would be changing my own program." if own else ""),
                   f"{task[:700]}\nin {where}\nIt works alone there: it can change files, install things and run programs.", own or turn.outside)
        j.start(task, where, more)
        return f"The job has started in {where.name}. It takes minutes. The user will be told when it is done, so just say that you are on it."

    def do_control(self, turn, action="controls", steps=None, **where):
        if steps:
            self.hands.allowed(turn, str(steps[0].get("what") or steps[0].get("action")))
            return self.hands.steps(turn, steps)
        return self.hands.act(turn, action, **where)

    def selection(self, turn, copy: bool = True) -> str:
        """What is selected in the window in front. copy: if Windows cannot tell, the program is asked to copy it."""
        window, title, _ = self.pc.front()
        text = ""
        try:
            text = self.helper.selected()
        except Exception as e:                                          # some programs never answer
            log.info("selection: %s", e)
        text = text or (self.pc.copy_selection() if copy else "")
        turn.selection = window if text else None
        return text

    def do_selected_text(self, turn, action, text=""):
        if action == "read":
            return self.selection(turn) or "Nothing is selected in the window in front."
        window = getattr(turn, "selection", None)
        if not window:
            raise ValueError("read the selection first")
        if not text.strip():
            raise ValueError("give the new text")
        now, title, program = self.pc.front()
        if now != window:
            raise ValueError("another window is in front now, so nothing was replaced")
        if self.pc.TERMINALS.match(program):
            raise ValueError("text in a terminal cannot be replaced")
        if not REWORDING.search(turn.heard):
            self._need("Shall I replace the selected text?", text[:600])
        if self.pc.front()[0] != window:
            raise ValueError("another window is in front now, so nothing was replaced")
        turn.selection = None                                           # once only: afterwards something else is selected
        self.pc.write_over(text.strip("\n"))
        return "Replaced. Ctrl+Z in that program brings the old text back."

    def do_clipboard(self, turn, action, text=""):
        if action == "write":
            self.pc.set_clipboard(text)
            return "Copied to the clipboard."
        return self.pc.get_clipboard()[:12000] or "The clipboard has no text."

    # -- files and system
    def do_files(self, turn, action, query="", path="", page=1):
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
        if p.suffix.lower() in self.pc.DOCUMENTS:
            self.pc.may_read(p)
            return f"Contents of {p}:\n{self.helper.document(str(p), int(page or 1))}"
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
        step = self.undo.before(action, p, target)
        said = self.pc.change_file(action, p, target, content)
        self.undo.after(step)
        return said

    def do_undo(self, turn):
        what = self.undo.last()
        if what and turn.outside and not turn.said("undo"):
            self._need("Shall I undo my last change?", what)
        return self.undo.undo()

    # -- calendar, mail, shortcuts
    def do_calendar(self, turn, start="", days=1):
        import datetime as dt
        from ..accounts import describe
        first, days = dt.date.fromisoformat(start) if start else dt.date.today(), max(1, min(62, int(days or 1)))
        self.status("Looking in your calendar")
        return describe(self.accounts.agenda(first, days, turn), days, first)

    def do_mail(self, turn, action, unread=False, query="", id=0):
        self.status("Looking in your inbox")
        if action == "read":
            return self.accounts.mail(int(id), turn)
        n, found = self.accounts.mails(bool(unread), query, 15, turn)
        if not found:
            return "No such messages" + ("." if query else " in the last two weeks.")
        return f"{n} {'match' if query else 'in the last two weeks'}{', unread only' if unread else ''}. The newest:\n" + "\n".join(
            f"- id {m['id']}{' (unread)' if m['unread'] else ''} {m['when']:%a %d %b %H:%M} " .replace("  ", " ") + f"from {m['from']}: {m['subject']}" if m["when"] else f"- id {m['id']} from {m['from']}: {m['subject']}" for m in found)

    def do_shortcut(self, turn, action, phrase="", steps=()):
        s = self.shortcuts
        if action == "list":
            return s.describe()
        if action == "remove":
            if turn.outside:
                self._need("Shall I remove this shortcut?", phrase)
            return s.remove(phrase)
        if isinstance(steps, str):
            steps = [steps]
        if turn.outside or not turn.said(phrase) or not all(_from(x, turn.heard) for x in steps):      # later it runs as if you had said it, so it must really be yours
            self._need("Shall I save this shortcut?", f'"{phrase}" will mean:\n' + "\n".join(f"- {x}" for x in steps))
        return s.add(phrase, list(steps))

    def do_run_powershell(self, turn, command, purpose=""):
        strict = bool(self.pc.DANGEROUS.search(command)) or len(command) > 900
        self._need((purpose.strip().rstrip(".") or "Run a command") + ". Shall I run this?", command[:1500], strict)
        self.status("Running a command")
        return self.pc.run_powershell(command, cancelled=lambda: turn.cancelled)

    def do_pc_status(self, turn):
        return "\n".join(f"{k}: {v}" for k, v in self.pc.status().items() if v not in (None, {}))

    def do_reminder(self, turn, action, text="", in_minutes=None, at="", number=0, date="", repeat=""):
        if action == "list":
            return self.reminders.describe()
        if action == "cancel":
            return self.reminders.cancel(int(number or 0), text)
        return self.reminders.add(text or "your reminder", in_minutes, at, date, repeat)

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
