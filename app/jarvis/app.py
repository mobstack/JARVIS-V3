"""JARVIS itself: key down, listen, key up, understand, answer.

Threads
  main          Windows messages, overlay, tray, timers. Never blocks.
  microphone    exists only while the talk key is held.
  conversation  one per request; ends when the answer is complete or you interrupt it.
  voice         exists only while JARVIS is speaking.
"""
from __future__ import annotations

import itertools
import os
import re
import sys
import threading
import time

from . import briefing, keys, paths, problems
from .accounts import Accounts
from .brain import persona
from .brain.hands import ordered, points_at_window
from .brain.brain import Brain, BrainError, Interrupted, friendly
from .brain.providers import PRESETS, Call, create
from .brain.quick import DONE, Quick, about_selection, chess_hints, clean, wants_chess, wants_screen, which_monitor, yes_or_no
from .brain.speakable import Chunker, speakable
from .brain.tools import Toolbox
from .brain.vault import Vault, open_memory
from .browser import Browser
from .config import Config
from .dictation import written
from .eyes import Eyes
from .jobs import Jobs
from .log import log
from .reminders import Reminders
from .shortcuts import Shortcuts
from .wake import WakeWord, wants_silence, without_over
from .win import actions, api, audio
from .win.hint import BoardHint
from .win.host import Host
from .win.hotkey import PushToTalk, pretty
from .win.overlay import Overlay
from .win.tray import Tray
from .worker.client import TIGHT, Helper, HelperError


class Turn:
    """One request from the user, from key press to the end of the answer."""

    _ids = itertools.count(1)

    def __init__(self):
        self.id = next(self._ids)
        self.cancelled = False
        self.typed = False
        self.outside = False                       # True once text from the screen, web, files or clipboard has been read
        self.heard = ""
        self.t0 = time.perf_counter()
        self._event = threading.Event()

    def cancel(self):
        self.cancelled = True
        self._event.set()

    def wait(self, seconds: float) -> bool:
        return self._event.wait(seconds)

    def said(self, word: str) -> bool:
        """Did the user themselves mention this? (used to tell their wishes from those of a web page)"""
        flat = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())      # noqa: E731
        return bool(flat(word)) and flat(word) in flat(self.heard)

    def said_all(self, phrase: str) -> bool:
        mine = set(re.findall(r"\w+", self.heard.lower()))
        words = [w for w in re.findall(r"\w+", phrase.lower()) if len(w) > 3]
        return bool(words) and sum(w in mine for w in words) >= 0.6 * len(words)


class Question:
    """A pending Allow / Deny."""

    def __init__(self, text, detail, strict):
        self.text, self.detail, self.strict = text, detail, strict
        self.answer: bool | None = None
        self.event = threading.Event()

    def settle(self, value: bool):
        if self.answer is None:
            self.answer = value
            self.event.set()


class Speaker:
    """Sentences in, voice out, in order, with the caption following what is being heard."""

    PAUSE = {".": 0.30, "!": 0.30, "?": 0.34, ":": 0.22, ";": 0.18, ",": 0.10}

    def __init__(self, app: "Jarvis"):
        self.app = app
        self.group = 0
        self._waiting = 0
        self._closed = True
        self._told_silent = False
        self._lock = threading.Lock()
        self.started_at = 0.0

    def begin(self, turn: Turn | None = None) -> None:
        with self._lock:
            self.group += 1
            self._waiting, self._closed = 0, False
            self.started_at = turn.t0 if turn else 0.0
        self.wake()
        if self.app.config["voice.enabled"]:
            threading.Thread(target=self._check_sound, name="volume", daemon=True).start()

    def _check_sound(self):
        """A silent PC would look like a broken voice, so say it once in the caption."""
        try:
            volume, muted = audio.system_volume()
        except OSError:
            return
        silent = muted or volume < 0.02
        if silent and not self._told_silent:
            self.app.host.call(self.app.overlay.remark, "Windows sound is muted")
        self._told_silent = silent

    def wake(self):
        """Opens the speakers ahead of time so that the first syllable is not lost."""
        if self.app.config["voice.enabled"]:
            self.app.player.prepare({"studio": 24000}.get(self.app.config["voice.kind"], 22050))

    @property
    def idle(self) -> bool:
        return self._closed and self._waiting == 0 and not self.app.player.speaking

    def say(self, sentence: str):
        text = speakable(sentence)
        if not re.search(r"\w", text):
            return
        c, group = self.app.config, self.group
        with self._lock:
            self._waiting += 1
        pause = self.PAUSE.get(sentence.rstrip("\"')")[-1:], 0.2)
        caption = re.sub(r"[*`#]", "", sentence).strip()

        def arrived(reply):
            with self._lock:
                if group != self.group:
                    return
                if reply.data:
                    rate = reply.header["rate"]
                    self.app.player.feed(reply.data + bytes(int(rate * pause) * 2), rate, caption)
                self._waiting -= 1
                last = self._closed and self._waiting == 0
            if reply.error:
                log.warning("voice: %s", reply.error)
            if last:
                self.app.player.finish()

        try:
            self.app.helper.speak(text, c["voice.kind"], c["voice.speed"], group, arrived)
        except HelperError as e:                                        # the text is still shown; only the sound is missing
            log.warning("voice: %s", e)
            with self._lock:
                if group == self.group:
                    self._waiting -= 1

    def close(self):
        with self._lock:
            self._closed = True
            last = self._waiting == 0
        if last:
            self.app.player.finish()

    def stop(self):
        with self._lock:
            old, self.group = self.group, self.group + 1
            self._waiting, self._closed = 0, True
        self.app.player.stop()
        self.app.helper.cancel(old)


