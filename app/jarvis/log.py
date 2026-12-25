"""A small rolling log of events and timings. It never contains what was said or what was on screen."""
from __future__ import annotations

import logging
import logging.handlers

from . import paths

log = logging.getLogger("jarvis")


def setup(debug: bool = False) -> None:
    if log.handlers:
        return
    paths.DATA.mkdir(parents=True, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(paths.DATA / "jarvis.log", maxBytes=256_000, backupCount=1, encoding="utf-8", delay=True)
    h.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d %(levelname).1s %(message)s", "%Y-%m-%d %H:%M:%S"))
    log.addHandler(h)
    log.setLevel(logging.DEBUG if debug else logging.INFO)
    log.propagate = False
