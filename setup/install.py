"""Second half of the installer (the first is bootstrap.ps1, which fetches Python itself).

    install.py             download, verify and unpack whatever is missing; make shortcuts; start JARVIS
    install.py --studio    add the richer Studio voice
    install.py --wake      add the part that listens for "Hey Jarvis"
    install.py --remove    remove shortcuts, the start-up entry and saved API keys; then delete the folder yourself
    install.py --no-launch do everything except start JARVIS

    Exit code: 0 all well, 1 not installed, 2 installed but the self-test found a problem.

Nothing is written outside the JARVIS folder except two shortcuts. No administrator rights are needed.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import ssl
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent
RUNTIME, MODELS, ENGINES, DOWNLOADS = HOME / "runtime", HOME / "models", HOME / "engines", HOME / "downloads"
SITE = RUNTIME / "Lib" / "site-packages"
MB = 1024 * 1024


def say(text: str = "") -> None:
    print(text, flush=True)


def stamp(c: dict) -> Path:
    root = {"wheel": SITE, "model": MODELS, "engine": ENGINES}[c["kind"]]
    return root / f".{c.get('folder') or c['url'].rsplit('/', 1)[-1].split('-')[0]}.installed"


def installed(c: dict) -> bool:
    try:
        return stamp(c).read_text() == c["sha256"]
    except OSError:
        return False


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(4 * MB):
            h.update(b)
    return h.hexdigest()


def trust() -> ssl.SSLContext:
    t = ssl.create_default_context()                                             # full checking against the Windows certificate store
    t.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return t


def download(c: dict) -> Path:
    """Fetches one file, resuming a partial one, and refuses it unless its SHA-256 is exactly right."""
    DOWNLOADS.mkdir(exist_ok=True)
    target = DOWNLOADS / c["url"].rsplit("/", 1)[-1]
    if target.exists() and target.stat().st_size == c["size"] and sha256(target) == c["sha256"]:
        return target
    part = target.with_name(target.name + ".part")
    for attempt in range(5):
        have = part.stat().st_size if part.exists() else 0
        if have > c["size"]:
            part.unlink()
            have = 0
        if have < c["size"]:
            req = urllib.request.Request(c["url"], headers={"User-Agent": "JARVIS-installer", **({"Range": f"bytes={have}-"} if have else {})})
            try:
                with urllib.request.urlopen(req, timeout=30, context=trust()) as r:
                    if have and r.status != 206:
                        have = 0
                    with open(part, "ab" if have else "wb") as f:
                        t = shown = time.monotonic()
                        got = have
                        while b := r.read(256 * 1024):
                            f.write(b)
                            got += len(b)
                            if time.monotonic() - shown > 0.25:
                                shown = time.monotonic()
                                speed = (got - have) / max(0.1, shown - t) / MB
                                print(f"\r   {got / c['size']:4.0%}  {got / MB:6.0f} of {c['size'] / MB:.0f} MB  {speed:5.1f} MB/s ", end="", flush=True)
                print("\r" + " " * 60 + "\r", end="")
            except (urllib.error.URLError, OSError) as e:
                print()
                if attempt == 4:
                    raise SystemExit(f"\nCould not download {c['url']}\n{e}\nCheck the internet connection and run the installer again; it continues where it stopped.")
                if isinstance(getattr(e, "reason", e), ssl.SSLCertVerificationError):       # let Windows fetch a root certificate it does not have yet
                    curl = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "curl.exe")
                    subprocess.run([curl, "-sSIL", "--max-time", "20", "-o", "NUL", c["url"]], check=False)
                else:
                    say(f"   connection problem ({e}); trying again")
                    time.sleep(2 * (attempt + 1))
                continue
        if part.stat().st_size == c["size"] and sha256(part) == c["sha256"]:
            os.replace(part, target)
            return target
        part.unlink()
        say("   the file did not match its expected fingerprint; fetching it again")
    raise SystemExit(f"\n{c['url']} does not match its published fingerprint, so it was not installed.")


def unpack(c: dict, archive: Path) -> None:
    if c["kind"] == "wheel":
        SITE.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive) as z:
            for n in z.namelist():
                if ".data/" in n or n.endswith((".lib", ".h", ".exe", ".pyi")) or "/tests/" in n or n.startswith(("/", "..")) or ".." in n.split("/"):
                    continue
                z.extract(n, SITE)
    else:
        folder = (MODELS if c["kind"] == "model" else ENGINES) / c["folder"]
        fresh = folder.with_name(folder.name + ".new")
        shutil.rmtree(fresh, ignore_errors=True)
        fresh.mkdir(parents=True)
        if c["kind"] == "engine":
            with zipfile.ZipFile(archive) as z:
                exe = next(n for n in z.namelist() if n.endswith(".exe"))
                for name, source in (("stockfish.exe", exe), ("Copying.txt", next((n for n in z.namelist() if n.endswith("Copying.txt")), None))):
                    if source:
                        with z.open(source) as a, open(fresh / name, "wb") as b:
                            shutil.copyfileobj(a, b, MB)
        else:
            with tarfile.open(archive, "r:bz2") as t:
                for m in t:
                    rel = m.name.removeprefix("./").split("/", 1)[-1]              # without the archive's own top folder
                    if not m.isfile() or not any(rel == k or k.endswith("/") and rel.startswith(k) for k in c["keep"]):
                        continue
                    if rel.startswith("espeak-ng-data/") and rel.endswith("_dict") and not rel.endswith("/en_dict"):
                        continue                                              # pronunciation data for a hundred other languages
                    m.name = rel
                    t.extract(m, fresh, filter="data")
        lacking = [k for k in c.get("keep", ["stockfish.exe"]) if not (fresh / k).exists()]
        if lacking:
            raise SystemExit(f"{c['name']} was downloaded, but {', '.join(lacking)} is missing from it. Nothing was changed.")
        shutil.rmtree(folder, ignore_errors=True)
        os.replace(fresh, folder)
        if c["folder"] == "voice-studio":
            make_studio_voice(folder)
    stamp(c).write_text(c["sha256"])


def make_studio_voice(folder: Path) -> None:
    """JARVIS's own voice: a blend of three British male styles, made here rather than copied from anyone."""
    say("   mixing JARVIS's own voice")
    sys.path[:0] = [str(HOME / "app"), str(SITE)]
    from jarvis.worker.speech import blend_voice
    blend_voice(folder / "voices.bin", folder / "jarvis-voice.bin", 54, {27: 0.55, 26: 0.25, 24: 0.20})
    (folder / "voices.bin").unlink()


