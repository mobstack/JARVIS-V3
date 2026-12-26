import sys, threading, time, unittest
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "app"), str(Path(__file__).resolve().parent)]
from jarvis.brain import persona
from jarvis.brain.brain import Brain, BrainError, Interrupted, friendly, rehearse
from jarvis.brain.net import HttpError
from jarvis.brain.providers import create
from jarvis.brain.speakable import Chunker, speakable
from mock_ai import MockAI

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 400


class Turn:
    def __init__(self):
        self.cancelled, self.outside, self._e = False, False, threading.Event()

    def wait(self, s):
        return self._e.wait(s)


class Box:
    def __init__(self):
        self.calls = []

    def specs(self):
        return [{"name": "look_at_screen", "description": "see", "schema": {"type": "object", "properties": {}}}, {"name": "volume", "description": "v", "schema": {"type": "object", "properties": {"level": {"type": "integer"}}}}]

    def run(self, c, turn):
        self.calls.append((c.name, c.args))
        parts = [{"t": "text", "text": "Volume is 30 percent."}] if c.name == "volume" else [{"t": "text", "text": "The screen now:"}, {"t": "image", "media": "image/jpeg", "data": JPEG}]
        return {"id": c.id, "name": c.name, "parts": parts}


def script(text, req):
    last = req["messages"][-1]
    answered = last["role"] == "tool" or isinstance(last["content"], list) and any(p.get("type") == "tool_result" for p in last["content"]) or "picture requested" in text
    if answered:
        return "It means the module is missing. Install it with pip."
    if "volume" in text:
        return ["One moment.", ("volume", {"level": 30}), ("look_at_screen", {})]
    if "error" in text:
        return [("look_at_screen", {})]
    if "long" in text:
        return "This is a sentence that goes on. " * 60
    return "Good evening, sir. All is well."


