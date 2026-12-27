"""Settings window: six short pages, drawn directly, created only when you open it."""
from __future__ import annotations

import ctypes as C
import os
import threading
from ctypes import wintypes as W

from .. import keys, paths
from ..brain import persona
from ..brain.brain import friendly, rehearse, sample_picture
from ..brain.providers import PRESETS, create
from ..log import log
from ..worker.client import HelperError
from . import actions, api, audio, capture
from .gdip import Canvas
from .hotkey import VK, parse, pretty
from .transcript import EM_SETCUEBANNER, dress
from .tray import popup

BG, SIDE, CARD, EDGE, HOT = 0xFF0A0E13, 0xFF070A0E, 0xFF111820, 0xFF1D2731, 0xFF1A242E
SOFT, DIM, CYAN, AMBER, GREEN = 0xFFE9F2F8, 0xFF8CA0AF, 0xFF58D6FF, 0xFFFFB454, 0xFF6FE3B4
WIDTH, HEIGHT, NAV = 680, 665, 148
CREF = lambda argb: ((argb & 0xFF) << 16) | (argb & 0xFF00) | ((argb >> 16) & 0xFF)       # noqa: E731


class Row:
    """One line of a page: a label, an explanation, and one control on the right."""

    def __init__(self, kind, label, note="", key="", width=190, **extra):
        self.kind, self.label, self.note, self.key, self.width = kind, label, note, key, width
        self.x = extra
        self.edit = None
        self.box = (0, 0, 0, 0)
        self.y = self.h = 0


