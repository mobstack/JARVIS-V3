"""When the speech helper stays ready, sleeps, or ends. A pretend helper process: nothing heavy is loaded."""
import sys, time, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from jarvis.worker import client
from jarvis.worker.client import FULL, TIGHT, Helper


class Proc:
    pid = 1

    def poll(self):
        return None


class Rest(unittest.TestCase):
    def setUp(self):
        self.h, self.sent, self.log = Helper(Path("models"), 60), [], []
        self.h._proc = Proc()
        self.h.send = lambda header, *a, **k: (self.sent.append(header["what"]), setattr(self.h, "asleep", False))
        self.h.sleep = lambda: (self.log.append("sleep"), setattr(self.h, "asleep", True))
        self.h.stop = lambda: (self.log.append("stop"), setattr(self.h, "_proc", None))

    def test_ready_while_there_is_room(self):
        self.h.last_used -= 7200
        self.assertFalse(self.h.rest_if_idle(TIGHT - 1))
        self.assertEqual(self.log, [])

    def test_makes_room_when_the_pc_needs_it(self):
        self.assertFalse(self.h.rest_if_idle(99), "never while in use")
        self.h.last_used -= 61
        self.h.rest_if_idle(TIGHT)
        self.h.rest_if_idle(TIGHT)
        self.assertEqual(self.log, ["sleep"], "once is enough")
        self.assertTrue(self.h.rest_if_idle(FULL))
        self.assertEqual(self.log, ["sleep", "stop"])
        self.assertTrue(self.h.rest_if_idle(FULL))

    def test_waking(self):
        self.h.warm("ears")
        self.h.warmed.add("ears")
        self.h.warm("ears")
        self.assertEqual(self.sent, ["ears"], "just used: nothing to do")
        self.h.asleep = True
        self.h.warm("ears")
        self.h._woken["ears"] -= client.DROWSY
        self.h.warm("ears")
        self.assertEqual(self.sent, ["ears"] * 3)


if __name__ == "__main__":
    unittest.main()
