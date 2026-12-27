# JARVIS

A voice assistant that lives in the Windows tray. Hold **F5**, speak, let go. He answers aloud, can look at your
screen when you ask about it, reads chess positions with Stockfish, and does small jobs on the PC.

Windows 10 (1803 or newer) or 11, 64-bit. No administrator rights. Everything stays in this folder.

---

## Install

1. Double-click **`Install JARVIS.bat`**. It downloads the parts below, checks each file's SHA-256 fingerprint,
   tests every part on your PC, and starts JARVIS. If the connection drops, run it again; it continues where it stopped.
2. Paste an AI key into the Settings window that opens (next section).
3. Hold F5 and speak.

| Downloaded part | Size | From |
|---|---|---|
| Python 3.13.17, private copy | 11 MB | python.org |
| NumPy, sherpa-onnx (speech engine), python-chess, pypdfium2 (PDF files) | 36 MB | pypi.org |
| Hearing: NVIDIA Parakeet 110M | 103 MB | github.com/k2-fsa |
| Voice "Swift": Piper, British male | 64 MB | github.com/k2-fsa |
| Stockfish 19 | 78 MB | github.com/official-stockfish |
| *Optional* voice "Studio": Kokoro | 334 MB | github.com/k2-fsa |

Later, start him from the **JARVIS** shortcut on the desktop or in the Start menu. To start with Windows:
right-click the tray icon, *Start with Windows*.

**If you still have the earlier JARVIS (version 2) running, exit it first.** It takes F5 away from every other program.

---

## Connect the AI

Hearing, the voice, chess, reading text and simple commands run on this PC. Thinking and understanding pictures need
an AI service. Open **Settings → Intelligence** (double-click the tray icon), pick a service, press **Get a key**, paste
the key, press **Save and test**. That holds a short trial conversation, picture included, and tells you if anything is
wrong. The key goes into Windows Credential Manager, never into a file.

| Service | Where the key comes from | Good to know |
|---|---|---|
| **Claude** (default) | platform.claude.com → sign in → *Billing*: add credit → *API keys*: Create key | Paid by use, separate from a Claude subscription. Has its own web search built in. |
| **Gemini** | aistudio.google.com/apikey → *Create API key* | Has a free quota, but on it Google may use what you send, and reviewers may read it. That includes screen pictures. |
| **ChatGPT models** | platform.openai.com/api-keys → *Create new secret key*; add credit under *Billing* | Paid by use, separate from ChatGPT Plus. |
| **OpenRouter** | openrouter.ai/keys | One key for many models. |
| **Ollama** | No key. Install from ollama.com, then run `ollama pull qwen3-vl:4b` | Nothing leaves the PC. Needs a strong graphics card to feel quick. |
| **Other** | Any OpenAI-compatible address and key | |

You can switch at any time without reinstalling. The conversation carries over.

---

## Use

- **Hold F5, speak, let go.** The microphone opens when the key goes down and closes when it comes up (unless you switch on *Hey Jarvis*, see below). The tray icon
  and the small ring on screen show when it is open.
- **Press F5 while he is speaking** and he stops at once and listens.
- **A quick tap** of F5 still reaches the program in front, so pages keep refreshing.
- Double-click the tray icon for Settings. Right-click it for the on/off switches, the monitor to look at, and the
  conversation window, where you can also type (also under Settings → General). If you don't see the icon, click the ^ near the clock.

Things to say: *What does this mean? · Why am I getting this error? · Summarise what I'm looking at. · What should I
play here? · Is knight to f3 good? · Open Spotify. · Volume thirty percent. · Remind me in twenty minutes to check the
oven. · Remind me every weekday at eight to take my vitamins. · Set a timer for ten minutes. · What's the weather tomorrow? ·
Who won the last Formula 1 race? · What's 15 percent of 80? · Say that again. · Find my tax letter. · Type a polite reply saying I'll be late. · What's using my memory?*

**Chess.** He finds the board on any monitor, reads it on this PC, checks that the position is legal, asks Stockfish,
says the move with the reason, and draws an arrow for a few seconds. If a piece is unclear he says so and gives no move.
To try it, open `tests\try-chess.png` and ask *What should I play here?*
Engine help during a live game against another person breaks the rules of Chess.com, Lichess and others.

