"""Stockfish's verdict plus the human reasons behind it: what a move wins, attacks, stops or prepares."""
from __future__ import annotations

from pathlib import Path

import chess

from .engine import Line, Stockfish, locate
from .position import NAMES, Position, Unreadable, build, side

VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100}
name = lambda t: chess.piece_name(t)                                                # noqa: E731


def words(b: chess.Board, m: chess.Move) -> str:
    """'knight takes e5, check'"""
    if b.is_castling(m):
        s = "castle kingside" if chess.square_file(m.to_square) > 4 else "castle queenside"
    else:
        p, to = b.piece_type_at(m.from_square), chess.square_name(m.to_square)
        twins = [x for x in b.legal_moves if x.to_square == m.to_square and x.from_square != m.from_square and b.piece_type_at(x.from_square) == p]
        origin = f" from {chess.square_name(m.from_square)}" if twins and p != chess.PAWN else ""
        if b.is_capture(m):
            who = f"{chess.FILE_NAMES[chess.square_file(m.from_square)]}-pawn" if p == chess.PAWN else name(p)
            s = f"{who}{origin} takes {to}" + (" en passant" if b.is_en_passant(m) else "")
        else:
            s = f"{name(p)}{origin} to {to}"
        if m.promotion:
            s += f", promoting to a {name(m.promotion)}"
    c = b.copy(stack=False)
    c.push(m)
    return s + (", checkmate" if c.is_checkmate() else ", check" if c.is_check() else "")


def _play(w: str) -> str:
    """'play knight to f3', but simply 'castle kingside'"""
    return w if w.startswith("castle") else "play " + w


def _noun(w: str) -> str:
    return w.replace("castle ", "castling ", 1) if w.startswith("castle") else w


def _hanging(b: chess.Board, colour: bool) -> list[int]:
    """Pieces of `colour` that can simply be taken at a profit."""
    out = []
    for sq in chess.scan_forward(b.occupied_co[colour] & ~b.kings):
        attackers = b.attackers(not colour, sq)
        if attackers:
            worth, cheapest = VALUE[b.piece_type_at(sq)], min(VALUE[b.piece_type_at(a)] for a in attackers)
            if not b.attackers(colour, sq) or cheapest < worth:
                out.append(sq)
    return out


def _balance(b: chess.Board, colour: bool) -> int:
    return sum(v * (len(b.pieces(t, colour)) - len(b.pieces(t, not colour))) for t, v in VALUE.items() if t != chess.KING)


def _passed(b: chess.Board, sq: int, colour: bool) -> bool:
    f, r = chess.square_file(sq), chess.square_rank(sq)
    return not any(abs(chess.square_file(p) - f) <= 1 and (chess.square_rank(p) > r if colour else chess.square_rank(p) < r) for p in b.pieces(chess.PAWN, not colour))


def _named(b, sq) -> str:
    return f"the {name(b.piece_type_at(sq))} on {chess.square_name(sq)}"


