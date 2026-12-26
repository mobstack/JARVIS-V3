"""Bigger jobs, done by Claude Code: repositories, programming, installing and setting things up, work on many files.

JARVIS hands over the task in your words, keeps you posted and tells you the result. Claude Code works on its own in one
folder, with your own Claude account, in "auto" mode: its safety check looks at every step and refuses dangerous ones.
Nothing is left running when JARVIS is closed.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from .log import log
from .worker.client import tie_to_parent

BRIEF = """You were started by JARVIS, a voice assistant, for a job its user asked for aloud. Nobody can answer questions while you work: decide sensible details yourself, \
and if something essential is missing, stop and say what. The words came through speech recognition, so names may be misspelt; check that a repository is really the one meant before you use it. \
Read what a downloaded project's install scripts do before you run them. Keep to the job and to its folder; if the folder is a collection of projects and the job is a new one, make a new subfolder for it. Do not push, publish, or spend money unless the task says so. \
When asked whether something works, really run it and look at the outcome. \
Your last message is read aloud: at most 70 words of plain spoken sentences, no markdown, lists, code or long paths. Say what you did, whether you ran it and it worked, and honestly what did not or was not tried."""


class JobError(Exception):
    """The message explains to the assistant, in plain words, what did not work."""


def find_claude() -> str | None:
    own = Path.home() / ".local" / "bin" / "claude.exe"
    return shutil.which("claude") or (str(own) if own.exists() else None)


def short(e: dict) -> str:
    """What a step is about, in a few words for the overlay."""
    i = e.get("input") or {}
    name = e.get("name", "")
    if i.get("description"):
        return str(i["description"])[:80]
    target = str(i.get("file_path") or i.get("url") or i.get("query") or i.get("pattern") or "")
    verb = {"Read": "Reading", "Edit": "Changing", "Write": "Writing", "Grep": "Searching for", "Glob": "Looking for", "WebSearch": "Searching the web for", "WebFetch": "Reading"}.get(name, name)
    return f"{verb} {re.split(r'[\\/]', target)[-1] if 'file_path' in i else target}"[:80].strip()


class Jobs:
    def __init__(self, finished, status):
        """finished(folder, report, ok) and status(text) are called from this class's own thread."""
        self.finished, self.status = finished, status
        self.task = self.doing = self.report = ""
        self.folder: Path | None = None
        self.session = ""
        self.steps = 0
        self._began = 0.0
        self._proc: subprocess.Popen | None = None
        self._tie = None
        self._stopped = False
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return find_claude() is not None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def command(self, resume: bool) -> list[str]:
        return [find_claude(), "-p", "--permission-mode", "auto", "--output-format", "stream-json", "--verbose", "--append-system-prompt", BRIEF, "--resume" if resume else "--session-id", self.session]

    def start(self, task: str, folder: Path, more: bool = False) -> None:
        with self._lock:
            if self.running:
                raise JobError(f"a job is still running: {self.task[:100]}. It has to finish or be stopped first")
            if find_claude() is None:
                raise JobError("Claude Code is not installed")
            if more and not self.session:
                raise JobError("there is no earlier job to continue")
            folder.mkdir(parents=True, exist_ok=True)
            self.close()
            if not more:
                self.session = str(uuid.uuid4())
            self.task, self.folder, self.doing, self.report, self.steps, self._stopped, self._began = task, folder, "Getting started", "", 0, False, time.monotonic()
            self._proc = subprocess.Popen(self.command(more), cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=0x08000000)
            self._tie = tie_to_parent(self._proc)
            log.info("job started (pid %s)", self._proc.pid)
            threading.Thread(target=self._follow, args=(self._proc, task), name="job", daemon=True).start()

    def _follow(self, proc, task) -> None:
        result = None
        try:
            proc.stdin.write(task.encode("utf-8"))                       # not on the command line, where quotes and dashes would have a meaning
            proc.stdin.close()
            for line in proc.stdout:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if e.get("type") == "assistant" and not e.get("parent_tool_use_id"):
                    for part in (e.get("message") or {}).get("content") or ():
                        if part.get("type") == "tool_use":
                            self.steps += 1
                            self.doing = short(part)
                            self.status(self.doing)
                elif e.get("type") == "result":
                    result = e
        except (OSError, ValueError) as e:
            log.info("job: %s", e)
        proc.wait()
        log.info("job ended after %d steps, %.0f s, %s", self.steps, time.monotonic() - self._began, (result or {}).get("subtype", "no result"))
        if self._stopped:
            return
        ok = bool(result) and not result.get("is_error")
        self.report = str((result or {}).get("result") or "").strip() or ("It finished without a report." if ok else "It ended early and left no report.")
        if (result or {}).get("permission_denials"):
            self.report += " Its safety check refused some steps."
        self.finished(self.folder, self.report, ok)

    def describe(self) -> str:
        if self.running:
            m = int((time.monotonic() - self._began) / 60)
            return f"Still working in {self.folder.name}, {f'{m} minutes' if m > 1 else 'about a minute' if m else 'less than a minute'} so far, {self.steps} steps. Right now: {self.doing}. The job: {self.task[:300]}"
        return f"No job is running. The last one, in {self.folder}: {self.task[:300]}\nIts report: {self.report or 'it was stopped'}" if self.folder else "There has been no job yet."

    def stop(self) -> bool:
        was, self._stopped = self.running, True
        self.close()
        return was

    def close(self) -> None:
        """Ends the job with everything it has started: closing the handle makes Windows do it."""
        tie, self._tie = self._tie, None
        if tie:
            import ctypes as C
            k = C.WinDLL("kernel32")
            k.CloseHandle.argtypes = [C.c_void_p]
            k.CloseHandle(tie)


def named_folder(heard: str) -> str:
    """The project somebody named aloud: "integrate it into my robot project, and ..." gives "robot". Small models tend to drop this part."""
    m = re.search(r"\binto (?:my |the |our |a )?[\"']?(.+?)[\"']?(?: (?:project|folder|repo|repository|app))?(?=[,.;!?]|$| and | so | then | after | but )", heard, re.I) \
        or re.search(r"\b(?:in|to|inside) (?:my |the |our )[\"']?((?:[\w-]+ ){0,3}?[\w-]+)[\"']? (?:project|folder|repo|repository)\b", heard, re.I)
    return m.group(1).strip() if m else ""


def find_folder(name: str, places: list[Path], projects: Path) -> Path:
    """A folder by its spoken name ("my robot project"), a path, or a new one under projects when the name is empty."""
    if not name.strip():
        return projects
    if re.match(r"[A-Za-z]:[\\/]|~", name):
        p = Path(os.path.expanduser(name)).resolve()
        if p.is_dir():
            return p
        raise JobError(f"there is no folder {p}")
    flat = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())                 # noqa: E731
    core = lambda s: flat(re.sub(r"\b(my|the|project|folder|repo|repository|app)\b", " ", re.sub(r"[-_.]", " ", s.lower()))) or flat(s)      # noqa: E731
    want = core(name)
    found = []
    for place in places:
        try:
            found += [p for p in place.iterdir() if p.is_dir() and not p.name.startswith(".")]
        except OSError:
            continue
    exact = [p for p in found if flat(p.name) == flat(name)] or [p for p in found if core(p.name) == want]
    near = exact or [p for p in found if want and want in flat(p.name)]
    if len(near) == 1:
        return near[0]
    raise JobError(f"several folders could be meant: {', '.join(str(p) for p in near[:5])}" if near else f"no folder called {name} was found. Ask where it is, or whether it should be new")
