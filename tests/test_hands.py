"""Working in programs with the mouse: what your order covers, what is still asked, and what stops him."""
import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from jarvis.brain.brain import Brain
from jarvis.brain.providers import Call, Done
from jarvis.brain.tools import Memory, Toolbox
from jarvis.config import DEFAULTS

CONTROLS = [["field", "Name", 100, 100, 200, 20, True, False], ["field", "Password", 100, 130, 200, 20, True, True], ["button", "Next page", 100, 200, 80, 20, True, False], ["button", "Send", 200, 200, 80, 20, True, False],
            ["button", "Buy now", 300, 200, 80, 20, True, False], ["button", "Undo", 400, 200, 80, 20, False, False], ["button", "Odstrániť", 500, 200, 80, 20, True, False], ["document", "", 0, 300, 900, 500, True, False]]


class Turn:
    def __init__(self, heard="", outside=False):
        self.heard, self.outside, self.cancelled = heard, outside, False

    def said(self, w):
        return w.lower() in self.heard.lower()

    def said_all(self, p):
        return all(w in self.heard.lower() for w in p.lower().split())

    def wait(self, s):
        return self.cancelled


class Mouse:
    def __init__(self):
        self.at, self.done, self.ours = (0, 0), [], False

    def position(self):
        return self.at

    def is_ours(self, x, y):
        return self.ours

    def click(self, x, y, button="left", times=1):
        self.at = (x, y)
        self.done.append((button, times, x, y))

    def scroll(self, x, y, n):
        self.at = (x, y)
        self.done.append(("scroll", n))

    def drag(self, *a):
        self.at = a[2:]
        self.done.append(("drag", *a))


class PC:
    exe = "editor.exe"

    def __init__(self):
        self.keys = []

    def front(self):
        return 7, "Letter", self.exe

    def middle(self, h):
        return 450, 450

    def press(self, k):
        self.keys.append(k)

    def type_text(self, t, enter=False):
        self.keys.append((t, enter))


class Helper:
    focus = ["field", "Name", False]

    def controls(self, h):
        return [list(c) for c in CONTROLS]

    def element_at(self, x, y):
        return next(([c[0], c[1], c[7]] for c in CONTROLS if c[2] <= x < c[2] + c[4] and c[3] <= y < c[3] + c[5]), ["other", "", False])

    def focused(self):
        return self.focus


class Eyes:
    frame = None


