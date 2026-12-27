"""Settings, stored as readable JSON in the data folder. API keys are not here: see keys.py."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from .log import log

DEFAULTS = {
    "keys.talk": "F5", "keys.alternative": "", "keys.dictate": "F7", "keys.pass_quick_tap": True,
    "user.name": "", "user.address": "sir",
    "ai.provider": "anthropic", "ai.model": "", "ai.base_url": "", "ai.effort": "low", "ai.web_search": True,
    "voice.enabled": True, "voice.kind": "swift", "voice.speed": 1.0, "voice.volume": 0.9, "voice.captions": True,
    "mic.enabled": True, "mic.device": "",
    "vision.enabled": True, "vision.monitor": "auto", "vision.consent": "ask",            # ask | always | text (local OCR only, no pictures leave the PC)
    "chess.think_seconds": 1.0, "chess.noted": False,                                    # noted: the fair-play remark has been made once
    "actions.enabled": True,
    "web.enabled": True, "user.town": "",                                                # town: for "what's the weather"
    "memory.vault": "", "memory.auto": True,                                             # vault: another folder than the usual one; auto: takes notes without being asked
    "mail.address": "", "mail.server": "",                                               # server: only when it cannot be guessed. The app password is not here, see keys.py
    "brief.morning": True,                                                               # the first "good morning" of the day brings the summary
    "wake.follow": True,                                                                 # after an answer to "Hey Jarvis" you can go on without the name
    "wake.enabled": False,                                                               # "Hey Jarvis": keeps the microphone open
    "helper.idle_minutes": 4,
    "ui.position": "bottom",
}


class Config:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._values = dict(DEFAULTS)
        self.first_run = not path.exists()
        try:
            stored = json.loads(path.read_text("utf-8"))
            for k, v in stored.items():
                if k in DEFAULTS and (isinstance(v, type(DEFAULTS[k])) or isinstance(v, (int, float)) and isinstance(DEFAULTS[k], (int, float)) and not isinstance(DEFAULTS[k], bool)):
                    self._values[k] = v
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError) as e:
            log.warning("settings file unreadable, using defaults: %s", e)

    def __getitem__(self, key):
        return self._values[key]

    def set(self, **changes) -> None:
        """set(voice__speed=1.1) - double underscores stand for dots."""
        self.update({k.replace("__", "."): v for k, v in changes.items()})

    def update(self, changes: dict) -> None:
        with self._lock:
            for k, v in changes.items():
                if k not in DEFAULTS:
                    raise KeyError(k)
                self._values[k] = v
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            chosen = {k: v for k, v in self._values.items() if v != DEFAULTS[k]}        # only what differs, so that better defaults reach you
            tmp.write_text(json.dumps(chosen, indent=2, ensure_ascii=False), "utf-8")
            os.replace(tmp, self.path)
            self.first_run = False