**Working in your programs.** Tell him what to do and he uses the mouse and keyboard for you: *Click Save. · Tick the second box. · Type hello in the name field and click Next. ·
Scroll down. · In Settings, switch on dark mode.* He finds buttons and fields by their names, and does several steps in a row if needed.
**To stop him, press F5 or move the mouse yourself.**

**Dictation.** Hold **F7**, speak, let go: your words are typed where the cursor is, in any program. No AI takes part. The key can be changed or removed in Settings → Talking; a quick tap still
reaches the program. If another window comes to the front meanwhile, he shows the text instead of typing it there.

**Selected text.** Select something and say *Make this polite. · Fix this. · Shorten this paragraph. · Translate this to Spanish. · What does the selected text mean?* If you want it changed, he puts the new
text in its place, and Ctrl+Z brings the old one back. Your clipboard is left as it was.

**Documents.** *Summarise the PDF from my downloads. · What is the total in the budget spreadsheet?* He reads PDF, Word, Excel and PowerPoint files, long ones in parts, and scanned pages with Windows' text recognition.

**Bigger jobs.** *Install the GitHub repo slugify, integrate it into my robot project, run it and tell me if it works.* He hands such work to **Claude Code**, which must be
installed and signed in on this PC. It works on its own for minutes while you do something else, and he tells you the result.

- He asks once before it starts and shows the task and the folder. After that it can change files, install things and run programs without asking each time; Claude Code's own
  safety check refuses dangerous steps.
- Name the folder of an existing project. Something new goes into `projects` in your user folder.
- *How is the job going? · Stop the job. · Continue the job and add a test.* F5 does not stop a job. Closing JARVIS does.
- Jobs count towards the limits of your Claude plan.

**Timers, reminders, sums, volume, brightness (*Brightness 40. · Dim the screen.*), battery and the time** are answered on this PC at once, without the AI. When a reminder comes, say
*Snooze* or *Snooze for five minutes*.

**When something goes wrong,** say *That went wrong*, or *That went wrong, you opened the wrong app*. He saves the last ten minutes (what was said, what he did,
and the log) as a file in `data\problems`, so that the cause can be found. It stays on this PC. This is the only time he writes down what was said.

**Your own shortcuts.** *When I say study time, open my notes, set the volume to 20 and start a 45-minute timer.* From then on, *Study time* does all of it. *What shortcuts do I have? ·
Remove the shortcut study time.* They are in `data\shortcuts.json`.

**Undo.** *Undo that* takes back the last thing he did to a file: moved, renamed, copied, created, added to or deleted, and before that the one before. He remembers this until he is closed, and
leaves a file alone if it has been changed since. For text he typed in a program, he presses Ctrl+Z.

**Morning summary.** Your first *Good morning* of the day brings the weather, reminders, calendar, unread email and three headlines. At any other time: *Give me my daily summary.*
Switch it off in Settings → Everyday.

**Hey Jarvis.** Settings → Everyday → *Hey Jarvis* lets you talk without the key: *Hey Jarvis, what time is it?*
He stops listening about a second after you stop speaking. Say *over* at the end, as on a radio, and he answers sooner, even in a noisy room: *Hey Jarvis, open Spotify, over.*
After his answer you can go on for about six seconds without his name: *And tomorrow?* *Thank you* ends it. Everything loud enough that is said in that time counts as meant for him; to switch this off: *Keep listening after an answer*.
While he speaks, say *Stop*, or *Hey Jarvis* and your next question. His own voice is taken out of the sound first, but on loudspeakers he may need to hear it twice. F5 always works.
It is off until you switch it on, because the microphone then stays open.
A small model on this PC compares the sound with that one phrase; nothing is saved or sent until he has heard it. He does not listen while the PC is locked. Permission
still needs a click or F5, so a voice from the television cannot say yes for you.

---

## Calendar and email

Both are optional, read only, and need no API key. Fill them in under Settings → Everyday, then press *Save and test*.

- **Google Calendar:** on calendar.google.com open Settings, choose your calendar on the left, and copy *Secret address in iCal format*. **Outlook:** Settings → Calendar → Shared calendars →
  *Publish a calendar*, and copy the ICS link. Anyone who has this address can read the calendar, so treat it like a password.
