"""What JARVIS can do on the PC. These functions only act; deciding whether they may is brain/tools.py's job."""
from __future__ import annotations

import ctypes as C
import difflib
import json
import os
import re
import shutil
import subprocess
import time
from ctypes import wintypes as W
from pathlib import Path

from ..log import log
from . import api
from .hotkey import MODS, VK, key_down, send_keys

NO_WINDOW = 0x08000000
HOME = Path(os.environ.get("USERPROFILE") or Path.home())


class ActionError(Exception):
    """The message explains to the assistant, in plain words, what did not work."""


# ---------------------------------------------------------------- applications and web sites

SYSTEM_APPS = {
    "settings": "ms-settings:", "windows settings": "ms-settings:", "file explorer": "explorer.exe", "explorer": "explorer.exe", "files": "explorer.exe",
    "task manager": "taskmgr.exe", "control panel": "control.exe", "calculator": "calc.exe", "notepad": "notepad.exe", "paint": "mspaint.exe",
    "command prompt": "cmd.exe", "cmd": "cmd.exe", "powershell": "powershell.exe", "recycle bin": "shell:RecycleBinFolder", "downloads": "shell:Downloads",
    "documents": "shell:Personal", "desktop": "shell:Desktop", "pictures": "shell:My Pictures", "music": "shell:My Music", "videos": "shell:My Video",
    "sound settings": "ms-settings:sound", "display settings": "ms-settings:display", "bluetooth settings": "ms-settings:bluetooth",
    "microphone settings": "ms-settings:privacy-microphone", "wifi settings": "ms-settings:network-wifi", "windows update": "ms-settings:windowsupdate",
}
ALIASES = {"vs code": "visual studio code", "vscode": "visual studio code", "code": "visual studio code", "chrome": "google chrome", "edge": "microsoft edge",
           "word": "word", "excel": "excel", "terminal": "terminal", "windows terminal": "terminal", "steam": "steam", "chess app": "chess play learn"}
SITES = {"youtube": "https://www.youtube.com", "google": "https://www.google.com", "gmail": "https://mail.google.com", "github": "https://github.com",
         "chess.com": "https://www.chess.com", "chess com": "https://www.chess.com", "lichess": "https://lichess.org", "reddit": "https://www.reddit.com",
         "wikipedia": "https://www.wikipedia.org", "netflix": "https://www.netflix.com", "twitch": "https://www.twitch.tv", "google maps": "https://maps.google.com",
         "google drive": "https://drive.google.com", "whatsapp web": "https://web.whatsapp.com", "claude": "https://claude.ai", "chatgpt": "https://chatgpt.com"}


def _simplify(name: str) -> str:
    name = re.sub(r"\((?:x?\d+[- ]?bit|new|x\d+)\)|\.(lnk|exe|url)$", " ", name.lower())
    return re.sub(r"[^a-z0-9+#.]+", " ", name).strip()


