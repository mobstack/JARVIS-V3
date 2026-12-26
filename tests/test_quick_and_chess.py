import random, sys, time, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from jarvis.brain.quick import Quick, calculate, chess_hints, figure, lasting, minutes, number, wants_chess, wants_screen, which_monitor, yes_or_no
from jarvis.config import DEFAULTS


class PC:
    SITES = {"youtube": "https://www.youtube.com"}

    def __init__(self):
        self.done = []

    def __getattr__(self, n):
        return lambda *a: self.done.append((n, *a))


class Apps:
    def find(self, name, sure=False):
        return {"chrome": ("Google Chrome", "c.lnk"), "notepad": ("Notepad", "n")}.get(name)


class QuickCommands(unittest.TestCase):
    def setUp(self):
        random.seed(3)
        self.pc, self.vol = PC(), [0.5, False]

        def volume(level=None, mute=None):
            if level is not None:
                self.vol[0] = max(0, min(1, level))
            if mute is not None:
                self.vol[1] = mute
            return tuple(self.vol)
        self.reset = []
        self.q = Quick(self.pc, Apps(), volume, dict(DEFAULTS), lambda: self.reset.append(1))

    def test_answers(self):
        t = time.struct_time((2026, 12, 25, 21, 7, 0, 4, 359, 0))
        self.assertRegex(self.q.answer("Jarvis, what time is it?", t), r"^It's 9:07 p\.m(, sir)?\.$")
        self.assertRegex(self.q.answer("What's the date today?", t), r"^It's Friday, the 25th of December")
        self.assertIn("Good evening", self.q.answer("Hello Jarvis.", t))
        self.assertEqual(self.q.answer("Set the volume to thirty percent."), "Volume at 30 percent.")
        self.assertEqual(self.q.answer("Turn it up a bit"), "40 percent.")
        self.assertEqual(self.q.answer("Mute"), "")
        self.assertTrue(self.vol[1])
        self.assertIn("Google Chrome", self.q.answer("Could you open Chrome, please?"))
        self.assertIn("Youtube", self.q.answer("open YouTube"))
        self.assertEqual(self.q.answer("Pause the music."), "")
        self.assertEqual([d[0] for d in self.pc.done], ["shell_open", "open_url", "media"])
        self.assertTrue(self.q.answer("Let's start over."))
        self.assertEqual(self.reset, [1])
        for s in ("Stop.", "Never mind", "Be quiet, Jarvis", "That's enough."):
            self.assertEqual(self.q.answer(s), "", s)

    def test_anything_else_goes_to_the_ai(self):
        for s in ("What time is it in Tokyo?", "Open the report I wrote yesterday", "Set a timer for ten minutes", "Why is the volume of a sphere four thirds pi r cubed?", "Stop the process called node",
                  "Play some jazz on Spotify", "Open Chrome and search for the weather", "What's the date of the French Revolution?", "Mute Discord", "Lock the file", "Is it going to rain?", "turn off the lights"):
            self.assertIsNone(self.q.answer(s), s)
        self.assertEqual(self.pc.done, [])

    def test_durations_and_figures(self):
        for s, n in (("ten minutes", 10), ("an hour and a half", 90), ("one and a half hours", 90), ("1 hour 20 minutes", 80), ("one hour and twenty minutes", 80), ("half an hour", 30), ("ninety seconds", 1.5),
                     ("twenty-five minutes", 25), ("three quarters of an hour", 45), ("a minute", 1), ("two and a half minutes", 2.5), ("the oven", None), ("ten minutes past six", None), ("ten", None), ("", None)):
            self.assertEqual(minutes(s), n, s)
        for s, n in (("1,250", 1250), ("3.5", 3.5), ("minus two", -2), ("twelve hundred", 1200), ("two million three hundred thousand", 2300000), ("three point one four", 3.14), ("a hundred and five", 105),
                     ("one thousand and twenty six", 1026), ("nineteen eighty", None), ("two apples", None), ("a", None), ("", None), ("-7", -7)):
            self.assertEqual(figure(s), n, s)
        self.assertEqual([lasting(x) for x in (90, 1.5, 1, 0.5, 60)], ["1 hour and 30 minutes", "1 minute and 30 seconds", "1 minute", "30 seconds", "1 hour"])

    def test_arithmetic(self):
        for s, r in (("what's 15 percent of 80", "12"), ("what is 15% of 80", "12"), ("what's twelve times seven", "84"), ("how much is 1,250 divided by 4", "312.5"), ("what is ten divided by three", "about 3.33"),
                     ("what's 3 x 4", "12"), ("what's the square root of 81", "9"), ("what's two to the power of ten", "1,024"), ("what's 5 minus 8", "-3"), ("what's 0.1 plus 0.2", "0.3")):
            self.assertEqual(calculate(s), r, s)
        for s in ("what's five divided by zero", "what's the time over there", "what is love", "what's 5 plus 5 plus 5", "what is python 3 minus the batteries", "what's the plus sign"):
            self.assertIsNone(calculate(s), s)

    def test_timers_without_the_ai(self):
        import tempfile
        from jarvis.reminders import Reminders

        class Host:
            def call(self, fn, *a):
                pass
        r = self.q.reminders = Reminders(Path(tempfile.mkdtemp()) / "r.json", Host(), None)
        self.assertEqual(self.q.answer("How long is left on the timer?"), "There's no timer running.")
        self.assertEqual(self.q.answer("Set a timer for ten minutes, please."), "10 minutes, starting now.")
        self.assertIn(self.q.answer("How much time is left?"), ("10 minutes.", "9 minutes and 59 seconds."))
        self.assertIn("I'll remind you in 20 minutes", self.q.answer("Remind me in twenty minutes to check my oven."))
        self.assertIn("I'll remind you in 1 hour", self.q.answer("remind me to call Eva in an hour"))
        self.assertEqual([x for _, x, _ in sorted(r.items)], ["your timer for 10 minutes is up", "check your oven", "call Eva".lower()])
        self.assertEqual(self.q.answer("Cancel the timer"), "Timer cancelled.")
        self.assertIsNone(self.q.answer("Snooze"), "nothing has been announced yet")
        r.last = "check your oven"
        self.assertEqual(self.q.answer("Snooze for five minutes."), "Again in 5 minutes.")
        for s in ("Remind me tomorrow at nine to call Eva", "Set an alarm for seven", "Remind me to breathe in"):
            self.assertIsNone(self.q.answer(s), s)

    def test_say_again(self):
        self.assertIsNone(self.q.answer("Say that again."))
        self.q.last = lambda: "The capital is Paris."
        self.assertEqual(self.q.answer("Sorry, what did you say?") or self.q.answer("What did you say?"), "The capital is Paris.")

    def test_numbers_and_consent(self):
        for s, n in (("thirty five", 35), ("50", 50), ("one hundred", 100), ("half", 50), ("full", 100), ("seven", 7), ("banana", None)):
            self.assertEqual(number(s), n)
        for s in ("Yes", "Yes, go ahead.", "Yeah do it", "Sure", "Go ahead, Jarvis", "OK", "Please do"):
            self.assertIs(yes_or_no(s), True, s)
        for s in ("No", "No, cancel that.", "Don't", "Cancel", "Never mind", "Stop"):
            self.assertIs(yes_or_no(s), False, s)
        for s in ("Yes but not that one", "What is it?", "Hmm", "", "Okay wait", "The yes button"):
            self.assertIsNone(yes_or_no(s), s)

    def test_routing(self):
        for s in ("What should I play here?", "what's the best move for black", "Is knight to F3 a good move?", "Who's winning?", "Should I castle?", "Am I losing?", "Evaluate this position"):
            self.assertTrue(wants_chess(s), s)
        for s in ("What does this mean?", "Why am I getting this error?", "Jarvis, summarize what I'm looking at.", "Read the text on my screen", "What is this?", "Translate this page", "Explain this chart",
                  "Read the third paragraph and tell me if it's correct.", "How do I fix this Python traceback?", "What's wrong with this code?", "Write a reply to this email", "Who is this?", "Explain the chart",
                  "Take a look at the second monitor.", "Can you see my screen?", "Where do I click?", "What's happening here?", "Solve this.", "Please check this email for mistakes", "Answer the question on the page"):
            self.assertTrue(wants_screen(s), s)
        for s in ("Can you explain that more simply?", "What's the capital of France?", "Tell me a joke", "How do I boil an egg?", "Remind me in ten minutes", "What do you mean?", "Thank you, that's all",
                  "Remind me in twenty minutes to check the oven.", "Who won the game last night?", "Write an email to Tom about the meeting", "Translate good morning into Spanish", "What does that mean?", "Check the weather in Prague",
                  "Solve the equation x squared equals nine", "What's the title of the last Harry Potter book?", "Open the log folder", "Close this window", "Pause this video", "Read me the news", "Who is she married to?", "Set an alarm for the game"):
            self.assertFalse(wants_screen(s), s)
        for s, m in (("Take a look at the second monitor.", "2"), ("What's on monitor two?", "2"), ("read the left screen", "left"), ("What is on the other monitor", "other"), ("What's on my screen?", "")):
            self.assertEqual(which_monitor(s), m, s)
        self.assertEqual(chess_hints("I'm black, what should I play?"), ("black", ""))
        self.assertEqual(chess_hints("It's white to move, best move?"), ("", "white"))