- **Gmail:** switch on 2-step verification in your Google account, then create an *app password* at myaccount.google.com/apppasswords and paste it with your address. Most other services with IMAP work the
  same way. Outlook.com and Hotmail no longer allow it.
- *What do I have tomorrow? · Any important emails? · What did Eva write?* He cannot send, delete or change anything, and nothing is marked as read.
- Google can take a few hours to show a new event at that address.

---

## The web

With any AI service, he can search the web and read pages in **Obscura**, a small browser without a window. He uses the one you added to
Claude as an extension (or a copy in `engines\obscura`), but starts his own private instance: it has none of your sign-ins, and he shares no pages with
Claude or with your own browser. It closes again when he rests.

- He reads freely, and asks before filling anything in or pressing a button on a page.
- Once he has read a page, a file or your notes, he asks before opening an address that you did not name and that was not on a page.
- Some sites turn automated browsers away. He says so and does not try to get around it.
- The weather comes from Open-Meteo. Tell him where you live, or fill in Settings → General → *Your town*.
- To switch all of this off: Settings → General → *Web access*.

---

## His memory

He keeps notes in an Obsidian vault: the folder `JARVIS Memory`, next to `v3`. Obsidian does not have to be open.

- **Just talk.** Tell him something worth keeping and he notes it, says so, and shows where. *Remember that Eva's birthday is on 3 March. ·
  What did I decide about the robot? · What did I do yesterday? · Forget that.*
- **Where it goes:** *Facts* for short things that always matter, *People* and *Projects* with one note each, *Daily* for what happened.
- **You can edit anything.** He only adds and removes single lines, and asks before removing one you wrote yourself.
- He refuses to note passwords, keys, card and account numbers.
- To have him write only when you ask: Settings → General → *Take notes on his own*. The *Memory* button there opens the vault.

If the folder is missing, he falls back to a simple list in `data\memory.txt`.

---

## What leaves this PC

| | |
|---|---|
| Your voice | Never. It is turned into text here; the recording is not saved. |
| What you said, as text | Goes to the AI service you chose, with the time and, while screen vision is on, the title of the window in front. |
| Bigger jobs | The task and the files Claude Code reads for it go to Anthropic, through your own Claude account. |
| Selected text and documents | What you ask about goes to the AI service: the selected text, or the text of the file. What you dictate with F7 does not. |
| Names of buttons and fields | When he works in a program for you, the names of what is in that window go to the AI service, never what is in a password field. |
| Calendar and email | Only if you connect them. What he looks up to answer you goes to the AI service. For the morning summary it does not: that is put together on this PC. |
| "Hey Jarvis" | The sound is compared on this PC and forgotten after two seconds. |
| Screen pictures | Only when you ask about the screen, one at a time. He asks before the first one and says who receives it. Not saved. |
| Web searches and pages | What he looks up goes to Bing, and to Google News and Wikipedia when Bing finds little. The pages he opens see your internet address, as with any browser. For the weather, Open-Meteo gets the name of the town. |
| Chess positions | The picture never leaves. The AI receives the moves as text. |
| Conversation | Kept in memory only and gone when you exit, unless you say *That went wrong*. What he should keep goes into your notes, see the next row. |
| Your notes | They stay in the `JARVIS Memory` folder next to `v3`. The lines in *Facts* and the titles of your people and project notes go to the AI service with every question; other notes only when he looks something up. Notes in a folder called `Private` are never read. |
| Log | `data\jarvis.log` has timings and errors, never what was said or seen. |

Switch off the microphone, screen vision or voice from the tray menu. **Settings → Screen → Never: text only** means
Windows reads the text here and only the text is sent.

## What he asks before doing

Without asking: opening programs and websites, media and volume, switching and closing windows (programs still offer to
save your work), searching and reading the web, typing where your cursor is, finding and reading files, making new files, reminders.

**The mouse** is his only for the request in which you told him to do something; if you did not clearly ask, he asks first. He never types passwords and cannot
press his own buttons, such as *Allow*. Programs that run as administrator are out of his reach.

**Always asks** (click, or hold F5 and say yes): starting a bigger job, clicking something that sends, deletes, installs, signs in or agrees (unless you said to click it by name), dragging, filling in or pressing something on a web page, moving, renaming, copying, adding to or deleting files, any PowerShell command
(you see the exact command, and installing software goes this way), typing followed by Enter, unusual key combinations, sleep,
restart, shut down. Deleting means the Recycle Bin. He never overwrites a file. Clicks that could cost money and commands that could do real damage need a
click of yours; saying yes is not enough. Windows and program folders are off limits.