class Providers(unittest.TestCase):
    def setUp(self):
        self.server = MockAI(script)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def brain(self, name, key="test-key"):
        self.box = Box()
        p = create(name, self.server.url, "test-model", key, "low", True)
        return Brain(p, "Claude" if name == "anthropic" else "OpenAI", lambda: "You are JARVIS.", self.box)

    def ask(self, b, text, turn=None):
        heard = []
        return b.ask([{"t": "text", "text": text}], turn or Turn(), heard.append, lambda s: None), "".join(heard)

    def test_conversation_with_tools_and_pictures(self):
        for name in ("anthropic", "openai"):
            with self.subTest(name):
                b = self.brain(name)
                self.assertEqual(self.ask(b, "hello")[0], "Good evening, sir. All is well.")
                self.assertIn("module is missing", self.ask(b, "why this error?")[0])
                self.assertEqual(self.box.calls, [("look_at_screen", {})])
                full, heard = self.ask(b, "set the volume and look")
                self.assertEqual([c[0] for c in self.box.calls[1:]], ["volume", "look_at_screen"])
                self.assertEqual(self.box.calls[1][1], {"level": 30})
                self.assertIn("One moment.\nIt means", heard)
                self.ask(b, "hello again")                                        # history with thinking, calls, results and pictures stays valid
                pictures = sum(1 for m in b.messages for p in (m.get("parts") or [q for r in m.get("results", []) for q in r["parts"]]) if p["t"] == "image")
                self.assertEqual(pictures, 1, "older pictures are dropped")

    def test_long_conversations_stay_valid_and_small(self):
        for name in ("anthropic", "openai"):
            b = self.brain(name)
            for i in range(30):
                self.ask(b, "why this error?" if i % 3 == 0 else "hello")
            self.assertLessEqual(len(b.messages), 44)
            self.assertEqual(b.messages[0]["role"], "user")

    def test_switching_provider_keeps_the_conversation(self):
        a = self.brain("anthropic")
        self.ask(a, "set the volume and look")
        o = self.brain("openai")
        o.messages = a.messages
        for m in o.messages:                                                      # the mock insists on Gemini signatures only for its own calls
            m.pop("raw", None) if m["role"] == "assistant" and m.get("raw", {}).get("kind") != "openai" else None
        o.messages = [m for m in o.messages if m["role"] == "user" or m["role"] == "assistant" and not m.get("calls")]
        self.assertTrue(self.ask(o, "hello")[0])

    def test_interrupting_is_instant_and_harmless(self):
        for name in ("anthropic", "openai"):
            b = self.brain(name)
            self.server.delay = 0.05
            turn, got = Turn(), []

            def stop():
                time.sleep(0.4)
                turn.cancelled = True
                self.t = time.perf_counter()
                b.provider.link.abort()

            threading.Thread(target=stop).start()
            with self.assertRaises(Interrupted):
                b.ask([{"t": "text", "text": "a long story"}], turn, got.append, lambda s: None)
            self.assertLess(time.perf_counter() - self.t, 0.25)
            self.assertTrue(got)
            self.server.delay = 0
            self.assertEqual(self.ask(b, "hello")[0], "Good evening, sir. All is well.")

    def silent(self):
        """A service that takes the request and never answers."""
        import socket
        s = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(s.close)
        return Brain(create("custom", f"http://127.0.0.1:{s.getsockname()[1]}", "m", "k"), "The AI", lambda: "x", Box()), s

    def test_a_silent_service_can_be_interrupted(self):
        for warm in (False, True):
            b, _ = self.silent()
            if warm:
                b.warm()
            turn, ended = Turn(), []

            def ask():
                try:
                    b.ask([{"t": "text", "text": "hello"}], turn, lambda s: None, lambda s: None)
                except Interrupted:
                    ended.append(time.perf_counter())
            t = threading.Thread(target=ask, daemon=True)
            t.start()
            time.sleep(0.4)
            turn.cancelled, now = True, time.perf_counter()
            b.provider.link.abort()
            t.join(3)
            self.assertTrue(ended, "still waiting: the next question would be stuck behind this one")
            self.assertLess(ended[0] - now, 0.3)

    def test_a_silent_service_is_asked_twice_and_then_given_up(self):
        from jarvis.brain import brain
        b, _ = self.silent()
        b.provider.link.patience, slow, brain.SLOW = 0.4, brain.SLOW, 0.1
        self.addCleanup(setattr, brain, "SLOW", slow)
        shown, t = [], time.perf_counter()
        with self.assertRaises(TimeoutError):
            b.ask([{"t": "text", "text": "hello"}], Turn(), lambda s: None, shown.append)
        self.assertLess(time.perf_counter() - t, 2)
        self.assertEqual(shown, ["Still waiting for The AI"] * 2)
        self.assertEqual(b.provider.link.patience, 0.4)
        self.assertEqual(b.messages, [])

    def test_errors_become_plain_words(self):
        for key, fail, kind in (("wrong", None, "key"), ("test-key", (400, "invalid_request_error", "Your credit balance is too low to access the API."), "billing"),
                                ("test-key", (404, "not_found_error", "model: nope"), "model")):
            b = self.brain("anthropic", key)
            self.server.fail = [fail] if fail else []
            with self.assertRaises(Exception) as c:
                self.ask(b, "hello")
            self.assertEqual(friendly(c.exception, "Claude").kind, kind)
            self.assertEqual(b.messages, [], "a failed exchange leaves no trace")
        self.assertEqual(friendly(ConnectionRefusedError(), "Claude").kind, "network")

    def test_brief_overload_is_retried(self):
        b = self.brain("anthropic")
        self.server.fail = [(529, "overloaded_error", "Overloaded"), (429, "rate_limit_error", "slow down")]
        self.assertTrue(self.ask(b, "hello")[0])
        self.assertEqual(len(self.server.requests), 3)

    def test_refused_features_are_dropped(self):
        b = self.brain("anthropic")
        self.assertIn("web_search_20250305", str(b.provider.body("s", [{"role": "user", "parts": [{"t": "text", "text": "x"}]}], [{"name": "a", "description": "b", "schema": {}}], 10)))
        self.server.fail = [(400, "invalid_request_error", "web search is not enabled for this organization")]
        self.assertTrue(self.ask(b, "hello")[0])
        self.assertNotIn("web_search", str(self.server.requests[-1][2]["tools"]))

    def test_rehearsal_finds_problems_before_a_conversation_does(self):
        from jarvis.brain.tools import SPECS
        for name in ("anthropic", "openai", "gemini"):
            service = self.brain(name).provider
            self.assertTrue(rehearse(service, persona.build("", "sir", False, []), SPECS, JPEG), name)
            service.check = lambda: None                              # only the conversation itself is made to fail below
            self.server.fail = [(400, "invalid_request_error", "this model does not support image input")]
            self.assertFalse(rehearse(service, "x", SPECS, JPEG), name)
            self.server.fail = [(400, "invalid_request_error", "bad schema")] * 2
            with self.assertRaises(HttpError):
                rehearse(service, "x", SPECS, JPEG)
            self.server.fail = []

    def test_model_names_may_be_written_the_normal_way(self):
        for name, typed, exact in (("gemini", " Gemini 3.1 Flash-Lite ", "gemini-3.1-flash-lite"), ("anthropic", "Claude Haiku 5.5", "claude-haiku-5-5"), ("openai", "gpt-6-luna", "gpt-6-luna"), ("gemini", "", "gemini-3.8-flash")):
            self.assertEqual(create(name, self.server.url, typed, "k").model, exact)

    def test_key_check_and_unencrypted_addresses(self):
        self.assertEqual(self.brain("anthropic").provider.check(), "test-model")
        self.assertEqual(self.brain("openai").provider.check(), "test-model")
        with self.assertRaises(ValueError):
            create("custom", "http://example.com/v1", "m", "k")