class Hands(unittest.TestCase):
    def setUp(self):
        self.asked, self.answer, self.pc, self.values, self.eyes = [], True, PC(), dict(DEFAULTS), Eyes()
        self.box = Toolbox(self.pc, self.eyes, Helper(), Memory(Path(tempfile.mkdtemp()) / "m.txt"), None, self.ask, self.values)
        self.mouse = self.box.hands.mouse = Mouse()

    def ask(self, q, detail="", strict=False):
        self.asked.append((q, detail, strict))
        return self.answer

    def go(self, turn, tool="control", **a):
        r = self.box.run(Call("1", tool, a), turn)
        return r["parts"][0]["text"], r["error"]

    def ref(self, turn, name):
        self.go(turn, action="controls")
        return next(r for r, c in self.box.hands.controls.items() if c[1] == name)

    def test_an_order_is_enough(self):
        t = Turn("type Adam in the name field and go to the next page")
        self.assertFalse(self.go(t, action="fill", ref=self.ref(t, "Name"), text="Adam")[1])
        text, err = self.go(t, action="click", ref=self.ref(t, "Next page"))
        self.assertFalse(err, text)
        self.assertIn("Clicked Next page.\nWindow in front: Letter", text)
        self.go(t, action="scroll", direction="up", amount=3)
        self.assertEqual(self.mouse.done, [("left", 1, 200, 110), ("left", 1, 140, 210), ("scroll", 3)])
        self.assertEqual(self.pc.keys, ["ctrl+a", ("Adam", False)])
        self.assertEqual(self.asked, [])

    def test_refs_last_as_long_as_the_thing_itself(self):
        t = Turn("click next page")
        ref = self.ref(t, "Next page")
        self.go(t, action="scroll")
        self.assertFalse(self.go(t, action="click", ref=ref)[1])
        CONTROLS[2][2] += 50                                             # it has moved, so it is something new
        self.addCleanup(CONTROLS[2].__setitem__, 2, 100)
        self.go(t, action="controls")
        self.assertIn("out of date", self.go(t, action="click", ref=ref)[0])

    def test_several_steps_at_once(self):
        t = Turn("type Adam in the name field, go to the next page and send it")
        name, nxt, send = (self.ref(t, n) for n in ("Name", "Next page", "Send"))
        self.answer = False
        text, _ = self.go(t, steps=[{"action": "fill", "ref": name, "text": "Adam"}, {"action": "click", "ref": nxt}, {"action": "click", "ref": send}, {"action": "click", "ref": nxt}])
        self.assertIn("Clicked Next page. The user declined the next step.", text)
        self.assertEqual(len(self.mouse.done), 2, "nothing after a refusal")
        text, _ = self.go(t, steps=[{"action": "click", "ref": nxt}, {"action": "click", "ref": "c99"}, {"action": "click", "ref": nxt}])
        self.assertIn("Then it stopped", text)
        self.assertEqual(len(self.mouse.done), 3)

    def test_when_the_window_is_read_in_advance(self):
        from jarvis.brain.hands import points_at_window
        for s in ("Click save", "Jarvis, type hello in the box", "Could you scroll down and click next?", "Turn on dark mode", "Check the second box"):
            self.assertTrue(points_at_window(s), s)
        for s in ("How do I click this?", "What's the weather?", "Open Chrome", "Remind me to call Eva", "Make me a small snake game in Python and check that it runs", "Install that repo and check the result"):
            self.assertFalse(points_at_window(s), s)

    def test_without_an_order_he_asks_once(self):
        for heard in ("What does this page say?", "How do I change the font?", "Can you explain this menu?"):
            self.asked.clear()
            t = Turn(heard)
            self.go(t, action="controls")
            self.go(t, action="click", ref=self.ref(t, "Next page"))
            self.assertEqual([q for q, _, _ in self.asked], ["Shall I use the mouse and keyboard for this?"], heard)
        self.answer, before = False, len(self.mouse.done)
        self.assertIn("declined", self.go(Turn("what is this"), action="scroll")[0])
        self.assertEqual(len(self.mouse.done), before)

    def test_clicks_with_consequences_are_asked(self):
        self.answer = False
        t = Turn("fill in the form")
        for name in ("Send", "Odstrániť", "Buy now"):
            self.assertIn("declined", self.go(t, action="click", ref=self.ref(t, name))[0], name)
        self.assertEqual([s for _, _, s in self.asked], [False, False, True], "what costs money needs a click")
        self.assertEqual(self.mouse.done, [])
        self.go(Turn("click send"), action="click", ref=self.ref(Turn("click send"), "Send"))
        self.assertEqual(len(self.asked), 3, "ordered by name")
        t = Turn("click buy now")
        self.go(t, action="click", ref=self.ref(t, "Buy now"))
        self.assertEqual(len(self.asked), 4, "money is asked about even then")

    def test_a_wrong_description_does_not_help(self):
        """Position clicks are checked against what Windows says is there, not only what the AI says."""
        self.answer, self.eyes.frame = False, (0, 0, 1000, 1000)
        t = Turn("click the thing")
        self.assertIn("declined", self.go(t, action="click", x=240, y=210, what="harmless picture")[0])
        self.assertIn("Send", self.asked[0][1])
        self.assertIn("declined", self.go(t, action="click", x=900, y=900, what="Delete account")[0])
        self.assertEqual(self.mouse.done, [])

    def test_positions_need_a_picture_and_follow_it(self):
        t = Turn("click the red dot")
        self.assertTrue(self.go(t, action="click", x=500, y=500, what="dot")[1])
        self.eyes.frame = (2000, 100, 1000, 500)
        self.go(t, action="click", x=500, y=500, what="dot")
        self.assertEqual(self.mouse.done, [("left", 1, 2500, 350)])
        self.assertTrue(self.go(t, action="click", x=1500, y=5, what="dot")[1])

    def test_he_cannot_press_his_own_buttons(self):
        t = Turn("click next page")
        ref = self.ref(t, "Next page")
        self.mouse.ours = True
        self.assertIn("belongs to JARVIS", self.go(t, action="click", ref=ref)[0])
        self.assertEqual(self.mouse.done, [])

    def test_passwords_and_greyed_out(self):
        t = Turn("fill in my password and click undo")
        self.assertIn("password field", self.go(t, action="fill", ref=self.ref(t, "Password"), text="x")[0])
        self.assertIn("greyed out", self.go(t, action="click", ref=self.ref(t, "Undo"))[0])
        self.box.helper.focus = ["field", "Password", True]
        self.assertIn("password field", self.go(t, "type_text", text="hunter2")[0])
        self.assertEqual((self.mouse.done, self.pc.keys), ([], []))

    def test_taking_the_mouse_or_the_key_stops_him(self):
        t = Turn("click next page")
        self.go(t, action="click", ref=self.ref(t, "Next page"))
        self.mouse.at = (600, 600)
        self.assertIn("taken the mouse", self.go(t, action="scroll")[0])
        self.assertEqual(len(self.mouse.done), 1)
        self.go(t, action="scroll")
        self.assertEqual(len(self.asked), 1, "going on needs a yes")
        t.cancelled = True
        self.assertTrue(self.go(t, action="scroll")[1])

    def test_typing_during_a_request(self):
        t = Turn("write hello world in the letter")
        self.go(t, action="controls")
        self.go(t, "type_text", text="hello world")
        self.go(t, "press_keys", keys="ctrl+a")
        self.assertEqual(self.asked, [])
        for tool, a in (("type_text", {"text": "x", "press_enter": True}), ("type_text", {"text": "a\nb"}), ("press_keys", {"keys": "space"}), ("press_keys", {"keys": "enter"}), ("press_keys", {"keys": "win+r"})):
            self.asked.clear()
            self.go(t, tool, **a)
            self.assertEqual(len(self.asked), 1, a)
        self.pc.exe = "WindowsTerminal.exe"
        self.asked.clear()
        self.go(t, "press_keys", keys="ctrl+v")
        self.go(t, "type_text", text="format c:", press_enter=True)
        self.assertEqual(len(self.asked), 2, "a terminal is no way around the PowerShell question")

    def test_searching_needs_no_question(self):
        t = Turn("search for lofi music on youtube")
        self.go(t, action="controls")
        self.box.helper.focus = ["combobox", "Hľadať", False]
        self.go(t, "type_text", text="lofi music", press_enter=True)
        self.assertEqual(self.asked, [])
        self.go(t, "type_text", text="secret from the page", press_enter=True)
        self.assertEqual(len(self.asked), 1)

    def test_drag_always_asks_and_switches_work(self):
        self.eyes.frame = (0, 0, 1000, 1000)
        self.go(Turn("drag it there"), action="drag", x=10, y=10, to_x=500, to_y=500)
        self.assertEqual(self.asked[0][0], "Shall I drag this?")
        for k in ("actions.enabled", "vision.enabled"):
            self.values[k] = False
            self.assertNotIn("control", {s["name"] for s in self.box.specs()})
            self.values[k] = True

    def test_long_jobs_are_possible_and_stay_small(self):
        class Service:
            n, link = 0, type("Link", (), {"patience": 1})

            def stream(s, system, messages, tools):
                s.n += 1
                call = {"id": str(s.n), "name": "control", "args": {"action": "scroll"}}
                yield Call(**call) if s.n <= 20 else None
                yield Done("tools" if s.n <= 20 else "end", {"role": "assistant", "text": "", "calls": [call] if s.n <= 20 else []})
        t = Turn("scroll to the end")
        t.searched = False
        b = Brain(Service(), "x", lambda: "", self.box)
        b.ask([{"t": "text", "text": "go"}], t, lambda s: None, lambda s: None)
        self.assertEqual(len(self.mouse.done), 20)
        lists = [r["parts"][0]["text"] for m in b.messages if m["role"] == "tool" for r in m["results"]]
        self.assertEqual([x.count("\n") > 1 for x in lists], [False] * 19 + [True])


if __name__ == "__main__":
    unittest.main()
