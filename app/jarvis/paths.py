"""Where things live. Everything stays inside the JARVIS folder, so removing the folder removes JARVIS."""
from __future__ import annotations

import os
from pathlib import Path

APP = Path(__file__).resolve().parent.parent                  # ...\app
HOME = Path(os.environ.get("JARVIS_HOME") or APP.parent)      # the folder that holds app, models, engines, runtime
DATA = Path(os.environ.get("JARVIS_DATA") or HOME / "data")
MODELS = HOME / "models"
ENGINES = HOME / "engines"
VAULT = HOME.parent / "JARVIS Memory"                         # the Obsidian vault; outside HOME so that it is never uploaded with the code
PROJECTS = Path.home() / "projects"                             # where jobs start something new
ASSETS = APP / "jarvis" / "assets"
