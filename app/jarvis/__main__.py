"""Start with:  runtime\\pythonw.exe -m jarvis        (or the JARVIS shortcut)
   --startup    started by Windows at sign-in: stay quiet
   --check      test every part of JARVIS on this PC and write data\\check.txt
   --debug      more detail in data\\jarvis.log
"""
from __future__ import annotations

import ctypes as C
import sys
import threading


def main() -> int:
    from .log import log, setup
    setup("--debug" in sys.argv)
    from .win import api
    api.make_dpi_aware()
    if "--check" in sys.argv:
        from .check import run
        return run()
    api.CreateMutexW(None, True, "Local\\JARVIS-one-instance")
    if C.get_last_error() == 183:                               # already running: point at it instead of starting twice
        other = api.FindWindowW("JarvisHost", None)
        if other:
            api.PostMessageW(other, api.WM_APP + 9, 0, 0)
        return 0
    api.SetCurrentProcessExplicitAppUserModelID("Jarvis.Assistant")

    def report(args):
        log.error("unhandled error in %s", args.thread.name if args.thread else "?", exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    threading.excepthook = report
    try:
        from .app import Jarvis
        j = Jarvis("--startup" in sys.argv)
        j.host.handlers[api.WM_APP + 9] = lambda w, l: (j.overlay.notice("I'm already here. Hold the talk key and speak.", 3, warn=False), 0)[1]
        j.host.handlers[api.WM_ENDSESSION] = lambda w, l: (j.exit() if w else None, 0)[1]
        j.run()
        return 0
    except Exception:
        log.exception("JARVIS could not start")
        api.MessageBoxW(None, "JARVIS could not start. The reason is at the end of data\\jarvis.log in the JARVIS folder.", "JARVIS", 0x10)
        return 1


if __name__ == "__main__":
    sys.exit(main())
