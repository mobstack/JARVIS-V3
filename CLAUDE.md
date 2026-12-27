# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

JARVIS is a push-to-talk voice assistant living in the Windows tray (hold F5, speak, let go). It is Python 3.13 calling Windows directly through `ctypes`: no UI framework, no keyboard hook, no polling. There is no build step, linter or package manifest.

## Commands

Always use the private interpreter in `runtime\`, not a system Python. Run from the repository root:

```
runtime\python.exe tests\run.py                                   all tests (no sound, screen or internet needed)
runtime\python.exe tests\test_vault.py                            one file
runtime\python.exe tests\test_vault.py Notes.test_name            one class or test
runtime\python.exe -m jarvis --debug                              run it (only one instance; a second start just points at the first)
runtime\python.exe -m jarvis --check --silent                     self-test of the real parts on this PC; without --silent it uses sound and microphone
runtime\python.exe setup\install.py --no-launch                   download or repair runtime packages, models, engines
```

- `python -m unittest tests.test_x` does not work: `runtime\python313._pth` fixes `sys.path` (it adds `app\`) and makes Python ignore `PYTHONPATH`. A new test file needs the `sys.path` line and the `unittest.main()` ending that the others have.
- `ConnectionAbortedError` tracebacks from `mock_ai.py` during the tests are expected (interruption tests); look at the final `OK`.
- `runtime\`, `models\`, `engines\` and `data\` are git-ignored. The first three come from `setup\components.json`, which pins every download by SHA-256; a new dependency goes there, not into pip.
- `JARVIS_HOME` and `JARVIS_DATA` redirect the folders in `paths.py`, for example to run without touching the real settings.
- The log is `data\jarvis.log`.

## Architecture

**Two processes.** The resident process (`jarvis`) must stay tiny (about 5 MB idle). Everything heavy (NumPy, sherpa-onnx, OCR, chess) runs in the helper (`jarvis.worker`), which starts when the talk key goes down (or shortly after JARVIS starts). Loading it takes seconds, so when idle it stays loaded and gives memory back only under pressure (`Helper.rest_if_idle`: `TIGHT` puts it to sleep, `FULL` ends it); `warm` on key down wakes it with a tiny trial run. Never import those libraries in the resident process. `worker/client.py` and `worker/__main__.py` are the two ends of a pipe protocol: 4-byte length, JSON header, then `header["n"]` raw bytes.

**Threads in the resident process** (`app.py`). The main thread owns the message loop, overlay, tray, windows and timers, and must never block. Other threads touch the UI only through `host.call(...)`, or `Jarvis._ui(turn, ...)`, which also drops the update if the turn was cancelled. Each request gets a conversation thread.

**A request** is a `Turn`, carried from key release to the end of the answer:
1. `_release` → `_converse`: the helper transcribes → `handle`.
2. `brain/quick.py` answers simple commands locally, without the AI.
3. Otherwise `app.py` may attach a screenshot or chess analysis up front, then `Brain.ask` streams the reply and runs tools in a loop.
4. `Chunker` (`brain/speakable.py`) cuts the stream into sentences; `Speaker` has the helper voice them and plays them in order.

Pressing the key again interrupts at once: it cancels the turn, aborts the HTTP connection and stops the voice. Long work must therefore check `turn.cancelled`, and `Brain` must leave a valid message history behind after an interruption or error.

**Provider-neutral messages.** `Brain.messages` uses its own format (`role` user/assistant/tool, `parts` of `{"t": "text"|"image"}`, `calls`, `raw`). The adapters in `brain/providers/` translate to each API and yield `Text`, `Status`, `Call`, `Done`. An OpenAI-compatible service needs only a `PRESETS` entry, with differences expressed as `quirks`. `tests/mock_ai.py` enforces the rules of both APIs.

**Tools and permission** (`brain/tools.py`). A tool is a `SPECS` entry plus a `do_<name>(self, turn, ...)` method on `Toolbox`; `specs()` hides tools that settings switch off. There are three levels: free, ask (click or spoken yes) and strict (click only), requested through `_need(question, detail, strict)`.

`turn.outside` is the prompt-injection defence: it becomes True once text from the screen, web, files, clipboard or notes has been read, and from then on free actions must ask unless the user named the thing themselves (`turn.said`, `turn.said_all`). A tool that returns outside text belongs in `OUTSIDE`; a tool that acts must consider `turn.outside`. These gates are tested in `tests/test_safety.py`.

**Mouse and programs** (`brain/hands.py`, `win/elements.py`, `win/mouse.py`). The `control` tool lists the controls of the front window through UI Automation (in the helper, lane `touch`) and clicks by ref; positions (0-1000) refer to `Eyes.frame`, the last picture. The user's order sets `turn.control`, which replaces the per-action questions that `turn.outside` would cause, for that turn only. These must stay: `careful()` asks before risky names (add words there, accents removed, English and Slovak) and needs a click for payments; `is_ours()` keeps him from pressing his own Allow button; Enter, `space` and terminals are not covered by the grant, or he could get around the PowerShell question; a mouse moved by the user ends the grant.

Speed matters here: `app._try_window` lists the window before the AI is asked, `steps` runs several actions from one reply, and `_settle` waits only until the listing stops changing.

**Jobs** (`jobs.py`). The `job` tool runs the installed Claude Code CLI (`claude -p --permission-mode auto`, task on stdin, stream-json out) in one folder, in a job object of its own so that stopping ends all it started. One consent covers the whole job, so it is asked every time, with a click needed when outside text was read or the folder is JARVIS's own. Do not switch to `bypassPermissions`: auto mode's safety check is what stands between a downloaded repository and the PC.

**Web** (`browser.py`). The `browse` tool drives Obscura, a windowless browser, over MCP on stdin/stdout. `find_obscura` takes the copy installed as a Claude extension; JARVIS runs his own instance and kills it when a request is interrupted. `Toolbox._visit` guards against pages smuggling data out in addresses: only addresses in `Browser.seen` or named by the user are free once `turn.outside` is set. `turn.only_web` is True while web pages are the only outside text read, which keeps follow-up searches free. Bing sometimes returns nothing or unrelated results, hence `related()` and the news and Wikipedia fallback. Do not try to defeat captchas.

**Network** (`brain/net.py`). `Link.abort` must close the socket handle: on Windows a shutdown alone does not wake a thread waiting for a silent server. `Link.patience` is the silence before the first byte after which `Brain` asks once more (Gemini loses a request now and then).

**Memory** (`brain/vault.py`). Long-term memory is an Obsidian vault in `..\JARVIS Memory`, outside the repository so it is never uploaded. `open_memory` falls back to the simple `Memory` class (`data\memory.txt`) when the folder is missing; code tells them apart by `hasattr(memory, "recall")`. The vault only adds and removes single lines and must leave everything else byte-for-byte intact, never reads a `Private` folder, and refuses secrets. Facts and note titles go into every system prompt (`persona.build`); other notes only through the `recall` tool.

**Everyday helpers.** `accounts.py` reads a calendar (secret iCal address) and an inbox (IMAP, always `readonly` and `BODY.PEEK`); both secrets are in `keys.py` and must never appear in an error or the log. `briefing.py` makes the morning summary without the AI; only its second return value may reach `Brain.note`. `shortcuts.py` keeps phrases as sentences: `Jarvis._shortcut` runs what `Quick` can do and hands the rest to the AI with `turn.heard` set to those steps, so a stored step has the user's authority and is only saved without a question if they said it. `undo.py` never overwrites and refuses files changed since.

**"That went wrong"** (`problems.py`) writes `data\problems\*.md` with what was said, the tool calls and the log. When the user reports a problem, read the newest one first.

**Wake word** (`wake.py`, `speech.Name`). Off by default. The helper compares sound (lane `call`), and `_converse(called=True)` drops the request unless the real transcription contains the name. `Helper.needed` keeps the helper alive. A request ends after silence (relative to the room's noise) or with the word "over", which the real hearing looks for at short pauses; the keyword model is not reliable for it. A request that began this way gives no extra rights: permission is still a click or the key.

After an answer, `WakeWord.invite` takes the next request without the name (`unnamed`), only in conversations that began with it (`Jarvis._follow`). While he speaks, `worker/echo.py` subtracts what `Player.on_play` reports from the microphone sound; the keyword model then listens for "stop", with the real hearing as a second opinion. `wants_silence` ignores words he is saying himself ("Stockfish" sounds like "stop").

**Dictation, selection, documents.** `PushToTalk` exists twice (talk, dictation) and chains `WM_HOTKEY`. Dictated text never reaches the AI, the history or the log. `selected_text` reads through UI Automation, then by Ctrl+Insert (Ctrl+C would stop a program in a terminal) with the clipboard put back; `replace` is free only if the user's words ask for a change, once, in the same window. `worker/documents.py` reads office files and PDFs in the helper.

**Settings** (`config.py`). Every key must be in `DEFAULTS`; unknown keys raise, and only values that differ from the default are saved. In `config.set(voice__speed=1.1)` a double underscore stands for a dot.

## Promises to keep

The README makes these to the user, so a change that affects them must keep them true or update the README:

- Screenshots are taken only in `eyes.py`, which holds the consent rules. Chess pictures never leave the PC.
- The log never contains what was said or seen, only events and timings. Only `problems.py` writes that down, and only when the user says so.
- The microphone is open only while the key is held, unless the user has switched on the wake word.
- API keys live in Windows Credential Manager (`keys.py`), never in a file.
- Files are never overwritten, and deleting means the Recycle Bin.

Errors that reach the user are phrased to be spoken aloud (`BrainError`, `ActionError`, `HelperError`).