class SettingsWindow:
    PAGES = ("Talking", "Intelligence", "Voice", "Screen", "General", "Everyday")

    def __init__(self, app):
        self.app, self.page, self.rows = app, 0, []
        self.hover = self.drag = self.capture = None
        self.message, self.message_colour = "", DIM
        self._studio_checked = False
        self._proc = api.WNDPROC(self._wndproc)
        self.brush = api.CreateSolidBrush(CREF(HOT))
        api.register_class("JarvisSettings3", self._proc)
        m = api.MonitorFromWindow(api.GetForegroundWindow(), api.MONITOR_DEFAULTTONEAREST)
        s = self.s = api.dpi_scale(m)
        info = api.MONITORINFOEXW()
        info.cbSize = C.sizeof(info)
        api.GetMonitorInfoW(m, C.byref(info))
        r, wa = W.RECT(0, 0, int(WIDTH * s), int(HEIGHT * s)), info.rcWork
        style = api.WS_CAPTION | api.WS_SYSMENU | api.WS_MINIMIZEBOX | api.WS_CLIPCHILDREN
        api.AdjustWindowRectEx(C.byref(r), style, False, api.WS_EX_APPWINDOW)
        w, h = r.right - r.left, r.bottom - r.top
        self.hwnd = api.CreateWindowExW(api.WS_EX_APPWINDOW, "JarvisSettings3", "JARVIS settings", style, (wa.left + wa.right - w) // 2, (wa.top + wa.bottom - h) // 2, w, h, None, None, api.HINST, None)
        dress(self.hwnd)
        self.font = api.CreateFontW(-int(14 * s), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        self.canvas = Canvas(int(WIDTH * s), int(HEIGHT * s), alpha=False)
        self.key_status: dict[str, bool] = {}
        self.show_page(1 if app.brain is None else 0)

    def show(self):
        api.ShowWindow(self.hwnd, api.SW_RESTORE if api.IsIconic(self.hwnd) else api.SW_SHOW)
        api.SetForegroundWindow(self.hwnd)
        self.app.host.dialogs.add(self.hwnd)
        self.reload()

    def close(self):
        self._store_edits()
        self._end_capture()
        self.app.host.dialogs.discard(self.hwnd)
        api.ShowWindow(self.hwnd, api.SW_HIDE)

    # ---------------------------------------------------------------- pages
    def _page_rows(self) -> list[Row]:
        c, p = self.app.config, self.page
        if p == 0:
            mics = audio.devices()
            names = {i: n for i, n in mics}
            return [
                Row("hotkey", "Talk key", "Hold it in any program, speak, and let go.", "keys.talk"),
                Row("hotkey", "Alternative key", "A second key that works the same way, for when another program needs the first.", "keys.alternative", clearable=True),
                Row("hotkey", "Dictation key", "Hold it and speak, and your words are typed where the cursor is.", "keys.dictate", clearable=True),
                Row("toggle", "Quick taps go through", "A brief tap still reaches the program in front, so F5 keeps refreshing pages.", "keys.pass_quick_tap"),
                Row("toggle", "Microphone", "Opens only while the key is held, unless Hey Jarvis is on. Off means it cannot open at all.", "mic.enabled"),
                Row("choice", "Which microphone", "", "mic.device", options=[("", "Windows default")] + mics, shown=names.get(c["mic.device"], "Windows default")),
                Row("text", "Address me as", "Used now and then. Leave empty for none.", "user.address", cue="sir"),
                Row("text", "My name", "", "user.name", cue="optional"),
            ]
        if p == 1:
            name = c["ai.provider"]
            preset = PRESETS[name]
            rows = [Row("choice", "AI service", preset.caution or "Who does the thinking. You can switch at any time; the conversation carries over.", "ai.provider", options=[(k, v.label) for k, v in PRESETS.items()], shown=preset.label, width=230)]
            if name in ("custom", "ollama"):
                rows.append(Row("text", "Address", "Base URL of the service, ending in /v1.", "ai.base_url", cue=preset.base_url, width=230))
            rows.append(Row("text", "Model", "", "ai.model", cue=preset.model or "model name", width=230, menu=[(m, m) for m in preset.models]))
            if preset.needs_key:
                saved = self.key_status.setdefault(name, bool(keys.load(name)))
                rows.append(Row("secret", "API key", "Kept in Windows Credential Manager, never in a file." if not saved else "A key is saved. Paste a new one to replace it.", "", cue="Paste your key here" if not saved else "\u2022" * 20, width=230))
            rows.append(Row("buttons", "", "", buttons=[("Save and test", self._save_and_test, True)] + ([("Get a key", lambda: actions.open_url(preset.key_url), False)] if preset.key_url else [])))
            rows.append(Row("choice", "Depth of thought", "Quick answers fastest. Deep is slower and costs more.", "ai.effort", width=230, options=[("low", "Quick"), ("medium", "Balanced"), ("high", "Deep")], shown={"low": "Quick", "medium": "Balanced", "high": "Deep"}.get(c["ai.effort"], "Quick")))
            if name == "anthropic":
                rows.append(Row("toggle", "Web search", "Lets JARVIS look up news, weather and prices.", "ai.web_search"))
            return rows
        if p == 2:
            studio = (paths.MODELS / "voice-studio" / "jarvis-voice.bin").exists()
            return [
                Row("toggle", "Speak answers", "Off: answers appear only as captions.", "voice.enabled"),
                Row("choice", "Voice", "Swift is light and instant. Studio is richer, but needs a fast processor and about 600 MB of memory while in use.", "voice.kind",
                    options=[("swift", "Swift"), ("studio", "Studio" if studio else "Studio (download 334 MB)")], shown={"swift": "Swift", "studio": "Studio"}[c["voice.kind"]]),
                Row("slider", "Speed", "", "voice.speed", lo=0.7, hi=1.4, show=lambda v: f"{v:.2f}\u00d7"),
                Row("slider", "Volume", "", "voice.volume", lo=0.0, hi=1.0, show=lambda v: f"{v * 100:.0f}%"),
                Row("buttons", "", "", buttons=[("Hear it", self._hear, True)]),
                Row("toggle", "Captions", "Shows what is being said, sentence by sentence.", "voice.captions"),
                Row("choice", "Position on screen", "", "ui.position", options=[("bottom", "Bottom"), ("top", "Top")], shown=c["ui.position"].capitalize()),
            ]
        if p == 3:
            ms = capture.monitors()
            consent = {"ask": "Ask me first", "always": "Allowed when I ask", "text": "Never: text only"}
            return [
                Row("toggle", "Screen vision", "JARVIS takes one picture when you ask about your screen, and at no other time.", "vision.enabled"),
                Row("choice", "Monitor", "", "vision.monitor", options=[("auto", "The one I'm using")] + [(str(m.number), m.label) for m in ms],
                    shown=next((m.label for m in ms if str(m.number) == str(c["vision.monitor"])), "The one I'm using"), width=230),
                Row("choice", "Sending pictures to the AI service", "Text only: Windows reads the text on this PC and only that text is sent.", "vision.consent", options=list(consent.items()), shown=consent[c["vision.consent"]]),
                Row("slider", "Chess thinking time", "How long Stockfish may think. Boards are read and analysed on this PC.", "chess.think_seconds", lo=0.5, hi=6.0, show=lambda v: f"{v:.1f} s"),
            ]
        if p == 5:
            has = {n: self.key_status.setdefault(n, bool(keys.load(n))) for n in ("calendar", "mail")}
            return [
                Row("toggle", "Hey Jarvis", "Talk without the key. The microphone then stays open; what it hears is checked on this PC and not kept.", "", get=lambda: c["wake.enabled"], set=self._wake),
                Row("toggle", "Keep listening after an answer", "With Hey Jarvis: go on talking for a few seconds without saying his name.", "wake.follow"),
                Row("toggle", "Morning summary", "Your first \"good morning\" brings weather, reminders, calendar, email and news.", "brief.morning"),
                Row("secret", "Calendar address", "Saved. Paste a new one to replace it." if has["calendar"] else "The private iCal address of your calendar. Read only.", "", cue="\u2022" * 20 if has["calendar"] else "https://...  .ics", width=230, name="calendar"),
                Row("text", "Email address", "He can read your inbox, never send or change it.", "mail.address", cue="you@gmail.com", width=230),
                Row("secret", "App password", "Saved. Paste a new one to replace it." if has["mail"] else "Not your normal password: one made for JARVIS.", "", cue="\u2022" * 20 if has["mail"] else "from your mail service", width=230, name="mail"),
                Row("text", "Mail server", "Only if he cannot find it himself.", "mail.server", cue="automatic", width=230),
                Row("buttons", "", "", buttons=[("Save and test", self._save_accounts, True), ("How to connect", lambda: actions.open_url("https://github.com/mobstack/JARVIS-V3#calendar-and-email"), False)] + ([("Disconnect", self._disconnect, False)] if any(has.values()) else [])),
            ]
        return [
            Row("toggle", "Computer actions", "Open programs, use the mouse and keyboard, manage files. Anything risky always asks first.", "actions.enabled"),
            Row("toggle", "Web access", "Searches and reads web pages in a browser of his own (Obscura), without your sign-ins, and checks the weather.", "web.enabled"),
            Row("text", "Your town", "For the weather.", "user.town", cue="e.g. Prague", width=230),
            Row("toggle", "Take notes on his own", "Saves useful things you tell him in your Obsidian vault and says so. Off: only when you ask.", "memory.auto"),
            Row("toggle", "Start with Windows", "Starts quietly in the tray when you sign in.", "", get=actions.starts_with_windows, set=self.app.toggle_autostart),
            Row("slider", "Free speech memory after", "Once JARVIS has been idle this long, hearing and voice are unloaded, but only if the PC is short of memory.", "helper.idle_minutes", lo=1, hi=30, show=lambda v: f"{v:.0f} min", whole=True),
            Row("buttons", "", "", buttons=[("Conversation", self.app.open_transcript, False), ("Memory", self._memory, False), ("Log folder", lambda: actions.shell_open(str(paths.DATA)), False), ("Test this PC", self._check, False)]),
        ]

    def show_page(self, i: int):
        self._store_edits()
        self._end_capture()
        for r in self.rows:
            if r.edit:
                api.DestroyWindow(r.edit)
        self.page = i
        self.rows, self.hover, self.drag = self._page_rows(), None, None
        if i != 1:
            self.message = ""
        s, y = self.s, 66 * self.s
        for r in self.rows:
            note_h = self.canvas.measure(r.note, 12 * s, width=(WIDTH - NAV - 62 - r.width) * s, wrap=True)[1] if r.note else 0
            r.h = 46 * s if r.kind == "buttons" else max(44 * s, 30 * s + note_h + 8 * s)
            r.y = y
            w, h = r.width * s, 30 * s
            r.box = ((WIDTH - 24) * s - w, y + (r.h - h) / 2 if r.kind != "buttons" else y + 8 * s, w, h)
            if r.kind in ("text", "secret"):
                arrow = 26 * s if r.x.get("menu") else 0
                style = api.WS_CHILD | api.WS_VISIBLE | api.WS_TABSTOP | 0x80 | (0x20 if r.kind == "secret" else 0)
                x, by, bw, bh = r.box
                r.edit = api.CreateWindowExW(0, "EDIT", "" if r.kind == "secret" else str(self.app.config[r.key]), style, int(x + 10 * s), int(by + 6 * s), int(bw - 20 * s - arrow), int(bh - 11 * s), self.hwnd, None, api.HINST, None)
                api.SendMessageW(r.edit, api.WM_SETFONT, self.font, 1)
                api.SendMessageW(r.edit, EM_SETCUEBANNER, 1, C.cast(C.c_wchar_p(r.x["cue"]), C.c_void_p))
            y += r.h
        self.paint()

    def reload(self):
        self.show_page(self.page)

    # ---------------------------------------------------------------- drawing
    def paint(self):
        c, s, cfg = self.canvas, self.s, self.app.config
        c.clear(BG)
        c.rect(0, 0, NAV * s, HEIGHT * s, SIDE)
        c.ring(28 * s, 34 * s, 8.5 * s, 2 * s, CYAN)
        c.disc(28 * s, 34 * s, 2.6 * s, CYAN)
        c.text("JARVIS", 46 * s, 22 * s, 90 * s, 24 * s, SOFT, 15 * s, bold=True, valign=1)
        for i, name in enumerate(self.PAGES):
            y = (70 + i * 36) * s
            if i == self.page or self.hover == ("nav", i):
                c.round(10 * s, y, (NAV - 20) * s, 30 * s, 7 * s, CARD if i == self.page else 0xFF0D1218)
            if i == self.page:
                c.round(10 * s, y + 8 * s, 3 * s, 14 * s, 1.5 * s, CYAN)
            c.text(name, 24 * s, y, 110 * s, 30 * s, SOFT if i == self.page else DIM, 13.5 * s, valign=1)
        c.text(self.PAGES[self.page], (NAV + 24) * s, 20 * s, 300 * s, 32 * s, SOFT, 20 * s, valign=1)
        for i, r in enumerate(self.rows):
            left, width = (NAV + 24) * s, (WIDTH - NAV - 60 - r.width) * s
            if i and r.kind != "buttons" and self.rows[i - 1].kind != "buttons":
                c.rect(left, r.y - 0.5 * s, (WIDTH - NAV - 48) * s, 1, EDGE)
            if r.kind != "buttons":
                top = r.y + (r.h - (18 * s + (r.h - 38 * s if r.note else 0))) / 2 if r.note else r.y
                c.text(r.label, left, top if r.note else r.y, width, 20 * s if r.note else r.h, SOFT, 14 * s, valign=0 if r.note else 1)
                if r.note:
                    c.text(r.note, left, top + 20 * s, width, r.h, DIM, 12 * s, wrap=True, ellipsis=False)
            getattr(self, "_paint_" + ("text" if r.kind == "secret" else r.kind))(c, r, i)
        if self.message:
            y = self.rows[-1].y + self.rows[-1].h + 14 * s
            c.text(self.message, (NAV + 24) * s, y, (WIDTH - NAV - 48) * s, 60 * s, self.message_colour, 13 * s, wrap=True)
        dc = api.GetDC(self.hwnd)
        c.to_dc(dc)
        api.ReleaseDC(self.hwnd, dc)

    def _field(self, c, r, i, active=False):
        x, y, w, h = r.box
        c.round(x, y, w, h, 7 * self.s, HOT, CYAN if active else 0xFF2C3A46 if self.hover == ("row", i) else EDGE, 1.0 * self.s)

    def _value(self, r):
        return r.x["get"]() if "get" in r.x else self.app.config[r.key]

    def _paint_toggle(self, c, r, i):
        s, on = self.s, self._value(r)
        x, y = r.box[0] + r.box[2] - 42 * s, r.y + (r.h - 22 * s) / 2
        c.round(x, y, 42 * s, 22 * s, 11 * s, 0xFF1B6E8C if on else 0xFF202B35, CYAN if on else 0xFF33424F, 1 * s)
        c.disc(x + (31 if on else 11) * s, y + 11 * s, 7 * s, SOFT if on else DIM)

    def _paint_choice(self, c, r, i):
        s = self.s
        self._field(c, r, i)
        x, y, w, h = r.box
        c.text(r.x["shown"], x + 11 * s, y, w - 34 * s, h, SOFT, 13 * s, valign=1)
        self._chevron(c, x + w - 16 * s, y + h / 2)

    def _chevron(self, c, cx, cy):
        s = self.s
        c.line(cx - 3.6 * s, cy - 1.8 * s, cx, cy + 1.8 * s, 1.4 * s, DIM)
        c.line(cx, cy + 1.8 * s, cx + 3.6 * s, cy - 1.8 * s, 1.4 * s, DIM)

    def _paint_text(self, c, r, i):
        self._field(c, r, i, api.GetFocus() == r.edit)
        if r.x.get("menu"):
            self._chevron(c, r.box[0] + r.box[2] - 16 * self.s, r.box[1] + r.box[3] / 2)

    def _paint_hotkey(self, c, r, i):
        s = self.s
        waiting = self.capture is r
        self._field(c, r, i, waiting)
        x, y, w, h = r.box
        v = self.app.config[r.key]
        c.text("Press a key..." if waiting else pretty(v) if v else "None", x, y, w, h, CYAN if waiting else SOFT if v else DIM, 13.5 * s, align=1, valign=1)
        if v and r.x.get("clearable") and not waiting:
            cx, cy = x + w - 15 * s, y + h / 2
            c.line(cx - 3.4 * s, cy - 3.4 * s, cx + 3.4 * s, cy + 3.4 * s, 1.4 * s, DIM)
            c.line(cx - 3.4 * s, cy + 3.4 * s, cx + 3.4 * s, cy - 3.4 * s, 1.4 * s, DIM)

    def _paint_slider(self, c, r, i):
        s = self.s
        x, y, w, h = r.box
        lo, hi, v = r.x["lo"], r.x["hi"], self.app.config[r.key]
        track, cy = w - 56 * s, y + h / 2
        k = max(0.0, min(1.0, (v - lo) / (hi - lo)))
        c.round(x, cy - 2 * s, track, 4 * s, 2 * s, 0xFF202B35)
        c.round(x, cy - 2 * s, max(4 * s, track * k), 4 * s, 2 * s, CYAN)
        c.disc(x + track * k, cy, 7 * s, SOFT)
        c.text(r.x["show"](v), x + track + 6 * s, y, 50 * s, h, DIM, 12.5 * s, align=2, valign=1)

    def _paint_buttons(self, c, r, i):
        s, x = self.s, (NAV + 24) * self.s
        r.x["areas"] = []
        for k, (label, fn, main) in enumerate(r.x["buttons"]):
            w = c.measure(label, 13 * s, bold=main)[0] + 30 * s
            y, h, hot = r.box[1], 30 * s, self.hover == ("button", i, k)
            c.round(x, y, w, h, 8 * s, (0xFF7BE0FF if hot else CYAN) if main else (0xFF22303C if hot else HOT), None if main else EDGE)
            c.text(label, x, y, w, h, 0xFF06131C if main else SOFT, 13 * s, bold=main, align=1, valign=1)
            r.x["areas"].append((x, y, w, h))
            x += w + 10 * s

    # ---------------------------------------------------------------- behaviour
    def _find(self, x, y):
        s = self.s
        if x < NAV * s:
            i = int((y / s - 70) // 36)
            return ("nav", i) if 0 <= i < len(self.PAGES) and y / s >= 70 else None
        for i, r in enumerate(self.rows):
            if r.kind == "buttons":
                for k, (bx, by, bw, bh) in enumerate(r.x.get("areas", ())):
                    if bx <= x <= bx + bw and by <= y <= by + bh:
                        return "button", i, k
            elif r.box[0] - 6 * s <= x <= r.box[0] + r.box[2] + 6 * s and r.y <= y <= r.y + r.h:
                return "row", i
        return None

    def _click(self, x, y):
        self._store_edits()
        hit, s = self._find(x, y), self.s
        if self.capture:
            self._end_capture()
        api.SetFocus(self.hwnd)
        if hit is None:
            return self.paint()
        if hit[0] == "nav":
            return self.show_page(hit[1])
        r = self.rows[hit[1]]
        if hit[0] == "button":
            return r.x["buttons"][hit[2]][1]()
        if r.kind == "toggle":
            r.x["set"]() if "set" in r.x else self._save({r.key: not self.app.config[r.key]})
        elif r.kind == "choice":
            now = self._value(r)
            self._menu(r, [(label, v == now, lambda v=v: self._choose(r, v)) for v, label in r.x["options"]])
            return
        elif r.kind == "text" and r.x.get("menu") and x > r.box[0] + r.box[2] - 30 * s:
            self._menu(r, [(label, False, lambda v=v: self._choose(r, v)) for v, label in r.x["menu"]])
            return
        elif r.kind in ("text", "secret"):
            api.SetFocus(r.edit)
        elif r.kind == "hotkey":
            if r.x.get("clearable") and self.app.config[r.key] and x > r.box[0] + r.box[2] - 28 * s:
                self._save({r.key: ""})
            else:
                self.capture = r
                self.app.dictation.unbind()
                self.app.ptt.unbind()                                  # so that the current key can be pressed here too
                self.app.host.dialogs.discard(self.hwnd)
        elif r.kind == "slider":
            self.drag = r
            api.SetCapture(self.hwnd)
            self._slide(x)
        self.paint()

    def _menu(self, r, items):
        p = W.POINT(int(r.box[0]), int(r.box[1] + r.box[3] + 3))
        api.ClientToScreen(self.hwnd, C.byref(p))
        popup(self.hwnd, items, (p.x, p.y))

    def _choose(self, r, value):
        if r.key == "voice.kind" and value == "studio" and not self._studio_checked:
            return self._try_studio(r)
        if r.key == "voice.kind" and value == "studio" and not (paths.MODELS / "voice-studio" / "jarvis-voice.bin").exists():
            exe = paths.HOME / "runtime" / "python.exe"
            actions.shell_open(str(exe), f'"{paths.HOME / "setup" / "install.py"}" --studio')
            self._say("The Studio voice is being downloaded in the window that just opened. Choose it here again when that is done.", DIM)
            return
        changes = {r.key: value}
        if r.key == "ai.provider":
            changes |= {"ai.model": "", "ai.base_url": ""}
            if self.app.config["vision.consent"] == "always" and value != self.app.config["ai.provider"]:
                changes["vision.consent"] = "ask"                       # the permission was given for another company
            self.message = ""
        for row in self.rows:                                          # or the old text in a box would be stored over the choice
            if row.edit and row.key in changes:
                api.SetWindowTextW(row.edit, str(changes[row.key]))
        self._save(changes)
        self.reload()

    def _try_studio(self, r):
        """Studio needs about nine times the work of Swift. Measure Swift here before anyone downloads 334 MB for a voice that stutters."""
        self._say("Checking whether this PC is fast enough...", DIM)

        def measured(reply):
            seconds = len(reply.data) / 2 / reply.header.get("rate", 22050)
            speed = seconds / max(0.01, reply.header.get("ms", 1) / 1000)
            log.info("Swift speaks %.1f times faster than real time here", speed)

            def done():
                self._studio_checked = True
                if speed >= 12 or reply.error:
                    self._choose(r, "studio")
                else:
                    self._say(f"Studio would stutter here: this processor manages about {speed / 9:.1f} times real time, and smooth speech needs 1.4. Swift suits it better. Choose Studio again to use it anyway.", AMBER)
            self.app.host.call(done)

        def work():
            try:
                h, group = self.app.helper, -1
                h.warm("voice", "swift")
                h.speak("Warming up.", "swift", 1.0, group, lambda reply: None)
                h.speak("Good evening, sir. The quick brown fox jumps over the lazy dog.", "swift", 1.0, group, measured)
            except (HelperError, OSError) as e:
                log.warning("speed check: %s", e)
        self.app._start_housekeeping()
        threading.Thread(target=work, name="speed-check", daemon=True).start()

    def _slide(self, x):
        r = self.drag
        k = max(0.0, min(1.0, (x - r.box[0]) / (r.box[2] - 56 * self.s)))
        v = r.x["lo"] + k * (r.x["hi"] - r.x["lo"])
        self.app.config._values[r.key] = round(v) if r.x.get("whole") else round(v, 2)
        self.paint()

    def _save(self, changes: dict):
        self.app.config.update(changes)
        k = set(changes)
        if k & {"keys.talk", "keys.alternative", "keys.dictate"}:
            failed = self.app.rebind()
            bad = {n: failed[changes[n]] for n in k if changes[n] in failed}
            self._say(next(iter(bad.values())).capitalize() + "." if bad else "", AMBER)
        if any(n.startswith("ai.") for n in k):
            self.app.connect()
        if k & {"mic.enabled", "mic.device", "wake.enabled"}:
            self.app.set_wake()
        self.app.player.volume = self.app.config["voice.volume"]
        self.app.overlay.enabled_captions = self.app.config["voice.captions"]
        self.app.overlay.position = self.app.config["ui.position"]
        self.app.helper.idle_seconds = self.app.config["helper.idle_minutes"] * 60
        self.app._refresh_tray()

    def _store_edits(self):
        changes = {}
        for r in self.rows:
            if r.kind == "text" and r.edit:
                v = api.window_text(r.edit).strip()
                if v != self.app.config[r.key]:
                    changes[r.key] = v
        if changes:
            self._save(changes)

    def _end_capture(self):
        if self.capture:
            self.capture = None
            self.app.rebind()
            self.app.host.dialogs.add(self.hwnd)

    def _captured(self, vk):
        if vk in (0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5):
            return                                                     # a modifier on its own: wait for the main key
        r = self.capture
        if vk == 0x1B:
            self._end_capture()
            return self.paint()
        name = next((k for k, v in VK.items() if v == vk), None)
        down = lambda k: api.user32.GetKeyState(k) & 0x8000            # noqa: E731
        combo = "+".join([m for m, k in (("ctrl", 0x11), ("alt", 0x12), ("shift", 0x10)) if down(k)] + ([name] if name else []))
        try:
            if not name:
                raise ValueError("That key cannot be used")
            parse(combo)
        except ValueError as e:
            self._say(str(e)[0].upper() + str(e)[1:] + ".", AMBER)
            return
        self.capture = None
        self.app.host.dialogs.add(self.hwnd)
        self.message = ""
        self._save({r.key: combo})
        self.paint()

    def _say(self, text, colour=DIM):
        self.message, self.message_colour = text, colour
        self.paint()

    def _wake(self):
        if not self.app.config["wake.enabled"] and not (paths.MODELS / "wake" / "tokens.txt").exists():
            exe = paths.HOME / "runtime" / "python.exe"
            actions.shell_open(str(exe), f'"{paths.HOME / "setup" / "install.py"}" --wake')
            return self._say("The part that listens for your call (17 MB) is being downloaded in the window that just opened. Switch this on again when that is done.", DIM)
        self._save({"wake.enabled": not self.app.config["wake.enabled"]})

    # ---------------------------------------------------------------- buttons
    def _save_accounts(self):
        self._store_edits()
        for r in self.rows:
            if r.kind == "secret":
                typed = api.window_text(r.edit).strip()
                if typed:
                    keys.save(r.x["name"], typed)
                    self.key_status[r.x["name"]] = True
        self.reload()
        a = self.app.accounts
        if not a.has_calendar and not a.has_mail:
            return self._say("Paste a calendar address, or an email address with its app password, first.", AMBER)
        self._say("Testing...", DIM)

        def test():
            import datetime
            good, said = True, []
            for there, what in ((a.has_calendar, "calendar"), (a.has_mail, "mail")):
                if not there:
                    continue
                try:
                    if what == "calendar":
                        said.append(f"Calendar connected: {len(a.agenda(datetime.date.today(), 7))} entries in the next 7 days.")
                    else:
                        said.append(f"Email connected: {a.mails(unread=True, count=1)[0]} unread in the last two weeks.")
                except Exception as e:
                    good = False
                    log.info("%s test: %s", what, type(e).__name__)
                    said.append(f"{what.capitalize()}: {e}." if type(e).__name__ == "AccountError" else f"{what.capitalize()}: it did not work ({type(e).__name__}).")
            self.app.host.call(self._say, " ".join(said), GREEN if good else AMBER)

        threading.Thread(target=test, name="account-test", daemon=True).start()

    def _disconnect(self):
        for n in ("calendar", "mail"):
            keys.save(n, "")
            self.key_status[n] = False
        self._save({"mail.address": "", "mail.server": ""})
        for r in self.rows:
            if r.kind == "text":
                api.SetWindowTextW(r.edit, "")
        self.reload()
        self._say("Calendar and email are disconnected.", DIM)

    def _save_and_test(self):
        self._store_edits()
        c = self.app.config
        name = c["ai.provider"]
        secret = next((r for r in self.rows if r.kind == "secret"), None)
        if secret:
            typed = api.window_text(secret.edit).strip()
            if typed:
                keys.save(name, typed)
                api.SetWindowTextW(secret.edit, "")
                self.key_status[name] = True
            elif not keys.load(name):
                return self._say("Paste your API key first.", AMBER)
        self.app.connect()
        self.reload()
        self._say("Testing the connection...", DIM)
        company = PRESETS[name].company or "The local model"

        def test():
            try:
                service = create(name, c["ai.base_url"], c["ai.model"], keys.load(name), c["ai.effort"], c["ai.web_search"])
                sees = rehearse(service, persona.build(c["user.name"], c["user.address"], c["ai.web_search"] and PRESETS[name].kind == "anthropic", []), self.app.toolbox.specs(), sample_picture())
                result = (f"Connected. {service.model} is answering, and it can see pictures.", GREEN) if sees else \
                    (f"Connected, but {service.model} cannot see pictures, so questions about your screen will use its text only.", AMBER)
                log.info("AI connection test passed (%s, %s, pictures: %s)", name, service.model, sees)
            except Exception as e:
                log.warning("AI connection test failed: %s", e)
                result = (str(friendly(e, company)), AMBER)
            self.app.host.call(self._say, *result)

        threading.Thread(target=test, name="key-test", daemon=True).start()

    def _hear(self):
        self.app._interrupt()
        self.app.player.volume = self.app.config["voice.volume"]
        self.app._start_housekeeping()
        sir = self.app.config["user.address"].strip()

        def work():
            sp = self.app.speaker
            sp.begin()
            for t in (f"Good {'evening' if __import__('time').localtime().tm_hour >= 18 else 'day'}{', ' + sir if sir else ''}.", "All systems are running normally.", "I trust the voice is to your liking."):
                sp.say(t)
            sp.close()
        threading.Thread(target=work, name="voice-test", daemon=True).start()

    def _memory(self):
        m = self.app.memory
        if hasattr(m, "recall"):
            from urllib.parse import quote
            try:
                actions.shell_open("obsidian://open?path=" + quote(str(m.root / "Home.md" if (m.root / "Home.md").exists() else m.root), safe=""))
            except actions.ActionError:                                 # Obsidian is not installed
                actions.shell_open(str(m.root))
            return
        if not m.path.exists():
            m._save([])
        actions.shell_open(str(m.path))

    def _check(self):
        exe = paths.HOME / "runtime" / "python.exe"
        actions.shell_open(str(exe) if exe.exists() else os.sys.executable, "-m jarvis --check --pause")

    # ---------------------------------------------------------------- messages
    def _wndproc(self, hwnd, msg, wp, lp):
        try:
            if msg == api.WM_PAINT and hasattr(self, "canvas"):
                ps = api.PAINTSTRUCT()
                api.BeginPaint(hwnd, C.byref(ps))
                api.EndPaint(hwnd, C.byref(ps))
                self.paint()
                return 0
            if msg == api.WM_ERASEBKGND:
                return 1
            if msg == api.WM_MOUSEMOVE:
                x, y = api.lparam_xy(lp)
                if self.drag:
                    self._slide(x)
                    return 0
                hit = self._find(x, y)
                if hit != self.hover:
                    self.hover = hit
                    self.paint()
                api.SetCursor(api.LoadCursorW(None, C.c_void_p(api.IDC_HAND if hit else api.IDC_ARROW)))
                return 0
            if msg == api.WM_LBUTTONDOWN:
                self._click(*api.lparam_xy(lp))
                return 0
            if msg == api.WM_LBUTTONUP and self.drag:
                r, self.drag = self.drag, None
                api.ReleaseCapture()
                self._save({r.key: self.app.config[r.key]})
                self.paint()
                return 0
            if msg in (api.WM_KEYDOWN, api.WM_SYSKEYDOWN) and self.capture:
                self._captured(wp)
                return 0
            if msg == api.WM_CTLCOLOREDIT:
                api.SetTextColor(W.HDC(wp), CREF(SOFT))
                api.SetBkColor(W.HDC(wp), CREF(HOT))
                return self.brush or 0
            if msg == api.WM_COMMAND and lp and (wp >> 16) in (0x100, 0x200):          # an edit box gained or lost focus
                if (wp >> 16) == 0x200:
                    self._store_edits()
                self.paint()
                return 0
            if msg == api.WM_CLOSE:
                self.close()
                return 0
        except Exception:
            log.exception("settings window")
            return 0
        return api.DefWindowProcW(hwnd, msg, wp, lp)