class Apps:
    """Installed applications, from the Start menu. The list is built the first time it is needed and cached on disk."""

    def __init__(self, cache: Path):
        self.cache = cache
        self._index: dict[str, tuple[str, str]] | None = None          # simplified name -> (shown name, what to launch)

    def index(self, refresh: bool = False) -> dict:
        if self._index is None and not refresh and self.cache.exists() and time.time() - self.cache.stat().st_mtime < 3 * 86400:
            try:
                self._index = {k: tuple(v) for k, v in json.loads(self.cache.read_text("utf-8")).items()}
            except (OSError, ValueError):
                pass
        if self._index is None or refresh:
            self._index = self._scan()
            try:
                self.cache.parent.mkdir(parents=True, exist_ok=True)
                self.cache.write_text(json.dumps(self._index, ensure_ascii=False), "utf-8")
            except OSError:
                pass
        return self._index

    def _scan(self) -> dict:
        found: dict[str, tuple[str, str]] = {}
        for root in (os.environ.get("ProgramData", r"C:\ProgramData"), os.environ.get("APPDATA", "")):
            base = Path(root) / "Microsoft/Windows/Start Menu/Programs"
            if root and base.exists():
                for p in base.rglob("*.lnk"):
                    if not re.search(r"uninstall|readme|help|website|web site|license|release notes|manual|documentation", p.stem, re.I):
                        found.setdefault(_simplify(p.stem), (p.stem, str(p)))
        try:                                                              # Store apps have no shortcut files; Windows lists them here
            out = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                  "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
                                 capture_output=True, timeout=25, creationflags=NO_WINDOW).stdout.decode("utf-8", "replace").strip()
            for a in json.loads(out) if out else ():
                found.setdefault(_simplify(a["Name"]), (a["Name"], "shell:AppsFolder\\" + a["AppID"]))
        except (OSError, ValueError, subprocess.SubprocessError, KeyError, TypeError) as e:
            log.info("Store app list unavailable: %s", e)
        return found

    def find(self, wanted: str, sure: bool = False) -> tuple[str, str] | None:
        """Best match, or None. sure=True accepts only an unmistakable one."""
        w = _simplify(wanted)
        w = re.sub(r"^(the|my) | (app|application|program|game)$", "", w).strip()
        if w in SYSTEM_APPS:
            return w.capitalize(), SYSTEM_APPS[w]
        w = ALIASES.get(w, w)
        if not w:
            return None
        best, score = None, 0.0
        tokens = set(w.split())
        for name, entry in self.index().items():
            have = name.split()
            if name == w:
                return entry
            if name.startswith(w + " ") or name.endswith(" " + w):
                s = 0.9 - 0.02 * len(have)
            elif tokens <= set(have):
                s = 0.84 - 0.02 * len(have)
            else:
                s = 0.8 * difflib.SequenceMatcher(None, w, name).ratio()
            if s > score:
                best, score = entry, s
        return best if score >= (0.8 if sure else 0.62) else None

    def launch(self, wanted: str) -> str:
        hit = self.find(wanted) or (self.index(refresh=True) and self.find(wanted))
        if not hit:
            raise ActionError(f"No installed application matches '{wanted}'.")
        shell_open(hit[1])
        return hit[0]


def shell_open(target: str, args: str | None = None) -> None:
    api.AllowSetForegroundWindow(0xFFFFFFFF)
    rc = api.ShellExecuteW(None, "open", target, args, None, api.SW_SHOWNORMAL)
    if rc <= 32:
        raise ActionError({2: "Windows can't find it.", 3: "Windows can't find that path.", 5: "Windows denied access.", 31: "No application is set up to open it."}.get(rc, f"Windows could not open it (code {rc})."))


def open_url(url: str) -> str:
    u = url.strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*:", u, re.I):
        u = "https://" + u
    if not re.match(r"^https?://[^\s/]+\.[^\s]+$|^https?://localhost", u, re.I):
        raise ActionError("Only ordinary web addresses can be opened.")
    shell_open(u)
    return u


# ---------------------------------------------------------------- windows

def windows() -> list[tuple[int, str, str]]:
    """[(handle, title, program)] of ordinary application windows, front to back."""
    out = []
    mine = os.getpid()

    def each(h, _):
        if api.IsWindowVisible(h) and not api.GetWindow(h, 4):
            title = api.window_text(h)
            ex = api.GetWindowLongPtrW(h, api.GWL_EXSTYLE)
            if title and not (ex & api.WS_EX_TOOLWINDOW and not ex & api.WS_EX_APPWINDOW):
                pid = W.DWORD()
                api.GetWindowThreadProcessId(h, C.byref(pid))
                cloaked = W.DWORD()
                try:
                    C.WinDLL("dwmapi").DwmGetWindowAttribute(W.HWND(h), 14, C.byref(cloaked), 4)       # suspended Store apps are "cloaked"
                except OSError:
                    pass
                if pid.value != mine and not cloaked.value and title != "Program Manager":
                    out.append((h, title, api.process_name(pid.value)))
        return True

    api.EnumWindows(api.ENUMWNDPROC(each), 0)
    return out


def active_window() -> str:
    h = api.GetForegroundWindow()
    if not h:
        return ""
    pid = W.DWORD()
    api.GetWindowThreadProcessId(h, C.byref(pid))
    if pid.value == os.getpid():
        return ""
    title, exe = api.window_text(h), api.process_name(pid.value)
    return f"{title[:90]} ({exe.removesuffix('.exe')})" if title else exe.removesuffix(".exe")


