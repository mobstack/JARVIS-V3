"""Tests every part of JARVIS on this PC and explains what is wrong, if anything.

    runtime\\python.exe -m jarvis --check            also listens to you for three seconds
    runtime\\python.exe -m jarvis --check --silent   no sound, no microphone
"""
from __future__ import annotations

import os
import platform
import re
import sys
import time

from . import keys, paths
from .config import Config


class Report:
    def __init__(self):
        self.lines, self.bad = [], 0

    def __call__(self, ok, name, detail=""):
        mark = {True: "ok  ", False: "FAIL", None: "note"}[ok]
        self.bad += ok is False
        line = f"  {mark}  {name:<20} {detail}"
        self.lines.append(line)
        print(line, flush=True)


def _cpu() -> str:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return re.sub(r"\s+", " ", winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
    except OSError:
        return platform.processor()


def run() -> int:
    from .win import actions, api, audio, capture
    from .win.gdip import Canvas
    from .worker.client import Helper, HelperError
    if sys.stdout:
        sys.stdout.reconfigure(errors="replace")                       # a console that lacks a letter must not look like a broken part
    silent, r = "--silent" in sys.argv, Report()
    c = Config(paths.DATA / "settings.json")
    print("\n  JARVIS self-test\n")
    st = actions.status()
    r(None, "PC", f"{platform.system()} {platform.version()}, {_cpu()}, {os.cpu_count()} threads, memory {st['memory']}")

    # talk key
    other = api.FindWindowW("JarvisHost", None)
    if api.FindWindowW("JarvisCore", None):
        r(False, "Talk key", "your earlier JARVIS (jarvis_core.exe) is running and catches F5 before anyone else can. Exit it first.")
    elif other:
        r(None, "Talk key", "JARVIS is running and holds it")
    else:
        from .win.host import Host
        from .win.hotkey import PushToTalk, pretty
        ptt = PushToTalk(Host(), lambda: None, lambda h: None)
        failed = ptt.bind(c["keys.talk"], c["keys.alternative"])
        r(not failed, "Talk key", pretty(c["keys.talk"]) + (" is free" if not failed else f": {failed}"))
        ptt.unbind()

    # screen
    try:
        for m in capture.monitors():
            t = time.perf_counter()
            with capture.Frame(m) as f:
                t1 = time.perf_counter()
                data, w, h = f.jpeg()
            r(True, "Screen", f"{m.label}, scale {m.scale:.0%}: captured in {1000 * (t1 - t):.0f} ms, {len(data) // 1024} KB picture ({w} x {h}) in {1000 * (time.perf_counter() - t1):.0f} ms")
    except OSError as e:
        r(False, "Screen", str(e))

    helper = Helper(paths.MODELS)
    try:
        t = time.perf_counter()
        phrase = "Good evening, sir. The quick brown fox jumps over the lazy dog."
        got = []
        import threading
        done = threading.Event()
        for kind in ["swift"] + (["studio"] if (paths.MODELS / "voice-studio" / "jarvis-voice.bin").exists() else []):
            done.clear()
            helper.warm("voice", kind)
            helper.speak("Warming up.", kind, 1.0, 1, lambda reply: None)
            t = time.perf_counter()
            helper.speak(phrase, kind, 1.0, 1, lambda reply: (got.append(reply), done.set()))
            if not done.wait(90) or got[-1].error:
                raise HelperError(got[-1].error if got else "no answer")
            pcm, rate = got[-1].data, got[-1].header["rate"]
            seconds = len(pcm) / 2 / rate
            r(True, f"Voice ({kind})", f"{seconds:.1f} s of speech made in {got[-1].header['ms'] / 1000:.2f} s ({seconds / max(0.001, got[-1].header['ms'] / 1000):.0f} times real time)")
        import array
        a = array.array("h")                                          # hear our own voice: 22 or 24 kHz to 16 kHz by picking the nearest sample
        a.frombytes(got[0].data)
        k = got[0].header["rate"] / audio.MIC_RATE
        pcm16 = array.array("h", (a[int(i * k)] for i in range(int(len(a) / k)))).tobytes()
        helper.transcribe(pcm16, audio.MIC_RATE)
        h = helper.transcribe(pcm16, audio.MIC_RATE)
        same = re.sub(r"[^a-z ]", "", h["text"].lower()) == re.sub(r"[^a-z ]", "", phrase.lower())
        r(same, "Hearing", f"4 s of speech understood in {h['ms']} ms: \"{h['text']}\"")
    except (HelperError, OSError, IndexError) as e:
        r(False, "Speech", str(e))

    # text recognition, on a picture we draw ourselves
    try:
        cv = Canvas(900, 160, alpha=False)
        cv.clear(0xFFFFFFFF)
        cv.text("ModuleNotFoundError: No module named requests", 20, 20, 860, 40, 0xFF202020, 26)
        cv.text("Install it with pip and run the script again", 20, 80, 860, 40, 0xFF202020, 26)
        raw = cv.pixels()
        cv.close()
        t = time.perf_counter()
        lines = helper.ocr(raw, 900, 160)
        text = " ".join(lines)
        r("requests" in text and "script again" in text, "Reading text", f"{1000 * (time.perf_counter() - t):.0f} ms: \"{text}\"")
    except (HelperError, OSError) as e:
        r(False, "Reading text", str(e))

    # a PDF of one line, written here
    try:
        import tempfile
        body = b"BT /F1 24 Tf 40 80 Td (The invoice is due on Friday) Tj ET"
        parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>", b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 500 160]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
                 b"<</Length %d>>stream\n%s\nendstream" % (len(body), body), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
        with tempfile.TemporaryDirectory(prefix="jarvis-") as d:
            f = paths.Path(d) / "trial.pdf"
            f.write_bytes(b"%PDF-1.4\n" + b"".join(b"%d 0 obj%s endobj\n" % (i, p) for i, p in enumerate(parts, 1)) + b"trailer<</Root 1 0 R/Size 6>>\n%%EOF")
            text = helper.document(str(f))
        r("due on Friday" in text, "Documents", "PDF, Word, Excel and PowerPoint files can be read")
    except (HelperError, OSError) as e:
        r(False, "Documents", str(e))
    try:
        r(None, "Brightness", f"{actions.brightness()} percent")
    except actions.ActionError as e:
        r(None, "Brightness", str(e))

    # chess: a board picture whose answer is known
    try:
        sample = paths.ASSETS / "board_sample.npz"
        if sample.exists():
            import struct, zipfile                                     # noqa: E401  (numpy stays in the helper process)
            with zipfile.ZipFile(sample) as z:
                raw = z.read("bgra.npy")
            head = 10 + struct.unpack("<H", raw[8:10])[0]
            size = int((len(raw) - head) // 4) ** 0.5
            t = time.perf_counter()
            res = helper.chess(raw[head:], int(size), int(size), seconds=1.0)
            r(res["status"] == "ok" and res.get("fen", "").startswith("r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5Q2/PPPP1PPP/RNB1K1NR w") and res["san"] == "Qxf7#", "Chess",
              f"board read in {res.get('read_ms')} ms, Stockfish found {res.get('san')}: {res['spoken']}" if res["status"] == "ok" else res["facts"] if "facts" in res else res["status"])
    except (HelperError, OSError) as e:
        r(False, "Chess", str(e))
    if helper.pid:
        r(None, "Memory", f"speech helper {actions.memory_of(helper.pid)[0] / 2**20:.0f} MB while in use, given back after {c['helper.idle_minutes']} idle minutes if the PC is short of memory; this process {actions.memory_of(os.getpid())[0] / 2**20:.0f} MB")

    # sound devices
    mics = audio.devices(audio.CAPTURE)
    if audio.microphone_blocked():
        r(False, "Microphone", "Windows privacy settings block it: Settings, Privacy, Microphone, allow desktop apps")
    elif not mics:
        r(False, "Microphone", "none found")
    elif silent:
        r(None, "Microphone", ", ".join(n for _, n in mics) + " (not opened)")
    else:
        print("\n  Say something for three seconds...", flush=True)
        rec = audio.Recorder()
        rec.start(c["mic.device"])
        time.sleep(3.2)
        try:
            x = rec.stop()
            text = helper.transcribe(x.pcm, audio.MIC_RATE)["text"] if x.peak > 0.004 else ""
            r(x.peak > 0.001, "Microphone", f"open after {rec.opened_ms:.0f} ms, loudest {x.peak:.0%}, understood: \"{text}\"")
        except (audio.AudioError, HelperError) as e:
            r(False, "Microphone", str(e))
    outs = audio.devices(audio.RENDER)
    try:
        v, muted = audio.system_volume()
        r(bool(outs), "Speakers", f"{', '.join(n for _, n in outs)}; volume {v:.0%}{', MUTED' if muted else ''}")
    except OSError as e:
        r(False if not outs else None, "Speakers", str(e))
    helper.stop()

    # notes: a real round trip, in a folder of its own that is removed again
    from .brain.vault import Vault, open_memory
    try:
        import shutil, tempfile                                        # noqa: E401
        trial = tempfile.mkdtemp(prefix="jarvis-notes-")
        try:
            v = Vault(paths.Path(trial))
            v.add("Žofia likes climbing", "person", "Žofia")
            found = "climbing" in v.recall("what does Zofia like")
            v.delete(v.find("Zofia climbing")[0])
            works = found and "climbing" not in v.recall(note="Žofia")
        finally:
            shutil.rmtree(trial, ignore_errors=True)
        m = open_memory(c["memory.vault"], paths.VAULT, paths.DATA / "memory.txt")
        if isinstance(m, Vault):
            r(works and os.access(m.root, os.W_OK), "Notes", f"{len(m._files())} notes and {len(m.all())} facts in {m.root}")
        else:
            r(None if works else False, "Notes", f"no Obsidian vault at {paths.VAULT}; facts go to memory.txt")
    except (OSError, ValueError, IndexError) as e:
        r(False, "Notes", str(e))

    # the web
    if c["web.enabled"]:
        from .browser import Browser, BrowserError, weather
        web = Browser(paths.ENGINES)
        try:
            if web.available:
                t = time.perf_counter()
                page = web.open("https://example.com")
                r("Example Domain" in page, "Browser", f"Obscura read a page in {time.perf_counter() - t:.1f} s")
                t = time.perf_counter()
                web.search("weather in Prague")
                r(True, "Web search", f"{len(web.results)} results in {time.perf_counter() - t:.1f} s, the first: {web.results[0][0][:60]}")
            else:
                r(None, "Browser", "Obscura is not installed, so web pages cannot be read. Add it as an extension in Claude.")
            r(True, "Weather", weather("Prague", 1).splitlines()[0])
        except (BrowserError, OSError, ValueError, KeyError) as e:
            r(False, "Web", str(e))
        finally:
            web.stop()

    from .jobs import find_claude
    r(True if find_claude() else None, "Bigger jobs", "Claude Code is installed" if find_claude() else "Claude Code is not installed, so programming and installing from source are not possible")

    # calendar, mail, "Hey Jarvis"
    import datetime
    from .accounts import AccountError, Accounts
    a = Accounts(c)
    for there, name, test in ((a.has_calendar, "Calendar", lambda: f"{len(a.agenda(datetime.date.today(), 7))} entries in the next 7 days"), (a.has_mail, "Email", lambda: f"{a.mails(unread=True, count=1)[0]} unread in the last two weeks")):
        if not there:
            r(None, name, "not connected (Settings, Everyday)")
            continue
        try:
            r(True, name, test())
        except (AccountError, OSError, ValueError) as e:
            r(False, name, str(e))
    there = (paths.MODELS / "wake" / "tokens.txt").exists()
    r(False if c["wake.enabled"] and not there else None, "Hey Jarvis", ("on" if c["wake.enabled"] else "off") + (", ready to use" if there else ", not downloaded"))

    # AI
    from .brain import persona
    from .brain.brain import friendly, rehearse, sample_picture
    from .brain.providers import PRESETS, create
    from .brain.tools import SPECS
    name = c["ai.provider"]
    p = PRESETS[name]
    key = keys.load(name)
    if p.needs_key and not key:
        from .brain.net import Link
        t = time.perf_counter()
        try:
            Link(c["ai.base_url"] or p.base_url).handshake()
            r(None, "AI", f"{p.company}'s server answers securely ({1000 * (time.perf_counter() - t):.0f} ms). Still to do: add your API key in Settings, Intelligence.")
        except (OSError, ValueError) as e:
            r(False, "AI", str(friendly(e, p.company)))
    else:
        try:
            t = time.perf_counter()
            service = create(name, c["ai.base_url"], c["ai.model"], key, c["ai.effort"], c["ai.web_search"])
            sees = rehearse(service, persona.build(c["user.name"], c["user.address"], c["ai.web_search"] and PRESETS[name].kind == "anthropic", []), SPECS, sample_picture())
            r(True, "AI", f"{service.model} answered twice in {time.perf_counter() - t:.1f} s; it {'can' if sees else 'can NOT'} see pictures")
        except Exception as e:
            r(False, "AI", str(friendly(e, p.company or "The local model")))

    verdict = "Everything works." if not r.bad else f"{r.bad} problem{'s' if r.bad > 1 else ''} found: see FAIL above."
    print(f"\n  {verdict}\n")
    paths.DATA.mkdir(parents=True, exist_ok=True)
    (paths.DATA / "check.txt").write_text("\n".join([time.strftime("JARVIS self-test, %Y-%m-%d %H:%M"), *r.lines, "", verdict, ""]), "utf-8")
    if "--pause" in sys.argv:
        input("  Press Enter to close.")
    return 1 if r.bad else 0