def powershell(script: str) -> str:
    r = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], capture_output=True, text=True, errors="replace")
    return (r.stdout + r.stderr).strip()


def shortcuts(remove: bool = False) -> None:
    q = lambda p: "'" + str(p).replace("'", "''") + "'"                       # noqa: E731
    body = f"""
$sh = New-Object -ComObject WScript.Shell
foreach ($place in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {{
  $file = Join-Path $place 'JARVIS.lnk'
  {"if (Test-Path $file) { Remove-Item $file }" if remove else f'''
  $s = $sh.CreateShortcut($file)
  $s.TargetPath = {q(RUNTIME / "pythonw.exe")}
  $s.Arguments = '-m jarvis'
  $s.WorkingDirectory = {q(HOME)}
  $s.IconLocation = {q(HOME / "app" / "jarvis" / "assets" / "jarvis.ico")}
  $s.Description = 'Your personal assistant. Hold F5 and speak.'
  $s.Save()'''}
}}"""
    out = powershell(body)
    if out:
        say("   " + out[:300])


def close_running() -> None:
    """Files in use cannot be replaced, and an update needs a fresh start."""
    import ctypes
    u = ctypes.WinDLL("user32")
    u.FindWindowW.restype = ctypes.c_void_p
    u.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    window = u.FindWindowW("JarvisHost", None)
    if window:
        say("Closing the JARVIS that is running")
        u.PostMessageW(window, 0x16, 1, 0)                                      # what Windows itself sends when you sign out
        for _ in range(60):
            time.sleep(0.1)
            if not u.FindWindowW("JarvisHost", None):
                time.sleep(0.5)
                break


def remove() -> None:
    say("Removing JARVIS from Windows.")
    close_running()
    shortcuts(remove=True)
    sys.path[:0] = [str(HOME / "app")]
    from jarvis import keys
    from jarvis.brain.providers import PRESETS
    from jarvis.win import actions
    actions.starts_with_windows(on=False)
    for name in (*PRESETS, "calendar", "mail"):
        keys.save(name, "")
    say(f"Shortcuts, the start-up entry and saved API keys are gone.\nDelete this folder to finish:\n  {HOME}")


def main() -> int:
    if "--remove" in sys.argv:
        remove()
        return 0
    extra = "studio" if "--studio" in sys.argv else "wake" if "--wake" in sys.argv else ""
    parts = json.loads((HOME / "setup" / "components.json").read_text("utf-8"))
    wanted = parts[extra or "base"]
    missing = [c for c in wanted if not installed(c)]
    say()
    if not extra:
        close_running()
    if missing:
        total = sum(c["size"] for c in missing)
        if shutil.disk_usage(HOME).free < total * 4:
            raise SystemExit(f"JARVIS needs about {total * 4 / 1024 ** 3:.1f} GB of free space while installing.")
        say(f"To download: {total / MB:.0f} MB, from the official sources below.")
        for c in missing:
            say(f"   {c['size'] / MB:6.1f} MB  {c['name']}  ({c['url'].split('/')[2]})")
        say()
        for i, c in enumerate(missing, 1):
            say(f"[{i}/{len(missing)}] {c['name']}")
            unpack(c, download(c))
        shutil.rmtree(DOWNLOADS, ignore_errors=True)
    else:
        say("Everything is already installed.")
    if extra:
        say("\nThe Studio voice is ready. Choose it in Settings, Voice." if extra == "studio" else "\nReady. Switch on Hey Jarvis in Settings, Everyday.")
        return 0
    say("Creating shortcuts on the desktop and in the Start menu")
    shortcuts()
    import compileall
    compileall.compile_dir(HOME / "app", quiet=2)
    say("\nTesting every part on this PC (about half a minute, no sound, no microphone)")
    healthy = subprocess.run([str(RUNTIME / "python.exe"), "-m", "jarvis", "--check", "--silent"], cwd=HOME).returncode == 0
    say("JARVIS is installed.")
    if "--no-launch" not in sys.argv:
        say("Starting him now. Look for the ring near the clock, then hold F5 and speak.")
        subprocess.Popen([str(RUNTIME / "pythonw.exe"), "-m", "jarvis"], cwd=HOME, creationflags=0x00000008, close_fds=True)
    return 0 if healthy else 2


if __name__ == "__main__":
    try:
        code = main()
    except SystemExit as e:
        if e.code not in (0, None):
            say(str(e.code))
        code = 0 if e.code in (0, None) else 1
    except Exception as e:                                                       # keep the reason on screen
        import traceback
        traceback.print_exc()
        code = 1
    (HOME / "data").mkdir(exist_ok=True)
    (HOME / "data" / "install.txt").write_text(f"exit code {code}, {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
    if "--studio" in sys.argv or "--wake" in sys.argv:
        input("\nPress Enter to close this window.")
    sys.exit(code)
