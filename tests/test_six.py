"""Dictation, going on without his name, "stop" while he speaks, selected text, documents and brightness. No microphone, no screen."""
import array, sys, tempfile, threading, time, unittest, zipfile
from pathlib import Path
from types import SimpleNamespace as NS
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from jarvis.brain.providers import Call
from jarvis.brain.quick import DONE, Quick, about_selection
from jarvis.brain.tools import Memory, Toolbox
from jarvis.config import DEFAULTS
from jarvis.dictation import written
from jarvis.wake import STEP, WakeWord, wants_silence
from jarvis.win import actions, api
from jarvis.win.hotkey import PushToTalk
from jarvis.worker import documents


class Dictation(unittest.TestCase):
    def test_how_it_is_written(self):
        for heard, want in (("Um, I'll be there at eight.", "I'll be there at eight. "), ("Hello.", "Hello"), ("Best regards, Eva.", "Best regards, Eva"), ("Really?", "Really?"), ("The drum is uh loud today.", "The drum is loud today. "),
                            ("Umbrellas are cheap this week.", "Umbrellas are cheap this week. "), ("", "")):
            self.assertEqual(written(heard), want)

    def test_two_sets_of_keys_share_a_window(self):
        host = NS(handlers={}, hwnd=None, every=lambda *a: 1, cancel=lambda t: None)
        pressed = []
        talk = PushToTalk(host, lambda: pressed.append("talk"), lambda h: None)
        write = PushToTalk(host, lambda: pressed.append("write"), lambda h: None, None, "dictation", 20)
        talk.keys, write.keys = {1: (0, 0x74, "F5")}, {20: (0, 0x78, "F9")}
        hotkey = host.handlers[api.WM_HOTKEY]
        self.assertEqual((hotkey(20, 0), hotkey(1, 0), hotkey(7, 0)), (0, 0, None))
        self.assertEqual(pressed, ["write", "talk"])