def front() -> tuple[int, str, str]:
    """(handle, title, program) of the window you are working in. Never one of JARVIS's own: then the one behind it is brought forward."""
    h, pid = api.GetForegroundWindow(), W.DWORD()
    if h:
        api.GetWindowThreadProcessId(h, C.byref(pid))
        if pid.value != os.getpid():
            return h, api.window_text(h), api.process_name(pid.value)
    others = [w for w in windows() if not api.IsIconic(w[0])]
    if not others:
        raise ActionError("No window is open.")
    focus(others[0][0])
    return others[0]


def middle(h: int) -> tuple[int, int]:
    r = W.RECT()
    C.windll.user32.GetWindowRect(W.HWND(h), C.byref(r))
    return (r.left + r.right) // 2, (r.top + r.bottom) // 2


def scroll(notches: int) -> None:
    from . import mouse
    mouse.scroll(*middle(front()[0]), notches)


def find_window(wanted: str) -> tuple[int, str]:
    w = _simplify(ALIASES.get(wanted.lower().strip(), wanted))
    best, score = None, 0.0
    for h, title, exe in windows():
        t, e = _simplify(title), _simplify(exe)
        s = 1.0 if w == e or w == t else 0.9 if w in t.split(" - ")[-1] or w in e else 0.8 if set(w.split()) <= set(t.split()) else 0.6 * difflib.SequenceMatcher(None, w, t).ratio()
        if s > score:
            best, score = (h, title), s
    if not best or score < 0.5:
        raise ActionError(f"No open window matches '{wanted}'.")
    return best


def focus(h: int) -> None:
    if api.IsIconic(h):
        api.ShowWindow(h, api.SW_RESTORE)
    if api.SetForegroundWindow(h) and api.GetForegroundWindow() == h:
        return
    me, other = api.GetCurrentThreadId(), api.GetWindowThreadProcessId(api.GetForegroundWindow(), None)      # Windows guards the foreground
    api.AttachThreadInput(me, other, True)
    api.BringWindowToTop(h)
    api.SetForegroundWindow(h)
    api.AttachThreadInput(me, other, False)


def window_action(action: str, wanted: str) -> str:
    h, title = (api.GetForegroundWindow(), api.window_text(api.GetForegroundWindow())) if wanted in ("", "current", "this", "active") else find_window(wanted)
    if action == "focus":
        focus(h)
    elif action == "close":
        api.PostMessageW(h, api.WM_CLOSE, 0, 0)                            # a polite request: the program can still ask about unsaved work
    else:
        api.ShowWindow(h, {"minimize": api.SW_MINIMIZE, "maximize": api.SW_MAXIMIZE, "restore": api.SW_RESTORE}[action])
    return title


# ---------------------------------------------------------------- keyboard, clipboard, media

MEDIA = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}


def media(action: str) -> None:
    send_keys([(MEDIA[action], True), (MEDIA[action], False)])


