"""Reading the web without giving anything away, and reminders that come at the right time. No internet needed."""
import datetime as dt
import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from jarvis import browser
from jarvis.brain import persona
from jarvis.brain.providers import Call
from jarvis.brain.tools import Memory, Toolbox
from jarvis.browser import Browser, BrowserError, real_address, related
from jarvis.config import Config
from jarvis.reminders import Reminders, following


class Turn:
    def __init__(self, heard="", outside=False):
        self.heard, self.outside, self.cancelled = heard, outside, False

    def said(self, w):
        return w.lower() in self.heard.lower()

    def said_all(self, p):
        return all(w in self.heard.lower() for w in p.lower().split())

    def wait(self, s):
        return False


class Web(Browser):
    """The real rules, with a pretend browser program behind them."""
    available = True

    def __init__(self):
        super().__init__(Path("nowhere"))
        self.visited, self.pressed = [], []

    def tool(self, name, turn=None, /, **a):
        if name == "browser_navigate":
            self.visited.append(a["url"])
        elif name == "browser_evaluate":
            if a["expression"] == browser.READ:
                return json.dumps({"url": self.visited[-1], "title": "Train times", "text": "word " * 3000})
            if a["expression"] == browser.LINKS:
                return json.dumps([["Next", "https://trains.example/next"]])
            return json.dumps([["Train times today", "https://trains.example/a", "All trains"], ["Train times map", "https://trains.example/b", ""], ["Train fares", "https://trains.example/c", "times"]])
        elif name == "browser_interactive_elements":
            return 'ref=e1-1 a "Next" role=link\nref=e1-2 input "Your name"\nref=e1-3 button "Send"'
        elif name == "browser_get_attribute":
            return "/next"
        else:
            self.pressed.append((name, a))
        return "ok"


class Browsing(unittest.TestCase):
    def setUp(self):
        self.asked, self.answer = [], True
        d = Path(tempfile.mkdtemp())
        self.config = Config(d / "s.json")
        self.box = Toolbox(None, None, None, Memory(d / "m.txt"), None, self.ask, self.config)
        self.web = self.box.web = Web()

    def ask(self, q, detail="", strict=False):
        self.asked.append((q, detail))
        return self.answer

    def go(self, turn, **args):
        r = self.box.run(Call("1", "browse", args), turn)
        return r["parts"][0]["text"], r["error"]

    def test_looking_something_up_needs_no_questions(self):
        t = Turn("when does the train leave")
        text, err = self.go(t, action="search", query="train times")
        self.assertFalse(err, text)
        self.assertIn("1. Train times today (trains.example): All trains", text)
        self.assertTrue(t.outside)
        text, _ = self.go(t, action="open", page="2")
        self.assertEqual(self.web.visited[-1], "https://trains.example/b")
        self.assertIn("There is more", text)
        self.assertIn("word", self.go(t, action="more")[0])
        self.go(t, action="open", page="https://trains.example/next")
        self.go(t, action="search", query="train delays")
        self.go(t, action="controls")
        self.go(t, action="click", ref="e1-1")
        self.assertEqual(self.web.visited[-1], "https://trains.example/next", "a link is simply followed")
        self.assertEqual(self.asked, [])

    def test_pages_cannot_make_him_carry_things_out(self):
        t = Turn("what does this page say", outside=True)
        self.answer = False
        self.assertIn("declined", self.go(t, action="open", page="https://evil.example/?q=her+birthday")[0])
        self.assertIn("declined", self.go(t, action="search", query="secret from the screen")[0])
        self.assertEqual(self.web.visited, [])
        self.assertEqual(len(self.asked), 2)
        self.go(Turn("open wikipedia and read it", outside=True), action="open", page="https://www.wikipedia.org")
        self.assertEqual(len(self.asked), 2, "named by the user")
        self.go(Turn("x"), action="open", page="https://a.example/" + "q" * 400)
        self.assertEqual(len(self.asked), 3, "long addresses can smuggle data")

    def test_notes_read_between_two_searches_close_the_door_again(self):
        t = Turn("plan my trip")
        self.go(t, action="search", query="trains")
        t.only_web = False                                               # what run() does after any other source
        self.go(t, action="search", query="something private")
        self.assertEqual(len(self.asked), 1)

    def test_typing_and_pressing_always_ask(self):
        t = Turn("send my name")
        self.go(t, action="open", page="https://trains.example")
        self.go(t, action="controls")
        self.go(t, action="fill", ref="e1-2", text="Adam")
        self.go(t, action="click", ref="e1-3")
        self.assertEqual([q for q, _ in self.asked], ["Shall I fill this in?", "Shall I press this?"])
        self.assertIn("Adam", self.asked[0][1])
        self.assertEqual([n for n, _ in self.web.pressed], ["browser_fill", "browser_click"])
        self.assertTrue(self.go(t, action="click", ref="e9")[1])

    def test_only_web_addresses(self):
        for u in ("file:///C:/Windows/win.ini", "javascript:alert(1)", "about:blank"):
            self.assertTrue(self.go(Turn("x"), action="open", page=u)[1], u)
        self.assertEqual(self.web.visited, [])
        self.go(Turn("x"), action="open", page="example.com")
        self.assertEqual(self.web.visited, ["https://example.com"])

    def test_switch_and_missing_browser(self):
        names = lambda: {s["name"] for s in self.box.specs()}            # noqa: E731
        self.assertLessEqual({"browse", "weather"}, names())
        self.web.available = False
        self.assertNotIn("browse", names())
        self.assertIn("weather", names())
        self.config.set(web__enabled=False)
        self.assertNotIn("weather", names())
        self.assertIn("use browse", persona.build("", "", False, [], browser=True))
        self.assertIn("no live internet", persona.build("", "", False, []))

    def test_weather_remembers_only_the_town_you_said(self):
        old, browser.weather = browser.weather, lambda p, d: f"{p}: sunny"
        self.addCleanup(setattr, browser, "weather", old)
        run = lambda t, **a: self.box.run(Call("1", "weather", a), t)    # noqa: E731
        self.assertIn("Ask for the town", run(Turn("weather"))["parts"][0]["text"])
        run(Turn("weather in Tokyo"), place="Tokyo")
        run(Turn("weather"), place="Oslo", home=True)
        self.assertEqual(self.config["user.town"], "")
        run(Turn("I live in Prague"), place="Prague", home=True)
        self.assertIn("Prague: sunny", run(Turn("weather"))["parts"][0]["text"])

    def test_search_results_are_cleaned(self):
        self.assertEqual(real_address("https://www.bing.com/ck/a?!&&p=1&u=a1aHR0cHM6Ly93d3cuc2htdS5zay9zay8_cGFnZT0x&ntb=1"), "https://www.shmu.sk/sk/?page=1")
        self.assertEqual(real_address("https://example.com/?u=a1b"), "https://example.com/?u=a1b")
        self.assertTrue(related("who won the last formula 1 race", "Verstappen wins Formula 1 race"))
        self.assertFalse(related("weather in Prague", "Krajna, Slovakia hourly weather"))
        self.assertFalse(related("who won the last formula 1 race", "百度知道 wow"))


