"""Takes back what JARVIS did to your files, newest first. Known only until he is closed; nothing is ever overwritten."""
from __future__ import annotations

import os
import struct
from pathlib import Path

from .win.actions import ActionError, recycle


def _print(p: Path):
    s = p.stat()
    return s.st_size, s.st_mtime_ns


def recycled(path: Path) -> tuple[Path, Path] | None:
    """The newest thing in the Recycle Bin that came from this place: (its description, itself). $I files hold the old path."""
    best = None
    try:
        bins = list(os.scandir(path.drive + "\\$Recycle.Bin"))
    except OSError:
        return None
    for b in bins:
        try:
            notes = [n for n in os.scandir(b.path) if n.name.upper().startswith("$I")]
        except OSError:                                                  # somebody else's
            continue
        for n in notes:
            try:
                raw = Path(n.path).read_bytes()
                version, _, when = struct.unpack("<qqq", raw[:24])
                name = raw[28:] if version == 2 else raw[24:]
                old = name.decode("utf-16-le", "replace").split("\0")[0]
                body = Path(b.path) / ("$R" + n.name[2:])
                if os.path.normcase(old) == os.path.normcase(str(path)) and body.exists() and (best is None or when > best[0]):
                    best = when, Path(n.path), body
            except (OSError, struct.error):
                continue
    return best[1:] if best else None


class Undo:
    def __init__(self):
        self.done: list[tuple] = []
        self.fresh = False                                               # the last thing he did was to a file, so "undo that" can only mean this

    def before(self, action: str, path: Path, target: Path | None) -> tuple:
        if action == "append":
            return action, path, _print(path) if path.exists() else None
        if action in ("move", "copy") and target is not None and target.is_dir():
            target = target / path.name
        return action, path, target

    def after(self, step: tuple) -> None:
        action, path, extra = step
        thing = extra if action in ("move", "copy") else path
        self.done.append((*step, _print(thing) if action in ("create", "copy", "append") and thing.is_file() else None))
        del self.done[:-20]
        self.fresh = True

    def last(self) -> str:
        if not self.done:
            return ""
        action, path, extra, _ = self.done[-1]
        return {"move": f"put {path.name} back in {path.parent.name}", "delete": f"bring {path.name} back", "append": f"take back the addition to {path.name}", "copy": f"remove the copy of {path.name}"}.get(action, f"remove the new {path.name}")

    def undo(self) -> str:
        if not self.done:
            raise ActionError("There is nothing of mine to undo.")
        action, path, extra, was = self.done[-1]
        said = getattr(self, "_" + action)(path, extra, was)
        self.done.pop()
        return said

    def _free(self, path):
        if path.exists():
            raise ActionError(f"There is already another {path.name} in its old place, so I left everything as it is.")
        path.parent.mkdir(parents=True, exist_ok=True)

    def _move(self, path, target, was):
        if not target.exists():
            raise ActionError(f"{target.name} is no longer where I put it.")
        self._free(path)
        import shutil
        shutil.move(str(target), str(path))
        return f"{path.name} is back in {path.parent.name}."

    def _delete(self, path, extra, was):
        hit = recycled(path)
        if hit is None:
            raise ActionError(f"{path.name} is no longer in the Recycle Bin.")
        self._free(path)
        os.rename(hit[1], path)
        hit[0].unlink(missing_ok=True)
        return f"{path.name} is back in {path.parent.name}."

    def _unchanged(self, thing, was):
        if not thing.exists():
            raise ActionError(f"{thing.name} is already gone.")
        if was and _print(thing) != was:
            raise ActionError(f"{thing.name} has been changed since, so I left it alone.")

    def _create(self, path, extra, was):
        self._unchanged(path, was)
        recycle(path)
        return f"{path.name} is in the Recycle Bin."

    def _copy(self, path, target, was):
        self._unchanged(target, was)
        recycle(target)
        return f"The copy of {path.name} is in the Recycle Bin."

    def _create_folder(self, path, extra, was):
        try:
            path.rmdir()                                                 # only works when it is empty
        except OSError:
            raise ActionError(f"The folder {path.name} is not empty any more, so I left it alone.") from None
        return f"The folder {path.name} is gone again."

    def _append(self, path, old, was):
        self._unchanged(path, was)
        if old is None:
            return self._create(path, None, was)
        with open(path, "r+b") as f:
            f.truncate(old[0])
        self.done = [(*d[:3], _print(path)) if d[3] == old and path in d[1:3] else d for d in self.done]      # his own change does not count as somebody else's
        return f"{path.name} is as it was before."