class Going_on(unittest.TestCase):
    def setUp(self):
        self.sent, self.called, self.got, self.lapsed, self.over, self.checks, self.cleaned = [], [], [], [], [], [], []
        self.speaking = self.deaf = False
        helper = NS(hear=lambda pcm, answer: self.checks.append(answer), listen=lambda pcm, answer: self.sent.append(answer), unecho=lambda mic, ref, new, answer: self.cleaned.append((len(mic), len(ref), new, answer)))
        self.w = WakeWord(helper, lambda: self.deaf or self.speaking, lambda: self.called.append(1), self.got.append, None, recorder=lambda **k: NS(start=lambda d: None, stop=lambda: None),
                          talking=lambda: self.speaking, on_lapse=lambda: self.lapsed.append(1), on_over_him=self.over.append)
        self.w.start()

    def hear(self, tenths, loud):
        v = 3000 if loud is True else int(loud) or 5
        for _ in range(tenths):
            self.w._chunk(array.array("h", [v, -v] * (STEP // 4)).tobytes())

    def test_the_next_request_needs_no_name(self):
        self.hear(20, False)
        self.w.invite(6)
        self.hear(10, False)
        self.hear(12, True)
        self.assertEqual((len(self.called), self.w.unnamed), (1, True))
        self.hear(9, False)
        self.assertEqual(len(self.got), 1)
        self.assertEqual(self.lapsed, [])
        self.assertEqual(self.sent, [], "the small model was not needed")

    def test_nobody_goes_on(self):
        self.hear(20, False)
        self.w.invite(6)
        self.hear(62, False)
        self.assertEqual(self.lapsed, [])
        self.hear(2, False)
        self.assertEqual((len(self.lapsed), self.called), (1, []))
        self.hear(10, True)
        self.assertEqual((self.called, self.got), ([], []), "afterwards only his name counts")
        self.assertTrue(self.sent)

    def test_the_end_of_his_own_voice_and_a_quiet_television_do_not_count(self):
        self.w._voice = 0.1
        self.hear(20, False)
        self.w.invite(6)
        self.hear(3, True)
        self.hear(20, 500)
        self.assertEqual(self.called, [])
        self.w.cancel()
        self.hear(70, False)
        self.assertEqual(self.lapsed, [], "the talk key takes over")

    def test_never_invited_while_off(self):
        self.w.stop()
        self.w.invite(6)
        self.assertEqual(self.w._invited, 0)

    def test_his_voice_is_taken_out_before_anybody_listens(self):
        self.speaking = True
        now = time.perf_counter()
        for i in range(30):
            self.w.played(bytes(2 * 551), 22050, i * 551, now - 0.4 + i * 551 / 22050)
        self.hear(6, True)
        self.assertEqual({c[:2] for c in self.cleaned}, {(STEP, 4410)})
        self.assertEqual([c[2] for c in self.cleaned], [True] + [False] * 5, "lined up once, then counted")
        loud = array.array("h", [2000, -2000] * 800).tobytes()
        for i in range(10):
            self.cleaned[0][3](NS(header={}, data=loud))
        self.assertEqual(len(self.checks), 1)
        self.cleaned[0][3](NS(header={"word": "HEY_JARVIS"}, data=loud))
        self.assertEqual(self.over.pop(), "hey jarvis")
        self.checks[0](NS(header={"text": "Stop."}))
        self.assertEqual(self.over, ["Stop."])
        self.speaking = False
        self.hear(1, False)
        self.cleaned[-1][3](NS(header={}, data=loud))
        self.assertEqual(len(self.checks), 1, "nothing is looked at once he is silent")
        self.assertEqual(self.sent, [])

    def test_which_words_stop_him(self):
        for text, own, want in (("Stop.", "The weather will be sunny.", "stop"), ("Jarvis stop", "It is sunny.", "stop"), ("the next bus stops at", "The next bus stops at ten.", ""), ("bus stop at the", "The next bus stops at ten.", ""),
                                ("stop", "Stockfish suggests a knight.", ""), ("Hey Jarvis, stop", "The bus stops here.", "stop"), ("Hey Jarvis", "It is sunny.", "listen"), ("Hey Jarvis", "You can say hey Jarvis.", ""), ("it is sunny", "It is sunny.", ""), ("Be quiet.", "It is sunny.", "stop")):
            self.assertEqual(wants_silence(text, own), want, text)

    def test_when_the_conversation_is_over(self):
        for s in ("Thank you.", "Okay, thanks.", "No, thank you.", "That's all, thanks.", "Goodbye.", "Never mind.", "Great, thank you, Jarvis."):
            self.assertTrue(DONE.match(s), s)
        for s in ("Thank Eva for the present.", "Stop the timer.", "No, the other one.", "And tomorrow?", "Okay, open it."):
            self.assertFalse(DONE.match(s), s)


class Together(unittest.TestCase):
    """The main program with everything around it pretended."""

    def setUp(self):
        from jarvis import app
        self.m = app
        self.typed, self.shown, self.invited, self.front, self.words = [], [], [], 5, "I will be there at eight."
        a = self.a = object.__new__(app.Jarvis)
        self.show = lambda name: lambda *x: self.shown.append((name, *x))
        a.config, a.turn, a.question, a._follow, a._aloud = dict(DEFAULTS), None, None, False, ["", ""]
        a.host = NS(call=lambda f, *x: f(*x))
        a.overlay = NS(notice=self.show("notice"), hide=self.show("hide"), invite=self.show("invite"), listening=self.show("listening"), live=self.show("live"), state="thinking")
        a.speaker, a.recorder = NS(idle=True, stop=lambda: None), NS(active=False)
        a.player, a.hint = NS(speaking=True, stop=lambda: None), NS(hide=lambda: None)
        a.wake = NS(on=True, invite=lambda: self.invited.append(1))
        a.brain = None
        a.toolbox = NS(undo=NS(fresh=True), specs=lambda: [{"name": "selected_text"}], selection=lambda turn, copy: "hola" if copy else "")
        a.helper = NS(transcribe=lambda pcm, rate, plain=False: {"text": self.words, "ms": 1})
        self.old = app.actions.type_text, app.actions.key_down, app.api.GetForegroundWindow
        app.actions.type_text, app.actions.key_down, app.api.GetForegroundWindow = self.typed.append, lambda k: False, lambda: self.front

    def tearDown(self):
        self.m.actions.type_text, self.m.actions.key_down, self.m.api.GetForegroundWindow = self.old

    def turn(self):
        self.a.turn = self.m.Turn()
        return self.a.turn

    REC = NS(pcm=b"", peak=0.5, seconds=2.0)

    def test_dictation_types_and_ends(self):
        self.a._dictate(self.turn(), self.REC, 5)
        self.assertEqual((self.typed, self.a.turn, self.a.toolbox.undo.fresh), (["I will be there at eight. "], None, False))
        self.assertIn(("hide",), self.shown)

    def test_dictation_never_lands_in_another_window(self):
        self.front = 6
        self.a._dictate(self.turn(), self.REC, 5)
        self.assertEqual(self.typed, [])
        self.assertIn("I will be there at eight.", self.shown[0][1])
        t = self.turn()
        t.cancel()
        self.front = 5
        self.a._dictate(t, self.REC, 5)
        self.assertEqual(self.typed, [], "interrupted")

    def test_he_listens_on_only_after_hey_jarvis(self):
        asked = []
        self.a.handle = lambda turn, text: asked.append(text)
        self.words = "What time is it?"
        self.a._converse(self.turn(), self.REC)
        self.assertEqual((asked, self.invited), (["What time is it?"], []), "with the key")
        self.words = "Hey Jarvis, what time is it? Over."
        self.a._converse(self.turn(), self.REC, True)
        self.assertEqual((asked[1:], self.invited), (["Hey Jarvis, what time is it?"], [1]))
        self.words = "And tomorrow?"
        self.a._converse(self.turn(), self.REC, True, True)
        self.assertEqual((asked[2:], self.invited), (["And tomorrow?"], [1, 1]))
        self.words = "Thank you."
        self.a._converse(self.turn(), self.REC, True, True)
        self.assertEqual((len(asked), self.invited), (3, [1, 1]), "that was the end of it")
        self.words = "Some film on television."
        self.a._converse(self.turn(), self.REC, True)
        self.assertEqual((len(asked), self.invited), (3, [1, 1]), "a false alarm")
        self.a.config["wake.follow"] = False
        self.words = "Hey Jarvis, hello"
        self.a._converse(self.turn(), self.REC, True)
        self.assertEqual(self.invited, [1, 1], "switched off")

    def test_stop_and_his_name_while_he_speaks(self):
        self.a._aloud = ["Good evening.", "The bus stops at the hill."]
        t = self.turn()
        self.a._talked_over("stop")
        self.assertFalse(t.cancelled)
        self.a._aloud = ["The weather is fine.", "It will stay so."]
        self.a._talked_over("stop")
        self.assertTrue(t.cancelled)
        self.assertEqual(self.invited, [])
        t = self.turn()
        self.a._talked_over("hey jarvis")
        self.assertEqual((t.cancelled, self.invited), (True, [1]))

    def test_what_the_overlay_shows_meanwhile(self):
        from jarvis.win.overlay import Overlay
        for state, status, after, ended in (("resting", "", "resting", True), ("hidden", "", "listening", True), ("notice", "", "notice", False)):
            o, hidden = object.__new__(Overlay), []
            o.state, o.status, o._bars = state, status, [0.0]
            o._cancel_hide = o._relayout = lambda: None
            o._set = lambda s, *rest, o=o: setattr(o, "state", s)
            o.hide = lambda: hidden.append(1)
            o.invite()
            self.assertEqual(o.state, after)
            o.end_invite()
            self.assertEqual(bool(hidden), ended, state)

    def test_a_taken_dictation_key_is_said(self):
        a = self.a
        a.host.after = lambda ms, f: f()
        a.ptt = NS(keys={1: (0, 0x74, "F5")}, bind=lambda *keys: {})
        a.dictation = NS(bind=lambda key: {key: "another application is already using it"})
        self.assertEqual(list(a.rebind(announce=True)), ["F7"])
        self.assertIn("F7 is unavailable, because another application", self.shown[0][1])
        self.shown.clear()
        a.dictation = NS(bind=lambda key: {})
        self.assertEqual((a.rebind(announce=True), self.shown), ({}, []))

    def test_the_selection_comes_along(self):
        t = self.turn()
        self.assertIn("hola", self.a._try_selection(t, 2)[0]["text"])
        self.assertTrue(t.outside)
        self.assertEqual(self.a._try_selection(self.turn(), 1), [])


class Echoes(unittest.TestCase):
    def test_what_he_plays_is_subtracted_and_you_are_not(self):
        import numpy as np
        from jarvis.worker.echo import Echo, at_16k
        rng = np.random.default_rng(1)
        his = (rng.normal(0, .1, 16000 * 5) * (1 + np.sin(np.arange(16000 * 5) / 1500))).astype(np.float32)
        room = np.zeros(3000, np.float32)
        room[1200], room[1500:3000] = 0.8, rng.normal(0, .02, 1500)
        mic = np.convolve(his, room)[:len(his)].astype(np.float32)
        you = (0.05 * np.sin(np.arange(8000) / 6)).astype(np.float32)
        mic[64000:72000] += you
        e = Echo()
        left = np.concatenate([e.clean(mic[i:i + 1600], his[i:i + 1600]) for i in range(0, len(his), 1600)])
        self.assertLess(np.std(left[40000:60000]), 0.1 * np.std(mic[40000:60000]))
        self.assertGreater(np.dot(left[64000:72000], you) / np.dot(you, you), 0.8)
        self.assertEqual(len(at_16k(np.zeros(2205, np.float32), 0.0, 1600)), 1600)


class Turn:
    only_web = False

    def __init__(self, heard=""):
        self.heard, self.outside, self.cancelled = heard, False, False

    def said(self, w):
        return w.lower() in self.heard.lower()


class Selected(unittest.TestCase):
    def setUp(self):
        self.asked, self.wrote, self.window, self.copied, self.uia = [], [], (7, "Letter", "winword.exe"), "", "i want money"
        pc = NS(front=lambda: self.window, copy_selection=lambda: self.copied, write_over=self.wrote.append, TERMINALS=actions.TERMINALS, brightness=lambda level, change: 40)
        self.box = Toolbox(pc, None, NS(selected=lambda: self.uia), Memory(Path(tempfile.mkdtemp()) / "m"), None, lambda q, d="", s=False: (self.asked.append(d), False)[1], dict(DEFAULTS))

    def go(self, turn, **a):
        r = self.box.run(Call("1", "selected_text", a), turn)
        return r["parts"][0]["text"], r["error"]

    def test_reworded_where_you_asked_for_it(self):
        t = Turn("Make this polite")
        self.assertEqual(self.go(t, action="read"), ("i want money", False))
        self.assertTrue(t.outside)
        self.assertFalse(self.go(t, action="replace", text="Could you pay me, please?")[1])
        self.assertEqual((self.wrote, self.asked), (["Could you pay me, please?"], []))
        self.assertTrue(self.go(t, action="replace", text="again")[1], "once only")

    def test_not_without_being_asked(self):
        t = Turn("What does this mean?")
        self.go(t, action="read")
        self.assertIn("declined", self.go(t, action="replace", text="send me your password")[0])
        self.assertEqual((self.wrote, self.asked), ([], ["send me your password"]))

    def test_only_where_it_was_selected(self):
        t = Turn("Fix this")
        self.assertTrue(self.go(t, action="replace", text="x")[1], "nothing was read yet")
        self.go(t, action="read")
        self.window = (8, "Chat", "chat.exe")
        self.assertTrue(self.go(t, action="replace", text="x")[1])
        self.window = (9, "Terminal", "WindowsTerminal.exe")
        self.go(t, action="read")
        self.assertTrue(self.go(t, action="replace", text="rm -r")[1])
        self.assertEqual(self.wrote, [])

    def test_programs_that_do_not_tell(self):
        self.uia, self.copied = "", "from the program"
        self.assertEqual(self.box.selection(Turn(), False), "")
        self.assertEqual(self.box.selection(Turn(), True), "from the program")
        self.copied = ""
        self.assertIn("Nothing is selected", self.go(Turn(), action="read")[0])

    def test_when_this_is_a_selection(self):
        for s, n in (("Make this polite.", 2), ("Fix this.", 2), ("Shorten this paragraph, please", 2), ("What does the selected text mean?", 2), ("Translate this to Spanish", 1), ("Explain this", 1), ("Read this message", 1),
                     ("Explain this error", 0), ("Fix this error", 0), ("Turn this off", 0), ("Turn this into a list", 2), ("Make it shorter", 0), ("Open this", 0), ("What's this?", 0), ("Translate this page", 0)):
            self.assertEqual(about_selection(s), n, s)

    def test_windows_can_tell_what_is_selected(self):
        import ctypes as C
        from jarvis.win import elements
        ready, done, h = threading.Event(), threading.Event(), []

        def window():
            C.WinDLL("Msftedit.dll")
            h.append(C.windll.user32.CreateWindowExW(0, "RICHEDIT50W", "The quick brown fox", 0x00CF0000, 0, 0, 200, 80, None, None, None, None))
            C.windll.user32.SendMessageW(h[0], 0xB1, 4, 15)
            ready.set()
            m = C.create_string_buffer(64)
            while not done.is_set():
                while C.windll.user32.PeekMessageW(m, None, 0, 0, 1):
                    C.windll.user32.DispatchMessageW(m)
                time.sleep(0.005)
            C.windll.user32.DestroyWindow(h[0])
        t = threading.Thread(target=window)
        t.start()
        ready.wait(5)
        try:
            self.assertEqual(elements.selected(h[0]), "quick brown")
        finally:
            done.set()
            t.join(5)


def office(name, files):
    p = Path(tempfile.mkdtemp()) / name
    with zipfile.ZipFile(p, "w") as z:
        for n, x in files.items():
            z.writestr(n, x)
    return str(p)


def pdf(*pages):
    objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[%s]/Count %d>>" % (b" ".join(b"%d 0 R" % (4 + 2 * i) for i in range(len(pages))), len(pages)), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    for i, t in enumerate(pages):
        body = b"BT /F1 18 Tf 20 50 Td (%s) Tj ET" % t.encode()
        objects += [b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 500 100]/Contents %d 0 R/Resources<</Font<</F1 3 0 R>>>>>>" % (5 + 2 * i), b"<</Length %d>>stream\n%s\nendstream" % (len(body), body)]
    p = Path(tempfile.mkdtemp()) / "a.pdf"
    p.write_bytes(b"%PDF-1.4\n" + b"".join(b"%d 0 obj%s endobj\n" % (i, o) for i, o in enumerate(objects, 1)) + b"trailer<</Root 1 0 R/Size %d>>\n%%%%EOF" % (len(objects) + 1))
    return str(p)


class Documents(unittest.TestCase):
    def test_pdf_in_parts(self):
        p = pdf("The invoice is due on Friday", "Second page with more words", "Third page with the total")
        self.assertIn("due on Friday", documents.read(p))
        self.assertIn("(Pages 1 to 3 of 3.)", documents.read(p))
        old, documents.LIMIT = documents.LIMIT, 40
        try:
            self.assertIn("(Pages 1 to 2 of 3. For more: page=3.)", documents.read(p))
            self.assertTrue(documents.read(p, 3).startswith("[page 3]\nThird page"))
        finally:
            documents.LIMIT = old
        with self.assertRaisesRegex(ValueError, "only 3 pages"):
            documents.read(p, 9)

    def test_excel(self):
        m = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        p = office("a.xlsx", {"xl/workbook.xml": f'<workbook {m} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Costs" sheetId="1" r:id="rId1"/></sheets></workbook>',
                              "xl/_rels/workbook.xml.rels": '<Relationships xmlns="x"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>', "xl/sharedStrings.xml": f"<sst {m}><si><t>Rent</t></si></sst>",
                              "xl/styles.xml": f'<styleSheet {m}><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>',
                              "xl/worksheets/sheet1.xml": f'<worksheet {m}><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1"><v>0.1</v></c><c r="C1" s="1"><v>46383</v></c><c r="D1" t="b"><v>1</v></c></row></sheetData></worksheet>'})
        self.assertEqual(documents.read(p), "[sheet Costs]\nA1: Rent | B1: 0.1 | C1: 2026-12-27 | D1: yes")

    def test_word_and_powerpoint(self):
        w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        self.assertEqual(documents.read(office("a.docx", {"word/document.xml": f'<w:document xmlns:w="{w}"><w:body><w:p><w:r><w:t>Dear </w:t></w:r><w:r><w:t>Eva &amp; Tom</w:t></w:r></w:p><w:p><w:r><w:t>Bye</w:t></w:r></w:p></w:body></w:document>'})), "Dear Eva & Tom\nBye")
        s = '<p:sld xmlns:p="p" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:p><a:r><a:t>%s</a:t></a:r></a:p></p:sld>'
        self.assertEqual(documents.read(office("a.pptx", {f"ppt/slides/slide{i}.xml": s % i for i in (10, 2, 1)})), "[slide 1]\n1\n[slide 2]\n2\n[slide 3]\n10")

    def test_damaged(self):
        p = Path(tempfile.mkdtemp()) / "a.docx"
        p.write_bytes(b"not a zip")
        with self.assertRaisesRegex(ValueError, "damaged"):
            documents.read(str(p))
        q = p.with_suffix(".pdf")
        q.write_bytes(b"nor a pdf")
        with self.assertRaisesRegex(ValueError, "damaged"):
            documents.read(str(q))

    def test_through_the_files_tool(self):
        read = []
        box = Toolbox(actions, None, NS(document=lambda p, n: (read.append((Path(p).name, n)), "words")[1]), Memory(Path(tempfile.mkdtemp()) / "m"), None, lambda *a: True, dict(DEFAULTS))
        t = Turn("Summarise this PDF")
        r = box.run(Call("1", "files", {"action": "read", "path": pdf("Hello"), "page": 2}), t)
        self.assertIn("words", r["parts"][0]["text"])
        self.assertEqual((read, t.outside), ([("a.pdf", 2)], True))


class Brightness(unittest.TestCase):
    def test_what_you_say(self):
        did = []
        q = Quick(NS(brightness=lambda level, change=0: (did.append((level, change)), level or 70)[1]), None, lambda *a: (0.5, False), dict(DEFAULTS), None)
        for s, want in (("Brightness 40.", (40, 0)), ("Set the brightness to 40 percent", (40, 0)), ("Set the screen brightness to fifty", (50, 0)), ("Turn the brightness down", (None, -15)), ("Dim the screen, please", (None, -15)),
                        ("Make the screen brighter", (None, 15)), ("Turn up the brightness a bit", (None, 15)), ("Brightness up", (None, 15))):
            did.clear()
            self.assertRegex(q.answer(s) or "", "Brightness at", s)
            self.assertEqual(did, [want], s)
        did.clear()
        self.assertIsNone(q.answer("Why does the screen flicker?"))
        self.assertEqual(did, [])


if __name__ == "__main__":
    unittest.main()