def reasons(b: chess.Board, m: chess.Move, line: Line) -> list[str]:
    """Facts that can be verified on the board, the one that explains the move best first."""
    me, found = b.turn, []
    add = lambda weight, text: found.append((-weight, len(found), text))            # noqa: E731
    after = b.copy(stack=False)
    after.push(m)
    if after.is_checkmate():
        return ["it is checkmate"]
    if line.mate is not None and line.mate > 0:
        add(100, f"it forces mate in {line.mate}")
    if m.promotion:
        add(90, f"it promotes to a {name(m.promotion)}")
    mover = after.piece_type_at(m.to_square)
    what = lambda sq: "the king" if after.piece_type_at(sq) == chess.KING else _named(after, sq)       # noqa: E731
    targets = sorted((s for s in after.attacks(m.to_square) & after.occupied_co[not me] if VALUE[after.piece_type_at(s)] > VALUE[mover] or not after.attackers(not me, s)),
                     key=lambda s: -VALUE[after.piece_type_at(s)])
    big = [s for s in targets if VALUE[after.piece_type_at(s)] >= 3]
    if len(big) >= 2:
        add(80, f"it forks {what(big[0])} and {what(big[1])}")
    elif targets and after.piece_type_at(targets[0]) != chess.KING:
        add(50, f"it attacks {what(targets[0])}")
    won = 0
    if b.is_capture(m):
        victim, free = chess.PAWN if b.is_en_passant(m) else b.piece_type_at(m.to_square), not after.attackers(not me, m.to_square)
        won = VALUE[victim] if free else 0
    end = b.copy(stack=False)
    for u in line.pv[:8]:                                                         # material after the forced sequence has played out
        mv = chess.Move.from_uci(u)
        if not end.is_legal(mv):
            break
        end.push(mv)
    gain = _balance(end, me) - _balance(b, me)
    if b.is_capture(m):
        if not free and gain == VALUE[victim]:                                    # retaken, yet still that much ahead when the dust settles
            won = gain
        if won:
            text = f"it wins a {name(victim)}"
        elif gain == 0 and b.piece_type_at(m.from_square) == victim:
            text = f"it trades {name(victim)}s"
        else:
            text = f"it takes a {name(victim)}"
        add(70 if victim != chess.PAWN else 57 if won and gain == won else 42, text)
    if gain > max(won, 0) and line.mate is None:
        add(56, "the line wins " + {1: "a pawn", 2: "two pawns' worth", 3: "a piece's worth"}.get(gain, "a rook's worth" if gain == 5 else f"about {gain} pawns' worth") + (" of material" if gain > 1 else ""))
    for s in chess.scan_forward(after.occupied_co[not me] & ~after.kings):
        if after.is_pinned(not me, s) and not b.is_pinned(not me, s):
            add(54, f"it pins {_named(after, s)} to the king")
            break
    was, now = _hanging(b, me), _hanging(after, me)
    if m.from_square in was and m.to_square not in now:
        add(52, f"it moves the {name(b.piece_type_at(m.from_square))} out of danger")
    saved = [s for s in was if s != m.from_square and s not in now and after.piece_at(s)]
    if saved:
        add(48, f"it protects {_named(after, saved[0])}")
    if b.is_check():
        add(20, "it answers the check")
    if b.is_castling(m):
        add(60, "it brings the king to safety and the rook into play")
    home = chess.BB_RANK_1 if me else chess.BB_RANK_8
    if b.piece_type_at(m.from_square) in (chess.KNIGHT, chess.BISHOP) and chess.BB_SQUARES[m.from_square] & home and not chess.BB_SQUARES[m.to_square] & home:
        add(36, f"it develops the {name(mover)}")
    if b.piece_type_at(m.from_square) == chess.PAWN and not m.promotion and _passed(after, m.to_square, me) and (chess.square_rank(m.to_square) if me else 7 - chess.square_rank(m.to_square)) >= 4:
        add(45, "it pushes a passed pawn towards promotion")
    if b.piece_type_at(m.from_square) == chess.PAWN and m.to_square in (chess.D4, chess.E4, chess.D5, chess.E5) and not b.is_capture(m):
        add(38, "it claims the centre")
    if b.piece_type_at(m.from_square) == chess.PAWN and not b.is_capture(m):
        covered = after.attacks(m.to_square)
        backed = [s for s in covered if after.color_at(s) == me and after.attackers(not me, s)]
        shut = [(s, a) for s in covered if not after.piece_at(s) for a in after.attackers(not me, s) if after.piece_type_at(a) in (chess.KNIGHT, chess.BISHOP)]
        if backed:
            add(40, f"it supports {_named(after, backed[0])}")
        if shut:
            add(30, f"it keeps {_named(after, shut[0][1])} out of {chess.square_name(shut[0][0])}")
        for q in after.pieces(chess.BISHOP, me):
            if len(after.attacks(q)) - len(b.attacks(q)) >= 2:
                add(33, f"it opens a path for {_named(after, q)}")
                break
    if b.piece_type_at(m.from_square) == chess.ROOK and not after.pawns & chess.BB_FILES[chess.square_file(m.to_square)]:
        add(34, "it takes an open file")
    return [text for _, _, text in sorted(found)[:4]]