class Speech(unittest.TestCase):
    def test_sentences(self):
        def run(text, step=5, eager=False):
            c, out = Chunker(eager), []
            for i in range(0, len(text), step):
                out += c.feed(text[i:i + step])
            return out + c.end(), c.blocks
        self.assertEqual(run("Good evening, sir. It costs 3.5 pounds, e.g. at Mr. Smith's shop. Done!")[0], ["Good evening, sir.", "It costs 3.5 pounds, e.g. at Mr. Smith's shop.", "Done!"])
        out, code = run("Here is the script.\n```python\nprint('hi. there')\n```\nSave it as hello.py and run it.")
        self.assertEqual(out, ["Here is the script.", "Save it as hello.py and run it."])
        self.assertEqual(code, ["print('hi. there')"])
        self.assertEqual("".join(run("word " * 200)[0]).count("word"), 200)
        self.assertGreater(len(run("The engine likes this, although there is a catch, and it is worth a closer look before you decide.", eager=True)[0]), 1)
        for step in (1, 2, 3, 7, 1000):
            self.assertEqual(run("Try `pip install x`. Then ```a\nb``` ok.", step)[1], ["b"])

    def test_words(self):
        for given, want in (("Play **Nf3**, then O-O.", "Play knight to f3, then castles kingside."), ("exd5 wins a pawn; Qxh7# ends it", "e takes d5 wins a pawn; queen takes h7, checkmate ends it"),
                            ("12. Nbd2 e5", "knight from b to d2 e5"), ("Press Ctrl+C", "Press Control C"), ("See https://www.python.org/downloads for more", "See python.org for more"),
                            ("It is in C:\\Users\\Me\\notes.txt now", "It is in notes.txt now"), ("- one\n- two", "one two"), ("Use 8 GB, i.e. plenty", "Use 8 gigabytes, that is, plenty"),
                            ("I'm fine \U0001F600", "I'm fine"), ("a8=Q+", "a8 promoting to queen, check"), ("5–10 minutes", "5 to 10 minutes"), ("[docs](http://x.y)", "docs")):
            self.assertEqual(speakable(given), want)

    def test_persona(self):
        p = persona.build("Adam", "sir", True, ["Exam on Friday"])
        self.assertIn("Adam's Windows PC", p)
        self.assertIn('"sir"', p)
        self.assertIn("- Exam on Friday", p)
        self.assertNotIn("{", p)


if __name__ == "__main__":
    unittest.main()