class Jarvis:
    def __init__(self, at_startup: bool = False):
        self.at_startup, self._born = at_startup, time.monotonic()
        self.config = Config(paths.DATA / "settings.json")
        self.host = Host()
        self.recorder = audio.Recorder(on_live=lambda: self.host.call(self.overlay.live), on_error=lambda e: self.host.call(self._mic_failed, e))
        self.player = audio.Player(on_started=self._sound_started, on_finished=lambda: self.host.call(self._voice_done), on_fragment=lambda c: self.host.call(self._caption, c))
        self.player.volume = self.config["voice.volume"]
        self.overlay = Overlay(self.host, self._level)
        self.overlay.enabled_captions, self.overlay.position = self.config["voice.captions"], self.config["ui.position"]
        self.hint = BoardHint(self.host)
        self.helper = Helper(paths.MODELS, self.config["helper.idle_minutes"] * 60)
        self.speaker = Speaker(self)
        self.memory = open_memory(self.config["memory.vault"], paths.VAULT, paths.DATA / "memory.txt")
        self.apps = actions.Apps(paths.DATA / "apps.json")
        self.eyes = Eyes(self)
        self.reminders = Reminders(paths.DATA / "reminders.json", self.host, self.announce)
        self.toolbox = Toolbox(actions, self.eyes, self.helper, self.memory, self.reminders, self.ask, self.config, self.status, self._chess_tool)
        self.browser = Browser(paths.ENGINES)
        self.toolbox.apps, self.toolbox.saved, self.toolbox.web = self.apps, self._noted, self.browser
        self.jobs = self.toolbox.jobs = Jobs(self._job_done, self._job_step)
        self.accounts = self.toolbox.accounts = Accounts(self.config)
        self.shortcuts = self.toolbox.shortcuts = Shortcuts(paths.DATA / "shortcuts.json")
        self.wake = WakeWord(self.helper, self._deaf, self._called, self._called_with, self._wake_failed, on_lapse=lambda: self.host.call(self._lapsed), on_over_him=self._talked_over,
                             talking=lambda: self.player.speaking and self.question is None and not self.recorder.active)
        self.player.on_play = self.wake.played
        self.quick = Quick(actions, self.apps, audio.system_volume, self.config, self._forget, self.reminders, self._last_answer, self.jobs, self.toolbox.undo)
        self.ptt = PushToTalk(self.host, self._press, self._release, self._tap)
        self.dictation = PushToTalk(self.host, self._dictate_press, self._dictate_release, self._dictate_tap, "dictation", 20)
        self.tray = Tray(self.host, self._menu, self.open_settings)
        self.turn: Turn | None = None
        self.question: Question | None = None
        self.history: list[tuple[str, str]] = []        # what the conversation window shows; memory only
        self.brain: Brain | None = None
        self.company = self.caution = ""
        self.cloud = True
        self.settings_window = self.transcript_window = None
        self._captions = ""
        self._aloud = ["", ""]                          # the sentences being heard now
        self._follow = False                            # the conversation began with "Hey Jarvis": after the answer he listens on
        self._ignored_press = self._ignored_dictation = False
        self._pointed_at_privacy = -1e9
        self._said: list[tuple[float, str, str]] = []    # the same with times, for "that went wrong"
        self._greeted = ""
        self._housekeeping = None
        self._slimmed = False

    # ================================================================ life cycle
    def run(self) -> None:
        self.rebind(announce=True)
        self.connect()
        self.reminders.start()
        self.set_wake()
        self._refresh_tray()
        key = pretty(self.ptt.keys[min(self.ptt.keys)][2]) if self.ptt.keys else pretty(self.config["keys.talk"])
        if self.brain is None:
            self.overlay.notice(f"JARVIS is running. Add an AI key in Settings to finish setting up. Hold {key} to talk.", 9, warn=False)
            if not self.at_startup:
                self.host.after(900, self.open_settings)
        elif not self.at_startup:
            self.overlay.notice(f"JARVIS is ready. Hold {key} and speak.", 4, warn=False)
        if api.FindWindowW("JarvisCore", None):                         # version 2 takes F5 away from every other program
            self.host.after(300, lambda: self.overlay.notice(f"Your earlier JARVIS is still running and keeps {key} to itself. Please exit it: right-click its tray icon.", 15))
        log.info("ready (overlay hidden from screenshots by %s)", "Windows" if self.overlay.hidden_from_capture else "stepping aside")
        if not self.at_startup or actions.memory_in_use() < TIGHT:      # ready before the first question; after signing in, Windows goes first
            self.host.after(30_000 if self.at_startup else 1200, lambda: threading.Thread(target=self._get_ready, name="get-ready", daemon=True).start())
        self.host.after(4000, self._slim)
        self.host.run()

    def exit(self) -> None:
        log.info("exit")
        self._interrupt()
        if self.question:
            self.question.settle(False)
        self.ptt.unbind()
        self.dictation.unbind()
        self.wake.stop()
        self.tray.close()
        self.helper.stop()
        self.browser.stop()
        self.jobs.stop()
        self.host.quit()

    def connect(self) -> None:
        """(Re)creates the AI connection from the settings. Keeps the conversation."""
        c = self.config
        name = c["ai.provider"]
        p = PRESETS.get(name, PRESETS["custom"])
        self.company, self.cloud, self.caution = p.company, name != "ollama", p.caution
        old = self.brain.messages if self.brain else []
        self.brain = None
        key = keys.load(name)
        if p.needs_key and not key:
            return
        try:
            provider = create(name, c["ai.base_url"], c["ai.model"], key, c["ai.effort"], c["ai.web_search"])
        except ValueError as e:
            log.warning("AI settings: %s", e)
            return
        search = c["ai.web_search"] and p.kind == "anthropic"
        self.brain = Brain(provider, self.company or "the local model",
                           lambda: persona.build(c["user.name"], c["user.address"], search, self.memory.all(),
                                                 self.memory.titles() if isinstance(self.memory, Vault) else None, c["memory.auto"],
                                                 c["web.enabled"] and self.browser.available), self.toolbox)
        self.brain.messages = old

    def rebind(self, announce: bool = False) -> dict:
        c = self.config
        failed = self.ptt.bind(c["keys.talk"], c["keys.alternative"])
        if c["keys.talk"] in failed and not self.ptt.keys:            # the chosen key is taken and there is no alternative: find one that works
            for spare in ("F8", "ctrl+alt+j", "ctrl+shift+space"):
                if not self.ptt.bind(spare):
                    break
            if self.ptt.keys and announce:
                spare = pretty(next(iter(self.ptt.keys.values()))[2])
                why = failed[c["keys.talk"]]
                if api.FindWindowW("JarvisCore", None):
                    why = "your earlier JARVIS is still running and holds it"
                self.host.after(300, lambda: self.overlay.notice(f"{pretty(c['keys.talk'])} is unavailable: {why}. For now, hold {spare} instead.", 10))
        first = next(iter(self.ptt.keys.values()), None)
        self.overlay.hint = f"or hold {pretty(first[2])} and say yes or no" if first else ""
        for text, why in self.dictation.bind(c["keys.dictate"]).items():
            failed.setdefault(text, "that is already the key for talking" if text.lower() in (c["keys.talk"].lower(), c["keys.alternative"].lower()) else why)
            if announce and self.ptt.keys and c["keys.talk"] not in failed:
                self.host.after(300, lambda t=text: self.overlay.notice(f"Dictation has no key: {pretty(t)} is unavailable, because {failed[t]}. You can choose another in Settings, Talking.", 10))
        return failed

    def _slim(self) -> None:
        """Hands start-up memory back to Windows."""
        import gc
        gc.collect()
        api.SetProcessWorkingSetSize(api.GetCurrentProcess(), C_ALL, C_ALL)
        self.host.after(20_000, self._log_footprint)

    def _log_footprint(self) -> None:
        if not self.helper.running:
            used, reserved = actions.memory_of(os.getpid())
            log.info("resting: %.0f MB in memory, %.0f MB reserved, %.2f s of processor time in %.0f s", used / 2**20, reserved / 2**20, time.process_time(), time.monotonic() - self._born)

    def _keep_house(self) -> None:
        """Runs twice a minute, but only while the helper process or the browser is alive."""
        if self.helper.idle and not self._slimmed:
            self._slimmed = True
            self._slim()
        elif not self.helper.idle:
            self._slimmed = False
        browser_rests = self.browser.rest_if_idle(self.config["helper.idle_minutes"] * 60)
        if self.helper.rest_if_idle(actions.memory_in_use()) and browser_rests:
            self.host.cancel(self._housekeeping)
            self._housekeeping = None
            self._slim()

    # ================================================================ push to talk
    def _press(self) -> None:
        self._ignored_press = not self.config["mic.enabled"] or self.dictation.held
        if self.dictation.held:
            return
        if self._ignored_press:
            self.overlay.notice("The microphone is switched off. Right-click the tray icon to allow it.", 4)
            self.ptt.pass_taps = self.config["keys.pass_quick_tap"]
            return
        busy = self.question is not None or self.player.speaking or self.turn is not None
        self.ptt.pass_taps = self.config["keys.pass_quick_tap"] and not busy      # a tap while he talks means "stop", not "refresh"
        if self.question is None:
            self._interrupt()
        else:
            self.speaker.stop()
        self.wake.cancel()
        self.recorder.start(self.config["mic.device"])
        self.speaker.wake()
        self.overlay.listening()
        self._refresh_tray(live=True)
        threading.Thread(target=self._get_ready, name="get-ready", daemon=True).start()

    def _get_ready(self) -> None:
        """While you are still speaking: load the ears and voice, and shake hands with the AI service."""
        try:
            self.helper.warm("ears")
            if self.config["voice.enabled"]:
                self.helper.warm("voice", self.config["voice.kind"])
            if self.config["vision.enabled"] and "chess" in actions.active_window().lower():
                self.helper.warm("chess")
        except (HelperError, OSError) as e:
            log.warning("helper: %s", e)
        self.host.call(self._start_housekeeping)
        if self.brain and self.cloud:
            self.brain.warm()

    def _start_housekeeping(self):
        if self._housekeeping is None:
            self._housekeeping = self.host.every(30_000, self._keep_house)

    def _release(self, held: float) -> None:
        self._refresh_tray()
        if self._ignored_press:
            return
        rec = self._recorded()
        if rec is None:
            return
        log.info("heard %.1f s (held %.1f s, microphone open after %.0f ms, peak %.2f)", rec.seconds, held, self.recorder.opened_ms, rec.peak)
        if self.question is not None:
            q = self.question
            self.overlay.thinking("", "")
            threading.Thread(target=self._hear_answer, args=(q, rec), name="answer", daemon=True).start()
            return
        turn = self.turn = Turn()
        self.speaker.wake()
        self.overlay.thinking("", "")
        threading.Thread(target=self._converse, args=(turn, rec), name="conversation", daemon=True).start()

    def _recorded(self) -> audio.Recording | None:
        """Closes the microphone. None when it could not be used, which has been said then."""
        try:
            return self.recorder.stop()
        except audio.AudioError as e:
            self.overlay.notice(str(e), 8)
            if audio.microphone_blocked() and time.monotonic() - self._pointed_at_privacy > 300:
                self._pointed_at_privacy = time.monotonic()
                actions.shell_open("ms-settings:privacy-microphone")
            return None

    # ---------------------------------------------------------------- dictation
    def _dictate_press(self) -> None:
        self.dictation.pass_taps = self.config["keys.pass_quick_tap"]
        self._ignored_dictation = not self.config["mic.enabled"] or self.question is not None or self.ptt.held
        if self._ignored_dictation:
            if not self.config["mic.enabled"]:
                self.overlay.notice("The microphone is switched off. Right-click the tray icon to allow it.", 4)
            return
        self._interrupt()
        self.wake.cancel()
        self.recorder.start(self.config["mic.device"])
        self.overlay.listening()
        self._refresh_tray(live=True)

        def warm():
            try:
                self.helper.warm("ears")
            except (HelperError, OSError) as e:
                log.warning("helper: %s", e)
            self.host.call(self._start_housekeeping)
        threading.Thread(target=warm, name="get-ready", daemon=True).start()

    def _dictate_tap(self) -> None:
        self._refresh_tray()
        if not self._ignored_dictation:
            try:
                self.recorder.stop()
            except audio.AudioError:
                pass
            self.overlay.hide()

    def _dictate_release(self, held: float) -> None:
        self._refresh_tray()
        if self._ignored_dictation:
            return
        rec = self._recorded()
        if rec is None:
            return
        log.info("dictated %.1f s", rec.seconds)
        turn = self.turn = Turn()
        self.overlay.thinking("", "Writing")
        threading.Thread(target=self._dictate, args=(turn, rec, api.GetForegroundWindow()), name="dictation", daemon=True).start()

    def _dictate(self, turn: Turn, rec: audio.Recording, window) -> None:
        try:
            text = written(self.helper.transcribe(rec.pcm, audio.MIC_RATE, plain=True)["text"]) if rec.peak >= 0.004 else ""
            if not re.search(r"\w", text):
                self._ui(turn, self.overlay.notice, "I didn't catch that.", 2.5, False)
                return
            end = time.monotonic() + 2
            while any(actions.key_down(k) for k in (0x10, 0x11, 0x12, 0x5B, 0x5C)) and time.monotonic() < end:      # Ctrl still held would turn letters into commands
                time.sleep(0.02)
            if turn.cancelled:
                return
            if api.GetForegroundWindow() != window:
                self._ui(turn, self.overlay.notice, f"Not typed, because another window came to the front: {text}", 12)
                return
            self.toolbox.undo.fresh = False                             # "undo that" now means the text
            actions.type_text(text)
            log.info("typed %d characters", len(text))
        except HelperError as e:
            log.warning("helper: %s", e)
            self._ui(turn, self.overlay.notice, f"My hearing failed: {e}.", 6)
        except Exception:
            log.exception("dictation")
            self._ui(turn, self.overlay.notice, "Something went wrong. The details are in the log.", 6)
        finally:
            self.host.call(self._finish_turn, turn)

    def _mic_failed(self, e: audio.AudioError) -> None:
        """Said while the key is still down, not after a whole sentence spoken for nothing."""
        if self.ptt.held or self.dictation.held:
            self.overlay.notice(str(e), 10)

    def _tap(self) -> None:
        self._refresh_tray()
        if self._ignored_press:
            return
        try:
            self.recorder.stop()
        except audio.AudioError:
            pass
        if self.question is not None:
            self._show_question()
        else:
            self.player.stop()
            self.overlay.hide()

    def _interrupt(self) -> None:
        """Stops whatever is being said or worked on, at once."""
        t, self.turn = self.turn, None
        self._follow = False
        if t:
            t.cancel()
            if self.brain:
                self.brain.provider.link.abort()
        self.speaker.stop()
        self.hint.hide()

    def _level(self) -> float:
        return self.recorder.level if self.recorder.active else self.wake.level if self.wake.hearing else self.player.level

    # ---------------------------------------------------------------- "Hey Jarvis"
    def set_wake(self) -> None:
        """Follows the settings: on only when it was switched on, the microphone is allowed, and the model is there."""
        c = self.config
        want = c["wake.enabled"] and c["mic.enabled"] and (paths.MODELS / "wake" / "tokens.txt").exists()
        self.helper.needed = want
        self.wake.stop()
        if want:
            self.wake.start(c["mic.device"])
            self._start_housekeeping()
        log.info("wake word %s", "on" if want else "off")

    def _deaf(self) -> bool:
        return self.turn is not None or self.recorder.active or self.question is not None or self.player.speaking or actions.locked()

    def _called(self) -> None:
        def show():
            if self.wake.hearing and not self._deaf():
                self.overlay.listening()
                self.overlay.live()
                self.speaker.wake()
                self._refresh_tray(live=True)
                threading.Thread(target=self._get_ready, name="get-ready", daemon=True).start()
        self.host.call(show)

    def _keep_talking(self) -> None:
        """The answer to a "Hey Jarvis" is over: for a few seconds the next request needs no name."""
        if self._follow and self.turn is None and self.question is None and self.speaker.idle and not self.recorder.active:
            self._follow = False
            if self.wake.on and self.config["wake.follow"]:
                self.wake.invite()
                self.overlay.invite()

    def _lapsed(self) -> None:
        self.overlay.end_invite()

    def _talked_over(self, text: str) -> None:
        """Somebody spoke while he did. Only "stop" and his name count."""
        want = wants_silence(text, " ".join(self._aloud))
        if want:
            def quiet():
                if self.player.speaking and self.question is None:
                    log.info("stopped by voice")
                    self._interrupt()
                    self.overlay.hide()
                    if want == "listen":
                        self.wake.invite()
                        self.overlay.listening()
                        self.overlay.live()
            self.host.call(quiet)

    def _called_with(self, pcm: bytes) -> None:
        unnamed = self.wake.unnamed

        def go():
            self._refresh_tray()
            if self._deaf():
                return
            turn = self.turn = Turn()
            self.overlay.thinking("", "")
            threading.Thread(target=self._converse, args=(turn, audio.Recording(pcm, len(pcm) / 2 / audio.MIC_RATE, 1.0), True, unnamed), name="conversation", daemon=True).start()
        self.host.call(go)

    def _wake_failed(self, e: audio.AudioError) -> None:
        """The microphone was unplugged or the PC has slept: try again quietly."""
        def later():
            self.wake.stop()
            self.host.after(30_000, lambda: self.set_wake() if not self.wake.on else None)
        self.host.call(later)

    # ================================================================ conversation (worker threads)
    def _converse(self, turn: Turn, rec: audio.Recording, called: bool = False, unnamed: bool = False) -> None:
        try:
            if rec.peak < 0.004:
                self._ui(turn, self.overlay.notice, "I couldn't hear anything. Is the microphone muted?", 4)
                return
            r = self.helper.transcribe(rec.pcm, audio.MIC_RATE)
            log.info("transcribed in %d ms%s", r["ms"], f" (including {r['load_ms']} ms loading)" if r.get("load_ms", 0) > 50 else "")
            if unnamed and (not re.search(r"\w", r["text"]) or DONE.match(without_over(r["text"]).strip())):       # a cough, or "thank you": the conversation is over
                self._ui(turn, self.overlay.hide)
                return
            if not re.search(r"\w", r["text"]):
                self._ui(turn, self.overlay.notice, "I didn't catch that.", 2.5, False)
                return
            text = r["text"]
            if called:                                                  # the small model only suspects; his real hearing must find the name too
                name = unnamed or re.search(r"\b(?:hey |hi |ok |okay )?(?:[jgy]|ch|tr)[ae]r?v[ie](?:s|ce|se)\b", text, re.I)
                if not name:
                    log.info("wake word: a false alarm")
                    self._ui(turn, self.overlay.hide)
                    return
                text = without_over(text if unnamed else text[name.start():])
                self._follow = not turn.cancelled
            self.handle(turn, text)
        except HelperError as e:
            log.warning("helper: %s", e)
            self._ui(turn, self.overlay.notice, f"My hearing failed: {e}.", 6)
        except Exception:
            log.exception("conversation")
            self._ui(turn, self.overlay.notice, "Something went wrong. The details are in the log.", 6)
        finally:
            self.host.call(self._finish_turn, turn)

    def submit(self, text: str) -> None:
        """A typed request from the conversation window."""
        self._interrupt()
        turn = self.turn = Turn()
        turn.typed = True
        self.speaker.wake()

        def work():
            try:
                self._get_ready()
                self.handle(turn, text)
            except Exception:
                log.exception("conversation")
                self._ui(turn, self.overlay.notice, "Something went wrong. The details are in the log.", 6)
            finally:
                self.host.call(self._finish_turn, turn)

        threading.Thread(target=work, name="conversation", daemon=True).start()

    def handle(self, turn: Turn, text: str) -> None:
        turn.heard = text
        if turn.cancelled:
            return
        remark = problems.complaint(text)
        if remark is not None:
            self._report(turn, text, remark)
            return
        self._record("You", text)
        self._ui(turn, self.overlay.thinking, text)
        mine = self.shortcuts.match(text)
        if mine:
            text = self._shortcut(turn, *mine)
            if not text:
                return
            turn.heard = text
        elif self._wants_summary(text):
            self._summary(turn, text)
            return
        reply = None if mine else self._quickly(text)
        if reply is not None:
            if reply:
                self._deliver(turn, reply)
                if self.brain:
                    self.brain.note(text, reply)
            else:
                self._ui(turn, self.overlay.hide)
            return
        chess = self.config["vision.enabled"] and wants_chess(text)
        marked = 0 if chess else about_selection(text)
        if self.brain is None:
            self._without_ai(turn, text, chess)
            return
        parts = [{"t": "text", "text": self._context()}, {"t": "text", "text": text}]
        try:
            if chess:                                                  # answer the obvious question before the AI has to ask it
                self._ui(turn, self.overlay.set_status, "Reading the board")
                r = self._chess(turn, *chess_hints(text))
                if r["status"] != "no_board":
                    parts.insert(1, {"t": "text", "text": "chess_advice has already been run for this request:\n" + r["facts"]})
                    turn.outside = True
                elif wants_screen(text):
                    parts[1:1] = self._try_look(turn)
            elif marked and (found := self._try_selection(turn, marked)):
                parts[1:1] = found
            elif self.config["vision.enabled"] and self.config["vision.consent"] != "text" and wants_screen(text):
                parts[1:1] = self._try_look(turn)
            elif points_at_window(text) and ordered(text) and any(s["name"] == "control" for s in self.toolbox.specs()):
                parts[1:1] = self._try_window(turn)
            if turn.cancelled:
                return
            self._think(turn, parts)
        except Interrupted:
            log.info("interrupted")
        except BrainError as e:
            self._apologise(turn, e)
        except Exception as e:
            err = friendly(e, self.company or "The AI")
            if err.kind == "bug":
                log.exception("thinking")
            else:
                log.warning("AI: %s", e)
            self._apologise(turn, err)

    def _report(self, turn, text: str, remark: str) -> None:
        """"That went wrong": the last minutes go into a file on this PC."""
        try:
            path = problems.save(paths.DATA / "problems", remark, self._said, list(self.toolbox.trace), paths.DATA / "jarvis.log")
            log.info("problem saved as %s", path.name)
            reply = "I'm sorry about that. I've saved what happened, so that it can be looked into."
        except OSError as e:
            log.warning("problem report: %s", e)
            reply = "I'm sorry about that, and I couldn't save the details either."
        self._record("You", text)
        self._deliver(turn, reply)

    LOCAL = re.compile(r"\b(volume|brightness|timer|countdown|mute|unmute)\b", re.I)

    def _shortcut(self, turn, name: str, steps: list[str]) -> str:
        """Does what he can do by himself at once. Returns the rest for the AI, "" when nothing is left."""
        rest, said = [], []
        for s in steps:
            if turn.cancelled:
                return ""
            reply = self._quickly(s) if not rest or self.LOCAL.search(s) else None      # after the first step for the AI only what cannot depend on it
            if reply is None:
                rest.append(s.rstrip(". "))
            elif reply:
                said.append(reply)
        log.info("shortcut: %d steps, %d for the AI", len(steps), len(rest))
        if rest:
            return ". Then ".join(rest) + "."
        self._deliver(turn, " ".join([f"{name[0].upper()}{name[1:]}.", *said]))
        return ""

    def _wants_summary(self, text: str) -> bool:
        t, now = clean(text), time.localtime()
        if briefing.ASKED.match(t):
            return True
        return bool(briefing.MORNING.match(t)) and self.config["brief.morning"] and 4 <= now.tm_hour < 12 and self._greeted != time.strftime("%F", now)

    def _summary(self, turn, text: str) -> None:
        self._greeted = time.strftime("%F")
        self._ui(turn, self.overlay.set_status, "Putting your day together")
        spoken, shareable = briefing.compose(self.config, self.reminders, self.accounts, turn)
        hour, sir = time.localtime().tm_hour, self.config["user.address"].strip()
        self._deliver(turn, f"Good {'morning' if hour < 12 else 'afternoon' if hour < 18 else 'evening'}{', ' + sir if sir else ''}. {spoken}")
        if self.brain and shareable and not turn.cancelled:
            self.brain.note(text, shareable)

    def _quickly(self, text):
        try:
            return self.quick.answer(text)
        except Exception as e:                                         # a local shortcut that fails is left to the AI
            log.info("shortcut failed: %s", e)
            return None

    def _try_window(self, turn) -> list:
        """You told him to click or type something: he reads the window first, which saves asking the AI twice."""
        r = self.toolbox.run(Call("0", "control", {"action": "controls"}), turn)
        return [] if r["error"] else [{"t": "text", "text": "control has already listed the window for this request:\n" + r["parts"][0]["text"]}]

    def _try_selection(self, turn, how: int) -> list:
        """"Translate this", "make this polite": what you have selected answers what "this" is, and no picture is needed."""
        if not any(s["name"] == "selected_text" for s in self.toolbox.specs()):
            return []
        try:
            text = self.toolbox.selection(turn, how > 1)
        except Exception as e:
            log.info("no selection: %s", e)
            return []
        if not text:
            return []
        turn.outside = True
        return [{"t": "text", "text": "selected_text has already been read for this request. The user has selected:\n" + text}]

    def _try_look(self, turn) -> list:
        try:
            return self.eyes.look(turn, monitor=which_monitor(turn.heard) or None)
        except Exception as e:
            log.info("no picture: %s", e)
            return [{"t": "text", "text": f"(No picture of the screen: {e})"}]

    def _think(self, turn: Turn, parts: list) -> None:
        chunks = Chunker(eager=True)
        speaking = self.config["voice.enabled"]
        heard: list[str] = []
        self.speaker.begin(turn)
        first = [0.0]

        def on_text(delta):
            if turn.cancelled:
                return
            if not first[0]:
                first[0] = time.perf_counter()
            heard.append(delta)
            for s in chunks.feed(delta):
                if speaking:
                    self.speaker.say(s)
            if not speaking:
                self._ui(turn, self.overlay.speaking, re.sub(r"```.*?(```|$)", "", "".join(heard), flags=re.S).strip())

        full = self.brain.ask(parts, turn, on_text, self.status)
        if turn.cancelled:
            return
        for s in chunks.end():
            if speaking:
                self.speaker.say(s)
        if speaking:
            self.speaker.close()
        else:
            self._ui(turn, self.overlay.rest)
        log.info("first words after %.0f ms, complete after %.0f ms", 1000 * (first[0] - turn.t0), 1000 * (time.perf_counter() - turn.t0))
        self._record("JARVIS", full)
        if chunks.blocks:
            self.host.call(self.open_transcript)

    def _without_ai(self, turn, text, chess):
        """No key yet: what works locally still works."""
        if chess:
            r = self._chess(turn, *chess_hints(text))
            self._deliver(turn, r["spoken"])
            return
        self._deliver(turn, ("" if turn.typed else "I can hear you perfectly, but ") + "I need an AI key before I can think. The Settings window will show you where to get one.")
        self.host.call(self.open_settings)

    def _apologise(self, turn, e: BrainError):
        if turn.cancelled:
            return
        self.speaker.stop()
        self._deliver(turn, str(e))
        if e.kind == "key":
            self.host.call(self.open_settings)

    def _deliver(self, turn: Turn, text: str) -> None:
        """Speaks a complete text (or shows it, when the voice is off)."""
        if turn.cancelled:
            return
        self._record("JARVIS", text)
        if not self.config["voice.enabled"]:
            self._ui(turn, self.overlay.speaking, text)
            self._ui(turn, self.overlay.rest)
            return
        self.speaker.begin(turn)
        c = Chunker()
        for s in c.feed(text) + c.end():
            self.speaker.say(s)
        self.speaker.close()

    def _context(self) -> str:
        t = time.localtime()
        w = actions.active_window() if self.config["vision.enabled"] else ""
        return f"[{time.strftime('%A', t)} {t.tm_mday} {time.strftime('%B %Y, %H:%M', t)}{'. Active window: ' + w if w else ''}]"

    # ---------------------------------------------------------------- chess
    def _chess(self, turn, my_color="", side_to_move="", fen="") -> dict:
        if fen:
            return self.helper.chess(b"", 0, 0, my_color, side_to_move, self.config["chess.think_seconds"], fen)
        r, monitor = self.eyes.board(my_color, side_to_move)
        log.info("chess: %s%s", r["status"], f", board read in {r['read_ms']} ms, total {r['ms']} ms" if "read_ms" in r else "")
        if r["status"] != "no_board" and not self.config["chess.noted"]:
            self.config.set(chess__noted=True)
            r["facts"] += "\nThis is his first time using chess advice. End with one short sentence: engine help during a live game against another person breaks the rules of sites such as Chess.com and Lichess."
            r["spoken"] += " One note: in a live game against another person, engine help breaks the site's rules."
        if r.get("arrow") and monitor and not turn.cancelled:
            self.host.call(self.hint.show, monitor, r["x"], r["y"], r["square"], r["arrow"]["from"], r["arrow"]["to"])
        return r

    def _chess_tool(self, turn, my_color, side_to_move, fen):
        r = self._chess(turn, my_color, side_to_move, fen)
        turn.outside = turn.outside or not fen
        return r["facts"] if r["status"] != "no_board" else "No chessboard is visible on any monitor."

    # ---------------------------------------------------------------- asking permission
    def ask(self, text: str, detail: str = "", strict: bool = False) -> bool:
        """Shows Allow / Deny, says the question aloud, and waits. Called from conversation threads."""
        turn = self.turn
        q = Question(text, detail, strict)
        self.question = q
        self.host.call(self._show_question)
        if self.config["voice.enabled"]:
            self.speaker.begin()
            self.speaker.say(text)
            self.speaker.close()
        end = time.monotonic() + 60
        while not q.event.wait(0.25):
            if time.monotonic() > end or turn is not None and turn.cancelled:
                q.settle(False)
        self.question = None
        self.speaker.stop()
        log.info("permission %s", "given" if q.answer else "refused")
        self.host.call(self._question_closed, turn, bool(q.answer))
        if turn is not None and not turn.cancelled:
            self.speaker.begin(turn)                                    # the rest of the answer is still to come
        return bool(q.answer)

    def _show_question(self):
        q = self.question
        if q and q.answer is None:
            hint = self.overlay.hint
            if q.strict:
                self.overlay.hint = "this one needs a click"
            self.overlay.confirm(q.text, q.detail, q.settle, danger=q.strict)
            self.overlay.hint = hint

    def _question_closed(self, turn, allowed):
        self.overlay.end_confirm()
        if turn is self.turn and turn is not None and not turn.cancelled:
            self.overlay.thinking(turn.heard, "")

    def _hear_answer(self, q: Question, rec) -> None:
        try:
            text = self.helper.transcribe(rec.pcm, audio.MIC_RATE)["text"] if rec.peak >= 0.004 else ""
        except HelperError:
            text = ""
        a = yes_or_no(text)
        if a is False or a is True and not q.strict:
            q.settle(a)
        elif q.answer is None:
            self.host.call(self._show_question)
            if a is True and self.config["voice.enabled"]:                # a yes that seems to be ignored is maddening
                self.speaker.begin()
                self.speaker.say("I understood, but this one needs a click on Allow.")
                self.speaker.close()

    # ================================================================ screen side of things (main thread)
    def _ui(self, turn: Turn, fn, *args) -> None:
        self.host.call(lambda: fn(*args) if not turn.cancelled else None)

    def status(self, text: str) -> None:
        self.host.call(self.overlay.set_status, text)

    def _noted(self, where: str, text: str, gone: bool) -> None:
        """Every change to the notes shows on screen and in the conversation window, whatever the AI says about it."""
        said = f"{'Removed from' if gone else 'Noted in'} {where}"
        self._record(said, text)

        def show():
            (self.overlay.set_status if self.overlay.state == "speaking" else self.overlay.remark)(said)
        self.host.call(show)

    def _sound_started(self):
        t0, self.speaker.started_at = self.speaker.started_at, 0.0
        if t0:
            log.info("voice %.0f ms after the key was released", 1000 * (time.perf_counter() - t0))

    def _caption(self, text: str | None) -> None:
        """Follows the voice sentence by sentence, keeping the previous one while both fit."""
        if self.question is not None or self.recorder.active or not text:
            return
        joined = f"{self._captions} {text}".strip()
        self._captions = joined if len(joined) <= 240 else text
        self._aloud = [self._aloud[1], text]
        self.overlay.speaking(self._captions)

    def _voice_done(self) -> None:
        self._captions = ""
        if self.question is None and not self.recorder.active and self.overlay.state == "speaking":
            self.overlay.rest()
        self._keep_talking()

    def _finish_turn(self, turn: Turn) -> None:
        if self.turn is turn:
            self.turn = None
            if self.speaker.idle:
                self.player.stop()                                     # nothing to say after all: let the speakers sleep
                if self.overlay.state == "thinking":
                    self.overlay.hide()
                self._keep_talking()

    def _job_step(self, text: str) -> None:
        def show():
            if self.turn is None and self.question is None and not self.recorder.active and not self.player.speaking:
                self.overlay.remark("Job: " + text)
        self.host.call(show)

    def _job_done(self, folder, report: str, ok: bool) -> None:
        said = f"The job in {folder.name} {'is finished' if ok else 'did not work out'}. {report}"
        if self.brain:
            self.brain.note("(A message from the PC, not from me: the job has ended.)", said)
        spoken = said if len(said) < 700 else said[:600].rsplit(". ", 1)[0] + ". The rest is in the conversation window."
        if spoken != said:
            self._record("Job report", report)
        self.announce(spoken, "")

    def announce(self, text: str, lead: str = "a reminder: ") -> None:
        """Speaks up unprompted: only for reminders you set and jobs you gave."""
        def when_free():
            if self.turn is not None or self.recorder.active or self.question is not None or self.player.speaking:
                self.host.after(1500, when_free)
                return
            turn = self.turn = Turn()
            self.overlay.notice(text, 12, warn=False)
            sir = self.config["user.address"].strip()

            def work():
                said = lead + text if lead or not sir else text[0].lower() + text[1:]
                self._deliver(turn, f"{sir[0].upper()}{sir[1:]}, {said}" if sir else said[0].upper() + said[1:])
                self.host.call(self._finish_turn, turn)
            self._start_housekeeping()
            threading.Thread(target=work, name="reminder", daemon=True).start()
        self.host.call(when_free)

    def _record(self, who: str, text: str) -> None:
        self.history.append((who, text.strip()))
        del self.history[:-200]
        self._said.append((time.time(), who, text.strip()))
        del self._said[:-40]
        if self.transcript_window:
            self.host.call(lambda: self.transcript_window and self.transcript_window.add(who, text.strip()))

    def _last_answer(self) -> str:
        return next((text for who, text in reversed(self.history) if who == "JARVIS"), "")

    def _forget(self) -> None:
        if self.brain:
            self.brain.forget()

    # ================================================================ tray and windows
    def _refresh_tray(self, live: bool = False) -> None:
        if live:
            self.tray.set("live", "JARVIS: microphone on")
        elif not self.config["mic.enabled"]:
            self.tray.set("off", "JARVIS: microphone switched off")
        else:
            first = next(iter(self.ptt.keys.values()), None)
            self.tray.set("ready", f"JARVIS: hold {pretty(first[2])} and speak" + (", or say Hey Jarvis (microphone on)" if self.wake.on else "") if first else "JARVIS: no talk key set")

    def _toggle(self, key: str) -> None:
        self.config.update({key: not self.config[key]})
        if key == "mic.enabled":
            self.set_wake()
        self._refresh_tray()
        if self.settings_window:
            self.settings_window.reload()

    def _menu(self) -> list:
        from .win.capture import monitors
        c = self.config
        first = next(iter(self.ptt.keys.values()), None)
        current = str(c["vision.monitor"])
        screens = [("The one I'm using", current == "auto", lambda: c.set(vision__monitor="auto"))]
        screens += [(m.label, current == str(m.number), lambda n=m.number: c.set(vision__monitor=str(n))) for m in monitors()]
        return [(f"Hold {pretty(first[2])} and speak" if first else "Choose a talk key in Settings", False, None), None,
                ("Microphone", c["mic.enabled"], lambda: self._toggle("mic.enabled")),
                ("Screen vision", c["vision.enabled"], lambda: self._toggle("vision.enabled")),
                ("Voice", c["voice.enabled"], lambda: self._toggle("voice.enabled")),
                ("Look at", screens), None,
                ("Conversation...", False, self.open_transcript), ("New conversation", False, self._fresh), ("Settings...", False, self.open_settings),
                ("Start with Windows", actions.starts_with_windows(), self.toggle_autostart), None, ("Exit", False, self.exit)]

    def _fresh(self):
        self._interrupt()
        self._forget()
        self.history.clear()
        self._said.clear()
        self.toolbox.trace.clear()
        if self.transcript_window:
            self.transcript_window.clear()
        self.overlay.notice("A clean slate.", 2, warn=False)

    def toggle_autostart(self) -> None:
        on = not actions.starts_with_windows()
        actions.starts_with_windows(launch_command(), on)

    def open_settings(self) -> None:
        if self.settings_window is None:
            from .win.settings import SettingsWindow
            self.settings_window = SettingsWindow(self)
        self.settings_window.show()

    def open_transcript(self) -> None:
        if self.transcript_window is None:
            from .win.transcript import TranscriptWindow
            self.transcript_window = TranscriptWindow(self)
        self.transcript_window.show()


C_ALL = 0xFFFFFFFFFFFFFFFF                          # SetProcessWorkingSetSize: "trim as much as possible"


def launch_command() -> str:
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        exe = exe[:-10] + "pythonw.exe"
    return f'"{exe}" -m jarvis --startup'