def verdict(line: Line, turn: bool, player: bool) -> str:
    v = line.value if turn == player else -line.value
    if line.mate is not None:
        return f"{'you have' if v > 0 else 'you are facing'} a forced mate in {abs(line.mate)}"
    p = v / 100
    for limit, text in ((6, "winning"), (2.5, "close to winning"), (1.2, "clearly better"), (0.5, "slightly better")):
        if p >= limit:
            return f"you are {text}"
        if p <= -limit:
            return f"you are {text.replace('winning', 'losing').replace('better', 'worse')}"
    return "the position is roughly level"


def _score_text(line: Line, turn: bool) -> str:
    if line.mate is not None:
        return f"mate in {abs(line.mate)} for {side(turn if line.mate > 0 else not turn)}"
    return f"{(line.cp if turn else -line.cp) / 100:+.2f}"


def _san(b, pv, n=6) -> str:
    c, out = b.copy(stack=False), []
    for u in pv[:n]:
        m = chess.Move.from_uci(u)
        if not c.is_legal(m):
            break
        out.append(c.san(m))
        c.push(m)
    return " ".join(out)


def advise(engines: Path, seconds: float, reading: dict | None = None, my_color: str = "", side_to_move: str = "", fen: str = "", engine=None) -> dict:
    """Returns {status, facts (for the AI), spoken (used when there is no AI), arrow}. status: ok | unsure | unreadable | over | no_engine"""
    if fen:
        try:
            b = chess.Board(fen if " " in fen.strip() else fen.strip() + " w KQkq - 0 1")
        except ValueError as e:
            return {"status": "unreadable", "facts": f"That FEN is not valid: {e}", "spoken": "That position isn't valid."}
        if not b.is_valid():
            return {"status": "unreadable", "facts": "That FEN is not a legal position.", "spoken": "That position isn't legal."}
        pos = Position(b, True, {"white": True, "black": False}.get(my_color, b.turn), "given")
    else:
        try:
            pos = build(reading["grid"], reading["confidence"], reading["second"], reading["highlights"], my_color, side_to_move)
        except Unreadable as e:
            return {"status": "unreadable", "facts": f"A chessboard is visible but was not read reliably: {e}. Do not recommend a move. Ask the user to make the board larger or fully visible.",
                    "spoken": f"I can see the board, but I can't read it reliably: {e}. Could you make it larger, or uncover it?"}
    b = pos.board
    head = [f"Position{'' if fen else ' read from the screen'}: {b.fen()}", f"{side(pos.bottom)} is at the bottom of the board." if not fen else "",
            f"The user is taken to play {side(pos.player)}. It is {side(b.turn)}'s move ({pos.why_turn})."]
    if pos.doubts:
        head.append("Less certain squares: " + "; ".join(pos.doubts) + ".")
    if not pos.solid:
        return {"status": "unsure", "facts": "\n".join(h for h in head if h) + "\nThe reading is NOT reliable enough. Do not recommend a move yet; ask the user about the uncertain points, then call again with my_color or side_to_move if that settles it.",
                "spoken": "I'm not certain of the board. Please check " + "; ".join(pos.doubts[:2]) + "."}
    if b.is_game_over():
        r = "checkmate" if b.is_checkmate() else "stalemate" if b.is_stalemate() else "a draw"
        return {"status": "over", "facts": "\n".join(h for h in head if h) + f"\nThe game is over: {r}.", "spoken": f"The game is over. It's {r}."}
    exe = locate(engines)
    if not exe:
        return {"status": "no_engine", "facts": "Stockfish is not installed. Run the JARVIS installer again.", "spoken": "Stockfish isn't installed. Running the installer again will fix that."}

    with (engine and engine.get()) or Stockfish(exe) as sf:
        lines = sf.analyse(b.fen(), seconds, 3)
        if not lines:
            return {"status": "unreadable", "facts": "Stockfish gave no analysis.", "spoken": "Stockfish gave me nothing to go on."}
        mine, base = b, lines
        out = list(filter(None, head)) + [f"Stockfish depth {lines[0].depth}, evaluation {_score_text(lines[0], b.turn)} (White's point of view): {verdict(lines[0], b.turn, pos.player)}."]
        spoken = []
        if b.turn != pos.player:                                                   # the opponent moves first: prepare the reply
            theirs = chess.Move.from_uci(lines[0].pv[0])
            out.append(f"It is the opponent's turn. Their best move is {b.san(theirs)} ({words(b, theirs)}).")
            spoken.append(f"It's {side(b.turn)}'s move at present. I'd expect {_noun(words(b, theirs))}.")
            mine = b.copy(stack=False)
            mine.push(theirs)
            if mine.is_game_over():
                return {"status": "ok", "facts": "\n".join(out), "spoken": " ".join(spoken), "arrow": None}
            base = sf.analyse(mine.fen(), max(0.5, seconds * 0.6), 3)
            out.append("The user's best replies to that:")
        threat = None
        if not mine.is_check() and base and base[0].mate is None:                  # what would the opponent do if we did nothing?
            p = mine.copy(stack=False)
            p.push(chess.Move.null())
            if p.is_valid() and not p.is_game_over():
                t = sf.analyse(p.fen(), 0.25, 1)
                if t and (t[0].mate and t[0].mate > 0 or t[0].cp is not None and t[0].cp > 60 and t[0].cp + base[0].value > 150):
                    mv = chess.Move.from_uci(t[0].pv[0])
                    threat = f"{side(p.turn)} threatens {words(p, mv)}" + (f", with mate in {t[0].mate}" if t[0].mate else "")

    best = base[0]
    for i, l in enumerate(base):
        m = chess.Move.from_uci(l.pv[0])
        why = reasons(mine, m, l)
        out.append(f"{i + 1}. {mine.san(m)} = {words(mine, m)}, evaluation {_score_text(l, mine.turn)}. {('Because: ' + '; '.join(why) + '. ') if why else ''}Main line: {_san(mine, l.pv)}")
    if threat:
        out.append(f"If the user did nothing, {threat}.")
    out.append(f"Material: {_material(mine, pos.player)}.")
    m = chess.Move.from_uci(best.pv[0])
    why = reasons(mine, m, best)
    w = words(mine, m)
    spoken.append(("Then I'd " if mine is not b else "I'd ") + _play(w) + ".")
    if why and why[0] != "it is checkmate":
        first = ", and ".join(why[:2])
        spoken.append(first[0].upper() + first[1:] + ".")
    if threat and not why:
        spoken.append(f"At the moment {threat}.")
    if len(base) > 1 and best.mate is None and best.value - base[1].value < 25:
        other = _noun(words(mine, chess.Move.from_uci(base[1].pv[0])))
        spoken.append(f"{other[0].upper()}{other[1:]} is nearly as good.")
    v = verdict(best, mine.turn, pos.player)
    if "it is checkmate" not in why and "forces mate" not in " ".join(why):
        spoken.append(v[0].upper() + v[1:] + ".")
    arrow = None
    if not fen:
        def cell(sq):
            f, r = chess.square_file(sq), chess.square_rank(sq)
            return (f, 7 - r) if pos.bottom else (7 - f, r)
        arrow = {"from": cell(m.from_square), "to": cell(m.to_square)}
    return {"status": "ok", "facts": "\n".join(out), "spoken": " ".join(spoken), "arrow": arrow, "san": mine.san(m), "fen": b.fen()}


def _material(b, player) -> str:
    d = _balance(b, player)
    return "level" if not d else f"the user is {abs(d)} point{'s' if abs(d) != 1 else ''} {'ahead' if d > 0 else 'behind'}"
