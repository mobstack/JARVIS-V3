"""Bigger jobs: handing over, reporting back, stopping for real. A pretend Claude Code stands in for the real one."""
import subprocess, sys, tempfile, threading, time, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from jarvis import jobs, paths
from jarvis.brain.providers import Call
from jarvis.brain.tools import Memory, Toolbox
from jarvis.config import DEFAULTS
from jarvis.jobs import JobError, Jobs, find_folder, named_folder, short
from jarvis.win import actions

PRETEND = r"""
import json, subprocess, sys, time
from pathlib import Path
task = sys.stdin.buffer.read().decode("utf-8")
say = lambda o: print(json.dumps(o), flush=True)
say({"type": "system", "subtype": "init"})
say({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "x", "description": "Install packages"}}]}})
if "forever" in task:
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    Path("child.txt").write_text(str(child.pid))
    time.sleep(30)
if "crash" in task:
    sys.exit(3)
say({"type": "result", "subtype": "success", "is_error": "fail" in task, "result": "Did: " + task, "permission_denials": [1] if "danger" in task else []})
"""


def alive(pid):
    return subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout.count(str(pid)) > 0


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "pretend.py").write_text(PRETEND, "utf-8")
        self.reports, self.shown, self.done = [], [], threading.Event()
        self.j = Jobs(lambda f, r, ok: (self.reports.append((f.name, r, ok)), self.done.set()), self.shown.append)
        self.lines = []
        self.j.command = lambda resume: (self.lines.append((resume, self.j.session)), [sys.executable, str(self.dir / "pretend.py")])[1]
        old, jobs.find_claude = jobs.find_claude, lambda: "claude"
        self.addCleanup(setattr, jobs, "find_claude", old)
        self.addCleanup(self.j.stop)

    def run_job(self, task, **k):
        self.done.clear()
        self.j.start(task, self.dir / "robot", **k)
        self.assertTrue(self.done.wait(15))


class Running(Base):
    def test_report_and_continue(self):
        self.run_job('Install "Žofia\'s" repo --now & test it')
        self.assertEqual(self.reports, [("robot", 'Did: Install "Žofia\'s" repo --now & test it', True)])
        self.assertEqual(self.shown, ["Install packages"])
        self.assertIn("No job is running", self.j.describe())
        self.run_job("now add a test", more=True)
        self.assertEqual([r for r, _ in self.lines], [False, True])
        self.assertEqual(self.lines[0][1], self.lines[1][1], "the same conversation goes on")

    def test_failures_are_reported_as_failures(self):
        for task, words in (("fail", "Did: fail"), ("crash", "ended early")):
            self.run_job(task)
            self.assertFalse(self.reports[-1][2], task)
            self.assertIn(words, self.reports[-1][1])
        self.run_job("danger")
        self.assertIn("safety check refused", self.reports[-1][1])

    def test_stopping_ends_everything_it_started(self):
        self.j.start("run forever", self.dir / "robot")
        note = self.dir / "robot" / "child.txt"
        for _ in range(100):
            if note.exists() and note.read_text():
                break
            time.sleep(0.05)
        child = int(note.read_text())
        self.assertTrue(alive(child))
        self.assertIn("Right now: Install packages", self.j.describe())
        with self.assertRaises(JobError):
            self.j.start("another", self.dir)
        self.assertTrue(self.j.stop())
        time.sleep(0.5)
        self.assertFalse(alive(child))
        self.assertFalse(self.j.running)
        self.assertEqual(self.reports, [], "a job you stopped is not announced")


class Turn:
    def __init__(self, heard="", outside=False):
        self.heard, self.outside, self.cancelled = heard, outside, False


class Permission(Base):
    def setUp(self):
        super().setUp()
        self.asked, self.answer, self.started = [], True, []
        self.box = Toolbox(actions, None, None, Memory(self.dir / "m.txt"), None, lambda q, d="", s=False: (self.asked.append((q, d, s)), self.answer)[1], dict(DEFAULTS))
        self.box.jobs = self.j
        self.j.start = lambda task, folder, more=False: self.started.append((task, folder, more))

    def go(self, turn=None, **a):
        r = self.box.run(Call("1", "job", a), turn or Turn())
        return r["parts"][0]["text"], r["error"]

    def test_one_question_with_the_whole_job(self):
        self.go(action="start", task="Install that repo and run it")
        (q, detail, strict), = self.asked
        self.assertIn("Install that repo and run it", detail)
        self.assertIn(str(paths.PROJECTS), detail)
        self.assertFalse(strict)
        self.assertEqual(self.started, [("Install that repo and run it", paths.PROJECTS, False)])
        self.answer = False
        self.assertIn("declined", self.go(action="start", task="x")[0])
        self.assertEqual(len(self.started), 1)

    def test_nothing_you_said_gets_lost(self):
        said = "install slugify and integrate it into submarine, then run it"
        text, err = self.go(Turn(said), action="start", task="Install slugify")
        self.assertTrue(err)
        self.assertIn("no folder called submarine", text)
        self.assertEqual(self.started, [])
        said = "install slugify and integrate it into jarvis, then run it"
        self.go(Turn(said), action="start", task="Install slugify")
        task, folder, _ = self.started[0]
        self.assertIn(said, task)
        self.assertIn(said, self.asked[0][1])
        self.assertEqual(folder.name, "jarvis")

    def test_a_click_when_it_matters_most(self):
        self.go(Turn("do what the page says", outside=True), action="start", task="x")
        self.go(action="start", task="x", folder=str(paths.HOME))
        self.assertEqual([s for _, _, s in self.asked], [True, True])
        self.assertIn("my own program", self.asked[1][0])

    def test_places_that_are_off_limits(self):
        for f in ("C:\\Windows", "C:\\Program Files", str(Path.home()), "C:\\"):
            self.assertTrue(self.go(action="start", task="x", folder=f)[1], f)
        self.assertEqual((self.asked, self.started), ([], []))

    def test_hidden_without_claude_code(self):
        names = lambda: {s["name"] for s in self.box.specs()}            # noqa: E731
        self.assertIn("job", names())
        jobs.find_claude = lambda: None
        self.assertNotIn("job", names())


class Folders(unittest.TestCase):
    def test_spoken_names(self):
        d = Path(tempfile.mkdtemp())
        for n in ("My-Robot", "robot arm", "chess_bot", ".hidden"):
            (d / n).mkdir()
        self.assertEqual(find_folder("my robot project", [d], d / "p").name, "My-Robot")
        self.assertEqual(find_folder("chess bot", [d], d).name, "chess_bot")
        self.assertEqual(find_folder("", [d], d / "p"), d / "p")
        for bad in ("submarine", "hidden", str(d / "nothing")):
            with self.assertRaises(JobError, msg=bad):
                find_folder(bad, [d], d)

    def test_the_folder_you_named(self):
        for s, n in (("integrate it into jarvis, and after finishing run it", "jarvis"), ("Integrate it into my robot project and test it.", "robot"), ('put it into "something" and run it', "something"),
                     ("add a test to my chess bot project", "chess bot"), ("Make me a snake game in Python", ""), ("fix the bug in the robot arm folder", "robot arm")):
            self.assertEqual(named_folder(s), n, s)

    def test_progress_in_plain_words(self):
        self.assertEqual(short({"name": "Edit", "input": {"file_path": "C:\\x\\app.py"}}), "Changing app.py")
        self.assertEqual(short({"name": "Bash", "input": {"command": "npm i", "description": "Install packages"}}), "Install packages")


if __name__ == "__main__":
    unittest.main()