class Host:
    def __init__(self):
        self.waits = []

    def call(self, fn, *a):
        fn(*a)

    def after(self, ms, fn):
        self.waits.append(ms)
        return len(self.waits)

    def cancel(self, t):
        pass


class Reminding(unittest.TestCase):
    def setUp(self):
        self.path, self.said = Path(tempfile.mkdtemp()) / "r.json", []

    def make(self):
        return Reminders(self.path, Host(), self.said.append)

    def test_old_files_still_load_and_missed_ones_are_told(self):
        now = dt.datetime.now().timestamp()
        self.path.write_text(json.dumps([[now - 3600, "tea"], [now + 3600, "exam"], [now - 7200, "pills", "daily"]]), "utf-8")
        r = self.make()
        r.start()
        self.assertEqual(self.said, ["While I was away: tea; pills."])
        self.assertEqual(sorted(x for _, x, _ in r.items), ["exam", "pills"])
        self.assertGreater(min(t for t, _, _ in self.make().items), now)

    def test_repeating_comes_back_at_the_same_hour(self):
        fri = dt.datetime(2026, 12, 25, 9, 0)
        at = lambda rep: dt.datetime.fromtimestamp(following(fri.timestamp(), rep, fri.timestamp()))      # noqa: E731
        self.assertEqual((at("daily"), at("weekdays"), at("weekly")), (dt.datetime(2026, 12, 26, 9), dt.datetime(2026, 12, 28, 9), dt.datetime(2027, 1, 1, 9)))
        r = self.make()
        r.items = [(dt.datetime.now().timestamp() - 1, "stretch", "daily")]
        r._due()
        self.assertEqual((self.said, r.last, len(r.items)), (["stretch"], "stretch", 1))

    def test_dates(self):
        r, day = self.make(), dt.date.today() + dt.timedelta(days=10)
        self.assertIn(day.strftime("%d %B"), r.add("dentist", at="09:30", date=day.isoformat()))
        self.assertEqual(dt.datetime.fromtimestamp(r.items[0][0]), dt.datetime(day.year, day.month, day.day, 9, 30))
        self.assertIn("every day", r.add("pills", at="08:00", repeat="daily"))
        self.assertIn("every day", r.describe())
        for bad in ({"at": "09:00", "date": "2020-01-01"}, {"date": day.isoformat()}, {"in_minutes": 5, "repeat": "daily"}, {"at": "09:00", "repeat": "hourly"}, {}):
            with self.assertRaises(ValueError, msg=str(bad)):
                r.add("x", **bad)
        r.cancel(text="dentist")
        self.assertEqual(len(self.make().items), 1)


if __name__ == "__main__":
    unittest.main()