try:
    import chess
except ImportError:
    chess = None


@unittest.skipUnless(chess, "python-chess lives in the installed runtime")
class ChessPositions(unittest.TestCase):
    def seen(self, fen, flip=False, last=None, conf=0.99):
        """What the recogniser would report for a position shown on screen."""
        b = chess.Board(fen)
        g = [["."] * 8 for _ in range(8)]
        for s, p in b.piece_map().items():
            r, c = 7 - chess.square_rank(s), chess.square_file(s)
            g[7 - r if flip else r][7 - c if flip else c] = p.symbol()
        hl = []
        for s in (chess.parse_square(last[:2]), chess.parse_square(last[2:])) if last else ():
            r, c = 7 - chess.square_rank(s), chess.square_file(s)
            hl.append((7 - r, 7 - c) if flip else (r, c))
        return ["".join(r) for r in g], [[conf] * 8 for _ in range(8)], [["."] * 8 for _ in range(8)], hl

    def build(self, *a, my="", turn="", **k):
        from jarvis.chessplay.position import build
        return build(*self.seen(*a, **k), my, turn)

    def test_orientation_turn_and_rights(self):
        start = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        p = self.build(start)
        self.assertEqual((p.bottom, p.board.turn, p.board.castling_xfen(), p.solid), (True, True, "KQkq", True))
        p = self.build(start, flip=True)
        self.assertEqual((p.bottom, p.player, p.board.board_fen()), (False, False, start.split()[0]))
        p = self.build("rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2", last="e7e5")
        self.assertEqual((p.board.turn, p.player), (True, True))
        p = self.build("rnbqkbnr/pppp1ppp/8/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R b KQkq - 1 2", last="g1f3")
        self.assertEqual((p.board.turn, p.player), (False, True), "I have just moved: it is the opponent's turn")

    def test_en_passant_from_the_highlight(self):
        p = self.build("rnbqkbnr/ppp1p1pp/8/3pPp2/8/8/PPPP1PPP/RNBQKBNR w KQkq f6 0 3", last="f7f5")
        self.assertEqual(p.board.ep_square, chess.F6)

    def test_check_decides_whose_turn(self):
        self.assertFalse(self.build("rnbqkbnr/ppppp2p/5p2/6pQ/3PP3/8/PPP2PPP/RNB1KBNR b KQkq - 1 3").board.turn)

    def test_user_words_win(self):
        self.assertFalse(self.build("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1", turn="black").board.turn)
        self.assertFalse(self.build("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1", my="black").player)

    def test_impossible_boards_are_refused(self):
        from jarvis.chessplay.position import Unreadable
        for fen in ("8/8/8/8/8/8/8/K7 w - - 0 1", "k7/8/8/8/8/8/8/KK6 w - - 0 1", "P3k3/8/8/8/8/8/8/4K3 w - - 0 1", "4k3/pppppppp/p7/8/8/8/8/4K3 w - - 0 1"):
            with self.assertRaises(Unreadable, msg=fen):
                self.build(fen)

    def test_doubtful_boards_are_flagged(self):
        g, c, s, h = self.seen("r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5Q2/PPPP1PPP/RNB1K1NR w KQkq - 0 4")
        c[4][2], s[4][2] = 0.45, [*"...P...."][3]
        from jarvis.chessplay.position import build
        p = build(g, c, s, h)
        self.assertFalse(p.solid)
        self.assertIn("c4", p.doubts[0])

    def test_a_misread_king_is_recovered_from_the_runner_up(self):
        g, c, s, h = self.seen("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1")
        g[7], c[7][4], s[7][4] = "....Q...", 0.6, "K"
        from jarvis.chessplay.position import build
        p = build(g, c, s, h)
        self.assertEqual(p.board.king(True), chess.E1)
        self.assertTrue(p.doubts)

    def test_moves_in_words_and_reasons(self):
        from jarvis.chessplay.advice import reasons, words
        from jarvis.chessplay.engine import Line
        b = chess.Board("r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5Q2/PPPP1PPP/RNB1K1NR w KQkq - 0 4")
        self.assertEqual(words(b, b.parse_san("Qxf7#")), "queen takes f7, checkmate")
        self.assertEqual(reasons(b, b.parse_san("Qxf7#"), Line(["f3f7"], None, 1, 9)), ["it is checkmate"])
        b = chess.Board("4k2r/8/8/3q4/8/4N3/8/4K3 w - - 0 1")
        self.assertIn("it wins a queen", reasons(b, b.parse_san("Nxd5"), Line(["e3d5"], 500, None, 9)))
        b = chess.Board("q3k3/8/8/8/3N4/8/8/4K3 w - - 0 1")
        self.assertTrue(any("the king" in r and "queen" in r for r in reasons(chess.Board("q3k3/8/8/3N4/8/8/8/4K3 w - - 0 1"), chess.Move.from_uci("d5c7"), Line(["d5c7"], 500, None, 9))))
        self.assertEqual(words(chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1"), chess.Move.from_uci("e1g1")), "castle kingside")
        b = chess.Board("r3k2r/ppp2ppp/2n5/3N4/8/8/PPP2PPP/R3K2R w KQkq - 0 1")
        self.assertEqual(reasons(b, b.parse_san("Nxc7+"), Line(["d5c7", "e8d7", "c7a8", "h8a8"], 400, None, 9))[0], "it forks the king and the rook on a8", "the idea comes before the pawn")

    def test_a_search_cut_short_never_offers_the_same_move_twice(self):
        from jarvis.chessplay.engine import Stockfish
        sf = Stockfish.__new__(Stockfish)
        sf._send = lambda s: None
        info = lambda d, k, cp, pv: f"info depth {d} multipv {k} score cp {cp} nodes 1 pv {pv}"                  # noqa: E731
        sf._until = lambda word: [info(9, 1, 30, "d2d4 d7d5"), info(9, 2, 28, "e2e4 e7e5"), info(9, 3, 20, "g1f3"), info(10, 1, 33, "e2e4 c7c5"), "bestmove e2e4"] if word == "bestmove" else []
        self.assertEqual([l.pv[0] for l in sf.analyse("x", 1, 3)], ["e2e4", "d2d4", "g1f3"])


if __name__ == "__main__":
    unittest.main()
