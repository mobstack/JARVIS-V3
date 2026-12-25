"""A minimal UCI client. Stockfish runs only for the second or two that an analysis takes."""
from __future__ import annotations

import os
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Line:
    pv: list[str]                         # moves in UCI notation
    cp: int | None                        # centipawns for the side to move
    mate: int | None
    depth: int

    @property
    def value(self) -> int:
        return self.cp if self.mate is None else (100000 - abs(self.mate)) * (1 if self.mate > 0 else -1)


class EngineError(Exception):
    pass


def locate(folder: Path) -> Path | None:
    for p in sorted(folder.rglob("stockfish*")) if folder.exists() else ():
        if p.is_file() and (p.suffix.lower() == ".exe" or os.name != "nt" and os.access(p, os.X_OK)):
            return p
    return None


class Stockfish:
    def __init__(self, exe: Path, threads: int = 0, hash_mb: int = 64):
        flags = 0x08000000 | 0x00004000 if os.name == "nt" else 0              # no window, below-normal priority
        self.p = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="ascii", errors="replace",
                                  bufsize=1, creationflags=flags, cwd=str(Path(exe).parent))
        self._guard = threading.Timer(60, self.p.kill)
        self._guard.daemon = True
        self._guard.start()
        self._send("uci")
        self._until("uciok")
        self._send(f"setoption name Threads value {threads or max(1, min(4, (os.cpu_count() or 2) - 1))}")
        self._send(f"setoption name Hash value {hash_mb}")

    def _send(self, s: str):
        try:
            self.p.stdin.write(s + "\n")
            self.p.stdin.flush()
        except OSError as e:
            raise EngineError("Stockfish stopped") from e

    def _until(self, word: str) -> list[str]:
        out = []
        for line in self.p.stdout:
            line = line.strip()
            out.append(line)
            if line.startswith(word):
                return out
        raise EngineError("Stockfish stopped unexpectedly")

    def analyse(self, fen: str, seconds: float, lines: int = 3) -> list[Line]:
        self._send(f"setoption name MultiPV value {lines}")
        self._send(f"position fen {fen}")
        self._send("isready")
        self._until("readyok")
        self._send(f"go movetime {int(seconds * 1000)}")
        table: dict[int, dict[int, Line]] = {}
        said = self._until("bestmove")
        for raw in said:
            t = raw.split()
            if t[:1] != ["info"] or "pv" not in t or "score" not in t or "lowerbound" in t or "upperbound" in t:
                continue
            at = lambda k: t[t.index(k) + 1]                                       # noqa: E731
            i = t.index("score")
            cp, mate = (int(t[i + 2]), None) if t[i + 1] == "cp" else (None, int(t[i + 2]))
            table.setdefault(int(at("depth")), {})[int(at("multipv")) if "multipv" in t else 1] = Line(t[t.index("pv") + 1:], cp, mate, int(at("depth")))
        found: list[Line] = []
        for depth in sorted(table, reverse=True):                                  # the last depth is usually unfinished: fill up from the one before
            for k in sorted(table[depth]):
                if all(table[depth][k].pv[0] != l.pv[0] for l in found):
                    found.append(table[depth][k])
            if len(found) >= lines:
                break
        choice = said[-1].split()[1]
        return sorted(found, key=lambda l: (l.pv[0] != choice, -l.value))[:lines]

    def close(self):
        self._guard.cancel()
        try:
            self._send("quit")
            self.p.wait(1)
        except (EngineError, subprocess.TimeoutExpired):
            self.p.kill()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class start:                                                                       # noqa: N801  (reads as a verb where it is used)
    """Launches Stockfish in the background. get() waits for it; discard() ends it if nobody took it."""

    def __init__(self, engines):
        self._engine = None
        self._thread = threading.Thread(target=self._run, args=(engines,), name="stockfish", daemon=True)
        self._thread.start()

    def _run(self, engines):
        exe = locate(engines)
        if exe:
            try:
                self._engine = Stockfish(exe)
            except (EngineError, OSError):
                pass

    def get(self):
        self._thread.join(20)
        e, self._engine = self._engine, None
        return e

    def discard(self):
        e = self.get()
        if e:
            e.close()