Once he has read a page, file or your clipboard, anything you did not ask for by name needs your yes, so text on a web
page cannot make him do things.

---

## If something is wrong

**Settings → General → Test this PC** checks every part and says what is wrong. The result is also in `data\check.txt`.

| | |
|---|---|
| F5 does nothing | Another program holds it. He says so at start-up and uses F8 meanwhile. Pick any key in Settings → Talking. |
| F5 dims the keyboard (Mac) | On a MacBook running Windows, hold **Fn + F5**, or tick *Use all F1, F2, etc. keys as standard function keys* in Boot Camp Control Panel → Keyboard. |
| F5 does nothing in one program | That program runs as administrator. Windows hides keys from normal programs then. |
| "Windows is blocking the microphone" | Windows Settings → Privacy → Microphone → switch on microphone access and, at the bottom, *Allow desktop apps to access your microphone*. |
| "I couldn't hear anything" | Settings → Talking → Which microphone. |
| Captions but no voice | Windows sound is muted, or the wrong output is selected. |
| He misunderstands me | He understands English only. |
| Slow first answer | Right after the start, or when the PC was short of memory, hearing and voice have to be loaded again. Closing programs you do not need helps. |
| The key is rejected | Paste it again, without spaces. For Claude and OpenAI, check that the account has credit. |
| Antivirus stops him | Global hotkeys and screenshots can look suspicious. Allow this folder only if you installed it from here yourself. |

---

## How it is built

Python with direct Windows calls: no Electron, no browser, no UI framework, no keyboard hook, nothing that polls for keys.

- **Resident process**: tray icon, F5, overlay, conversation. Asleep until you press the key.
- **Helper process** (`jarvis.worker`): hearing, voice, text recognition, chess. Starts when F5 goes down, so it loads
  while you speak. Then it stays ready. After four idle minutes it goes to sleep if the PC's memory is over 78 percent full, so that other programs can
  use the space, and ends if it is over 88 percent full.

Measured on your PC (MacBook Pro, Core i5-5287U, Windows 10):

| | |
|---|---|
| Idle | 4 to 5 MB in memory (30 MB reserved), practically no processor time |
| *Hey Jarvis*, if switched on | about a tenth of one processor core while there is sound, almost nothing in silence |
| Hearing and voice | about 350 MB more while ready, given back when the PC runs short |
| F5 down until the microphone is open | 0.15 s |
| Understanding a short sentence | 0.1 to 0.2 s |
| F5 up until the first spoken word, answered on the PC | 0.7 s (an AI answer adds the time the service needs) |
| Taking a picture of the 2560 x 1600 screen | 0.2 s |

The Studio voice would run at about 1.1 times real time here, too slow to speak without gaps, so Swift is the default.

```
app\jarvis\app.py          the flow: key down → listen → key up → understand → answer
app\jarvis\eyes.py         the only place that takes screenshots
app\jarvis\browser.py      web pages through Obscura, search, weather
app\jarvis\brain\          personality, conversation, tools and their safety gates, AI services
app\jarvis\worker\         speech recognition, voice, chessboard reader
app\jarvis\chessplay\      position checks, Stockfish, reasons in words
app\jarvis\win\            Windows: hotkey, audio, capture, overlay, tray, settings
setup\components.json      every download with its address, licence and fingerprint
tests\                     runtime\python.exe tests\run.py
```

To add an AI service, add one entry to `app\jarvis\brain\providers\__init__.py`.

**Licences.** This build includes espeak-ng, python-chess and Stockfish (GPL-3.0), so share it only under GPL-3.0 terms.
Parakeet: CC-BY-4.0, NVIDIA. Kokoro, sherpa-onnx: Apache-2.0. NumPy: BSD. Piper voice: see `models\voice-swift\MODEL_CARD`.
The board reader was trained for JARVIS on the piece sets published by Lichess; the pictures of boards use Colin M. L. Burnett's
pieces (GPL-2.0 or later).

**Remove.** Run `Uninstall JARVIS.bat`, then delete the folder.
