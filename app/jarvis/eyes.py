"""The only place in JARVIS that takes screenshots, so the rules about them are all here:
one picture, when you ask, never kept, and never sent anywhere without telling you."""
from __future__ import annotations

import threading

from .log import log
from .win import capture
from .win.actions import ActionError, active_window


class Eyes:
    def __init__(self, app):
        self.app = app
        self.frame: tuple[int, int, int, int] | None = None      # the part of the desktop shown in the last picture, for clicking by position
        self._last: tuple[int, bytes] | None = None             # (monitor, fingerprint) of the last picture sent

    def _frame(self, monitor=None) -> capture.Frame:
        """Takes the picture without JARVIS's own overlay in it."""
        if not self.app.config["vision.enabled"]:
            raise ActionError("Screen vision is switched off. It can be turned on from the tray icon.")
        m = capture.choose(monitor or self.app.config["vision.monitor"])
        o = self.app.overlay
        if o.hidden_from_capture:
            return capture.Frame(m)
        ready = threading.Event()
        self.app.host.call(lambda: (o.blank(True), ready.set()))
        ready.wait(0.5)
        threading.Event().wait(0.06)                             # one screen refresh
        try:
            return capture.Frame(m)
        finally:
            self.app.host.call(o.blank, False)

    def allowed(self) -> None:
        """Asks once before the first picture ever leaves this PC."""
        app = self.app
        if not app.cloud:
            return
        consent = app.config["vision.consent"]
        if consent == "text":
            raise ActionError("Pictures of the screen may not leave this PC (Settings). Use read_screen_text instead.")
        if consent == "ask":
            if not app.ask(f"To see your screen, I send a picture of it to {app.company}. May I do that whenever you ask about it?",
                           f"{app.caution} Only when you ask, one picture at a time. You can change this in Settings.".strip(), False):
                raise ActionError("The user does not want screenshots sent. Offer to help from a description or from local text recognition.")
            app.config.set(vision__consent="always")

    def look(self, turn, region=None, monitor=None) -> list:
        self.allowed()
        app = self.app
        with self._frame(monitor) as f:
            mark = f.fingerprint()
            m = f.monitor
            whole = (m.x, m.y, f.w, f.h)
            if region is None and self.frame == whole and self._last and self._last[0] == f.monitor.number and capture.same_picture(self._last[1], mark) and app.brain and app.brain.has_recent_picture():
                return [{"t": "text", "text": "The screen has not changed since the picture you already have."}]
            size = (1568, 1500) if app.config["ai.provider"] == "ollama" else (2560, 4700)
            data, w, h = f.jpeg(*size, region=region)
            if region is None:
                self._last = (f.monitor.number, mark)
            self.frame = whole if region is None else capture.part(m, region)
            count = len(capture.monitors())
        if app.cloud:
            app.status(f"Screen shared with {app.company}")
        log.info("screenshot %dx%d (%d KB) %s", w, h, len(data) // 1024, f"sent to {app.company}" if app.cloud else "used locally")
        turn.outside = True
        where = f"monitor {f.monitor.number} of {count}" if count > 1 else "the screen"
        return [{"t": "text", "text": f"Picture of {where}{' (zoomed region)' if region else ''}, taken just now. Active window: {active_window() or 'none'}."},
                {"t": "image", "media": "image/jpeg", "data": data}]

    def text(self, turn) -> str:
        with self._frame() as f:
            raw, w, h = f.raw(), f.w, f.h
        self.app.status("Reading the screen")
        lines = self.app.helper.ocr(raw, w, h)
        turn.outside = True
        return f"Text on screen (active window: {active_window() or 'none'}):\n" + "\n".join(lines)[:12000] if lines else "No text was recognised on the screen."

    def board(self, my_color="", side_to_move="") -> tuple[dict, capture.Monitor | None]:
        """Finds and analyses a chessboard on any monitor. Entirely local: nothing is uploaded."""
        first = capture.choose(self.app.config["vision.monitor"])
        for m in [first] + [x for x in capture.monitors() if x.number != first.number]:
            with self._frame(m.number) as f:
                raw, w, h = f.raw(), f.w, f.h
            r = self.app.helper.chess(raw, w, h, my_color, side_to_move, self.app.config["chess.think_seconds"])
            if r["status"] != "no_board":
                return r, m
        return {"status": "no_board", "facts": "No chessboard is visible on any monitor.", "spoken": "I can't see a chessboard on the screen."}, None