def press(combo: str) -> None:
    parts = [p.strip().lower() for p in combo.replace(" ", "").split("+") if p.strip()]
    names = {"control": "ctrl", "windows": "win", "escape": "esc", "del": "delete", "return": "enter", "pgup": "pageup", "pgdn": "pagedown"}
    parts = [names.get(p, p) for p in parts]
    mods = [{"ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B}[p] for p in parts if p in MODS]
    keys = [p for p in parts if p not in MODS]
    if len(keys) > 1 or any(k not in VK for k in keys) or not parts:
        raise ActionError(f"'{combo}' is not a key combination I know.")
    seq = mods + [VK[k] for k in keys]
    send_keys([(k, True) for k in seq] + [(k, False) for k in reversed(seq)])


def type_text(text: str, enter: bool = False) -> None:
    units = text.replace("\r\n", "\n").encode("utf-16-le")
    codes = [int.from_bytes(units[i:i + 2], "little") for i in range(0, len(units), 2)]
    for start in range(0, len(codes), 40):
        batch = codes[start:start + 40]
        arr = (api.INPUT * (2 * len(batch)))()
        for i, u in enumerate(batch):
            for k in (0, 1):
                e = arr[2 * i + k]
                e.type = api.INPUT_KEYBOARD
                if u == 10:
                    e.ki = api.KEYBDINPUT(0x0D, 0, api.KEYEVENTF_KEYUP if k else 0, 0, 0)
                else:
                    e.ki = api.KEYBDINPUT(0, u, api.KEYEVENTF_UNICODE | (api.KEYEVENTF_KEYUP if k else 0), 0, 0)
        api.SendInput(len(arr), arr, C.sizeof(api.INPUT))
        time.sleep(0.012)
    if enter:
        send_keys([(0x0D, True), (0x0D, False)])


def _clipboard(fn):
    for _ in range(12):
        if api.OpenClipboard(None):
            try:
                return fn()
            finally:
                api.CloseClipboard()
        time.sleep(0.03)
    raise ActionError("Another program is holding the clipboard.")


def get_clipboard() -> str:
    def read():
        h = api.GetClipboardData(13)
        p = api.GlobalLock(h) if h else None
        if not p:
            return ""
        try:
            return C.wstring_at(p)
        finally:
            api.GlobalUnlock(h)
    return _clipboard(read)


def set_clipboard(text: str) -> None:
    def write():
        data = (text + "\0").encode("utf-16-le")
        h = api.GlobalAlloc(0x2, len(data))
        C.memmove(api.GlobalLock(h), data, len(data))
        api.GlobalUnlock(h)
        api.EmptyClipboard()
        api.SetClipboardData(13, h)
    _clipboard(write)


TERMINALS = re.compile(r"^(cmd|powershell|pwsh|windowsterminal|openconsole|conhost|mintty|putty|kitty|alacritty|wezterm.*|wsl|ubuntu|bash|tabby|hyper)(\.exe)?$", re.I)
_BOUND = {2, 3, 9, 14, *range(0x80, 0x90), *range(0x200, 0x400)}        # clipboard formats that are not plain memory: pictures come as another format too


def _keep_clipboard() -> list | None:
    """Everything on the clipboard, to be put back. None when it is too much to hold."""
    def read():
        kept, total, f = [], 0, 0
        while f := api.EnumClipboardFormats(f):
            h = api.GetClipboardData(f) if f not in _BOUND else None
            n = api.GlobalSize(h) if h else 0
            total += n
            if total > 32_000_000:
                return None
            p = api.GlobalLock(h) if n else None
            if p:
                kept.append((f, C.string_at(p, n)))
                api.GlobalUnlock(h)
        return kept
    return _clipboard(read)


def _put_clipboard(kept: list) -> None:
    def write():
        api.EmptyClipboard()
        for f, data in kept:
            h = api.GlobalAlloc(0x2, max(1, len(data)))
            C.memmove(api.GlobalLock(h), data, len(data))
            api.GlobalUnlock(h)
            api.SetClipboardData(f, h)
    _clipboard(write)


def _passing(text: str) -> list:
    """Text for the clipboard that is there for a moment only: clipboard histories are asked to leave it out."""
    return [(13, (text + "\0").encode("utf-16-le")), (api.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing"), b"\0\0\0\0")]


def copy_selection() -> str:
    """Has the program in front copy what is selected, and puts your clipboard back. Ctrl+Insert, because Ctrl+C would stop a program in a terminal."""
    kept = _keep_clipboard()
    if kept is None:
        return ""
    before = api.GetClipboardSequenceNumber()
    press("ctrl+insert")
    end = time.monotonic() + 0.45
    while api.GetClipboardSequenceNumber() == before:
        if time.monotonic() > end:
            return ""
        time.sleep(0.02)
    time.sleep(0.04)
    try:
        return get_clipboard().replace("\r\n", "\n").strip()[:12000]
    finally:
        _put_clipboard(kept)


def write_over(text: str) -> None:
    """Puts text in place of the selection. Several lines are pasted, because typing Enter would send a message in many programs."""
    if "\n" not in text:
        type_text(text)
        return
    kept = _keep_clipboard()
    if kept is None:
        raise ActionError("The clipboard holds too much to set aside, so I can't paste.")
    _put_clipboard(_passing(text.replace("\r\n", "\n").replace("\n", "\r\n")))
    press("ctrl+v")
    time.sleep(0.8)                                                        # programs fetch it in their own time
    _put_clipboard(kept)


# ---------------------------------------------------------------- brightness

DARKEST = 5                                                                # at 0 some laptops switch the light off altogether


def brightness(level: int | None = None, change: int = 0) -> int:
    """Reads, and optionally sets, the brightness of the built-in screen in percent."""
    k = C.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype, k.CreateFileW.argtypes = W.HANDLE, [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
    k.DeviceIoControl.argtypes = [W.HANDLE, W.DWORD, C.c_void_p, W.DWORD, C.c_void_p, W.DWORD, C.c_void_p, C.c_void_p]
    h = k.CreateFileW(r"\\.\LCD", 0x80000000, 3, None, 3, 0, None)
    now, n = (C.c_ubyte * 3)(), W.DWORD()
    if h in (None, C.c_void_p(-1).value):
        raise ActionError("Only the brightness of a built-in screen can be changed, and I can't find one.")
    try:
        if not k.DeviceIoControl(h, 0x230498, None, 0, now, 3, C.byref(n), None):
            raise ActionError("This screen doesn't let Windows change its brightness.")
        value = now[2] if now[0] == 2 or now[0] == 3 and battery_only() else now[1]
        if level is not None or change:
            value = max(DARKEST, min(100, round(level if level is not None else value + change)))
            levels = (C.c_ubyte * 256)()
            if k.DeviceIoControl(h, 0x230494, None, 0, levels, 256, C.byref(n), None) and n.value:
                value = min((x for x in levels[:n.value] if x >= DARKEST), key=lambda x: abs(x - value), default=value)
            if not k.DeviceIoControl(h, 0x23049C, (C.c_ubyte * 3)(3, value, value), 3, None, 0, C.byref(n), None):
                raise ActionError("Windows didn't let me change the brightness.")
        return value
    finally:
        api.CloseHandle(h)


# ---------------------------------------------------------------- files

PLACES = {"desktop": "Desktop", "documents": "Documents", "downloads": "Downloads", "pictures": "Pictures", "music": "Music", "videos": "Videos", "home": ""}
PRIVATE = re.compile(r"\\(\.ssh|\.gnupg|\.aws|\.azure|\.kube|Credentials|Protect|Vault|Login Data|Cookies|User Data|key\d\.db|logins\.json|wallet)|\.(pem|pfx|p12|kdbx?|key|ppk)$", re.I)


def folder(name: str) -> Path:
    """'desktop' or a path. OneDrive often moves the standard folders, so ask Windows where they are."""
    key = (name or "home").strip().strip("\"'").lower()
    if key in PLACES:
        if key != "home":
            import winreg
            value = {"desktop": "Desktop", "documents": "Personal", "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
                     "pictures": "My Pictures", "music": "My Music", "videos": "My Video"}[key]
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
                    p = Path(os.path.expandvars(winreg.QueryValueEx(k, value)[0]))
                    if p.exists():
                        return p
            except OSError:
                pass
        return HOME / PLACES[key]
    return resolve(name)


def resolve(text: str) -> Path:
    t = os.path.expandvars(text.strip().strip("\"'").replace("/", "\\"))
    if t.startswith("~"):
        t = str(HOME) + t[1:]
    p = Path(t)
    if not p.is_absolute():
        head, *rest = p.parts or ("",)
        p = folder(head).joinpath(*rest) if head.lower() in PLACES else HOME / p
    return Path(os.path.normpath(p))


def find_files(query: str, where: str = "", limit: int = 25, seconds: float = 6.0) -> list[Path]:
    """Name search over the user's own folders, newest first."""
    words = [w for w in re.split(r"[\s*?]+", query.lower()) if w]
    roots = [folder(where)] if where else [folder(k) for k in ("desktop", "documents", "downloads", "pictures", "videos", "music")]
    skip = {"node_modules", ".git", "appdata", "$recycle.bin", "__pycache__", "venv", ".venv", "site-packages"}
    end, hits, seen = time.monotonic() + seconds, [], set()
    stack = [r for r in roots if r.exists()]
    while stack and time.monotonic() < end and len(hits) < 400:
        d = stack.pop()
        try:
            for e in os.scandir(d):
                n = e.name.lower()
                if e.is_dir(follow_symlinks=False):
                    if n not in skip and not n.startswith("."):
                        stack.append(Path(e.path))
                elif all(w in n for w in words) and e.path not in seen:
                    seen.add(e.path)
                    hits.append((e.stat().st_mtime, Path(e.path)))
        except OSError:
            continue
    return [p for _, p in sorted(hits, reverse=True)[:limit]]


DOCUMENTS = {".pdf", ".docx", ".xlsx", ".xlsm", ".pptx"}                   # read in the helper, see worker/documents.py


def may_read(path: Path) -> None:
    if PRIVATE.search(str(path)):
        raise ActionError("That file holds credentials or private keys, so I leave it alone.")
    if not path.is_file():
        raise ActionError(f"There is no file at {path}.")
    if path.stat().st_size > (100_000_000 if path.suffix.lower() in DOCUMENTS else 30_000_000):
        raise ActionError("That file is too large to read.")


def read_text(path: Path, limit: int = 14000) -> str:
    may_read(path)
    raw = path.read_bytes()[: limit * 4]
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")[:limit]
    if b"\0" in raw[:4000]:
        raise ActionError(f"{path.name} isn't a text file. Open it on screen and ask me to look at it instead.")
    return raw.decode("utf-8-sig", "replace")[:limit]


class SHFILEOPSTRUCTW(C.Structure):
    _fields_ = [("hwnd", W.HWND), ("wFunc", W.UINT), ("pFrom", W.LPCWSTR), ("pTo", W.LPCWSTR), ("fFlags", W.WORD),
                ("fAnyOperationsAborted", W.BOOL), ("hNameMappings", C.c_void_p), ("lpszProgressTitle", W.LPCWSTR)]


def recycle(path: Path) -> None:
    """Deleting always means the Recycle Bin, never permanent removal."""
    if not path.exists():
        raise ActionError(f"There is nothing at {path}.")
    buf = C.create_unicode_buffer(str(path) + "\0")
    op = SHFILEOPSTRUCTW(None, 3, C.cast(buf, W.LPCWSTR), None, 0x0040 | 0x0010 | 0x0400 | 0x0004, False, None, None)
    rc = api.shell32.SHFileOperationW(C.byref(op))
    if rc or op.fAnyOperationsAborted or path.exists():
        raise ActionError(f"Windows could not move it to the Recycle Bin (code {rc}).")


def guard_location(p: Path) -> None:
    low = str(p).lower()
    for bad in (os.environ.get("SystemRoot", r"C:\Windows"), os.environ.get("ProgramFiles", r"C:\Program Files"),
                os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramData", r"C:\ProgramData")):
        if low == bad.lower() or low.startswith(bad.lower() + "\\"):
            raise ActionError("That belongs to Windows or an installed program, so I won't change it.")
    if len(p.parts) <= 2 or p == HOME or p.parent == HOME and p.name.lower() in (v.lower() for v in PLACES.values() if v):
        raise ActionError("That is a whole drive or one of your main folders, so I won't change it.")


def change_file(action: str, path: Path, target: Path | None = None, content: str = "") -> str:
    guard_location(path)
    if target is not None:
        guard_location(target)
    if action == "create":
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "x", encoding="utf-8") as f:                       # "x" refuses to overwrite
            f.write(content)
        return f"Created {path}."
    if action == "append":
        with open(path, "a", encoding="utf-8") as f:
            f.write(content)
        return f"Added to {path}."
    if action == "create_folder":
        path.mkdir(parents=True, exist_ok=False)
        return f"Created the folder {path}."
    if action == "delete":
        recycle(path)
        return f"Moved {path.name} to the Recycle Bin."
    if not path.exists():
        raise ActionError(f"There is nothing at {path}.")
    if target is None:
        raise ActionError("A destination is needed.")
    if target.is_dir() and action in ("move", "copy"):
        target = target / path.name
    if target.exists():
        raise ActionError(f"{target.name} already exists there, so nothing was changed.")
    target.parent.mkdir(parents=True, exist_ok=True)
    if action == "copy":
        shutil.copytree(path, target) if path.is_dir() else shutil.copy2(path, target)
        return f"Copied to {target}."
    shutil.move(str(path), str(target))
    return f"Moved to {target}."


# ---------------------------------------------------------------- commands, power, status

DANGEROUS = re.compile(
    r"\bformat(\.com)?\s+[a-z]:|\bdiskpart\b|\bClear-Disk\b|\bFormat-Volume\b|\bRemove-Partition\b|\bbcdedit\b|\bvssadmin\b|\bcipher\s+/w|\bwbadmin\b"
    r"|(Remove-Item|\brm\b|\bdel\b|\berase\b|\brd\b|\brmdir\b|\bri\b).*(-r\w*|/s|\*|[a-z]:\\?(\s|$|\"|'))"
    r"|\breg(\.exe)?\s+delete|Remove-ItemProperty|Set-MpPreference|Add-MpPreference|DisableRealtimeMonitoring|Set-ExecutionPolicy|\bnetsh\s+advfirewall"
    r"|\bnet\s+user\b|New-LocalUser|Add-LocalGroupMember|\btakeown\b|\bicacls\b|EncodedCommand|\s-enc\b|FromBase64String|\biex\b|Invoke-Expression|DownloadString"
    r"|DownloadFile|Invoke-WebRequest|\biwr\b|\bcurl\b|\bwget\b|Start-BitsTransfer|\bschtasks\b|Register-ScheduledTask|-Verb\s+RunAs|\bsc(\.exe)?\s+(delete|config)", re.I | re.S)


def run_powershell(command: str, timeout: float = 60, cancelled=lambda: False) -> str:
    """Waits for the command itself, not for programs it has opened: those keep a pipe open for as long as they run, so the output goes to files."""
    import tempfile
    import time
    script = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; " + command
    with tempfile.TemporaryFile() as o, tempfile.TemporaryFile() as e:
        r = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], stdin=subprocess.DEVNULL, stdout=o, stderr=e, cwd=str(HOME), creationflags=NO_WINDOW)
        end = time.monotonic() + timeout
        while r.poll() is None:
            if cancelled() or time.monotonic() > end:
                r.kill()
                r.wait()
                raise ActionError("The command was interrupted." if cancelled() else f"The command was still running after {int(timeout)} seconds, so I stopped waiting for it. A program it opened may still be open.")
            try:
                r.wait(0.1)
            except subprocess.TimeoutExpired:
                pass
        o.seek(0)
        e.seek(0)
        out = o.read().decode("utf-8", "replace").strip()
        err = e.read().decode("utf-8", "replace").strip()
    text = (out + ("\n[errors]\n" + err if err else "")).strip() or "(no output)"
    return f"Exit code {r.returncode}.\n{text[:9000]}"


def power(action: str) -> None:
    if action == "lock":
        api.LockWorkStation()
    elif action == "sleep":
        C.WinDLL("powrprof").SetSuspendState(False, False, False)
    else:
        subprocess.Popen(["shutdown.exe", {"restart": "/r", "shutdown": "/s", "sign_out": "/l"}[action]] + ([] if action == "sign_out" else ["/t", "20"]), creationflags=NO_WINDOW)


class MEMORYSTATUSEX(C.Structure):
    _fields_ = [("dwLength", W.DWORD), ("dwMemoryLoad", W.DWORD)] + [(n, C.c_ulonglong) for n in ("total", "avail", "tpf", "apf", "tv", "av", "aev")]


class POWERSTATUS(C.Structure):
    _fields_ = [("ac", C.c_ubyte), ("flag", C.c_ubyte), ("percent", C.c_ubyte), ("saver", C.c_ubyte), ("left", W.DWORD), ("full", W.DWORD)]


class PROCESSENTRY32W(C.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("pid", W.DWORD), ("heap", C.c_size_t), ("mod", W.DWORD), ("threads", W.DWORD),
                ("parent", W.DWORD), ("pri", W.LONG), ("flags", W.DWORD), ("exe", W.WCHAR * 260)]


class PROCESS_MEMORY(C.Structure):
    _fields_ = [("cb", W.DWORD), ("faults", W.DWORD)] + [(n, C.c_size_t) for n in ("peak_ws", "ws", "qpp", "qp", "qpnp", "qnp", "pagefile", "peak_pagefile", "private")]


def memory_of(pid: int) -> tuple[int, int]:
    """(working set, private bytes) of a process."""
    h = api.OpenProcess(0x1000, False, pid)
    if not h:
        return 0, 0
    try:
        m = PROCESS_MEMORY()
        m.cb = C.sizeof(m)
        f = api.kernel32.K32GetProcessMemoryInfo
        f.argtypes = [W.HANDLE, C.c_void_p, W.DWORD]
        return (m.ws, m.private) if f(h, C.byref(m), m.cb) else (0, 0)
    finally:
        api.CloseHandle(h)


def processes() -> list[tuple[str, int, int]]:
    """[(program, count, memory in bytes)], largest first, with instances of the same program added up."""
    snap = C.WinDLL("kernel32").CreateToolhelp32Snapshot
    snap.restype = W.HANDLE
    h = snap(2, 0)
    e, total = PROCESSENTRY32W(), {}
    e.dwSize = C.sizeof(e)
    k = api.kernel32
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [W.HANDLE, C.c_void_p]
    ok = k.Process32FirstW(h, C.byref(e))
    while ok:
        n, m = total.get(e.exe, (0, 0))
        total[e.exe] = (n + 1, m + memory_of(e.pid)[0])
        ok = k.Process32NextW(h, C.byref(e))
    api.CloseHandle(h)
    return sorted(((n.removesuffix(".exe"), c, m) for n, (c, m) in total.items()), key=lambda t: -t[2])


def _cpu_times():
    a = [W.FILETIME() for _ in range(3)]
    api.kernel32.GetSystemTimes(*(C.byref(x) for x in a))
    idle, kern, user = ((x.dwHighDateTime << 32) + x.dwLowDateTime for x in a)
    return idle, kern + user


def battery() -> tuple[int, bool] | None:
    """(percent, charging), or None on a PC without a battery."""
    p = POWERSTATUS()
    api.kernel32.GetSystemPowerStatus(C.byref(p))
    return None if p.flag == 128 or p.percent == 255 else (p.percent, bool(p.flag & 8))


def battery_only() -> bool:
    p = POWERSTATUS()
    api.kernel32.GetSystemPowerStatus(C.byref(p))
    return p.ac == 0


def locked() -> bool:
    """True while the lock screen or a question from Windows itself covers the desktop."""
    u = C.WinDLL("user32")
    u.OpenInputDesktop.restype, u.OpenInputDesktop.argtypes = C.c_void_p, [W.DWORD, W.BOOL, W.DWORD]
    u.CloseDesktop.argtypes = [C.c_void_p]
    d = u.OpenInputDesktop(0, False, 0x0100)
    if d:
        u.CloseDesktop(d)
    return not d


def memory_in_use() -> int:
    """Percent of the PC's memory."""
    m = MEMORYSTATUSEX()
    m.dwLength = C.sizeof(m)
    api.kernel32.GlobalMemoryStatusEx(C.byref(m))
    return m.dwMemoryLoad


def status() -> dict:
    m = MEMORYSTATUSEX()
    m.dwLength = C.sizeof(m)
    api.kernel32.GlobalMemoryStatusEx(C.byref(m))
    p = POWERSTATUS()
    api.kernel32.GetSystemPowerStatus(C.byref(p))
    i0, t0 = _cpu_times()
    time.sleep(0.4)
    i1, t1 = _cpu_times()
    disks = {}
    for d in "CDEFG":
        try:
            u = shutil.disk_usage(f"{d}:\\")
            disks[d] = f"{u.free / 1e9:.0f} GB free of {u.total / 1e9:.0f}"
        except OSError:
            pass
    k = api.kernel32
    k.GetTickCount64.restype = C.c_ulonglong
    return {"cpu_percent": round(100 * (1 - (i1 - i0) / max(1, t1 - t0))), "memory": f"{(m.total - m.avail) / 2**30:.1f} of {m.total / 2**30:.1f} GB in use ({m.dwMemoryLoad} percent)",
            "battery": None if p.flag == 128 or p.percent == 255 else {"percent": p.percent, "charging": bool(p.flag & 8), "plugged_in": p.ac == 1,
                                                                       "minutes_left": None if p.left == 0xFFFFFFFF else p.left // 60},
            "disks": disks, "hours_since_start": round(k.GetTickCount64() / 3.6e6, 1),
            "largest_programs": [f"{n} {mem / 2**20:.0f} MB" + (f" in {c} processes" if c > 1 else "") for n, c, mem in processes()[:6]]}


# ---------------------------------------------------------------- start with Windows

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"


def starts_with_windows(command: str | None = None, on: bool | None = None) -> bool:
    import winreg
    if on is not None:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as k:
            if on:
                winreg.SetValueEx(k, "JARVIS", 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(k, "JARVIS")
                except OSError:
                    pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as k:
            return bool(winreg.QueryValueEx(k, "JARVIS")[0])
    except OSError:
        return False
