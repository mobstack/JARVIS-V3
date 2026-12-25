"""From 64 recognised squares to a trustworthy chess position, or a clear statement of what is wrong with it."""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field

import chess

NAMES = {"P": "pawn", "N": "knight", "B": "bishop", "R": "rook", "Q": "queen", "K": "king"}
SURE, SHAKY = 0.80, 0.55


def side(c: bool) -> str:
    return "White" if c else "Black"


def describe(symbol: str) -> str:
    return "empty" if symbol == "." else f"{side(symbol.isupper()).lower()} {NAMES[symbol.upper()]}"


@dataclass
class Position:
    board: chess.Board
    bottom: bool                                     # colour at the bottom of the screen
    player: bool                                     # colour the user is taken to be playing
    why_turn: str
    last_move: tuple[int, int] | None = None
    doubts: list[str] = field(default_factory=list)  # squares worth double-checking
    solid: bool = True                               # False: ask the user before trusting it


class Unreadable(Exception):
    """The board was found but cannot be a legal position; the message says why."""


def _side_score(grid) -> float:
    """Positive when White is playing up the screen. Pawns and kings tell most."""
    s = 0.0
    for r, row in enumerate(grid):
        for p in row:
            if p != ".":
                w = {"P": 1.0, "K": 1.2}.get(p.upper(), 0.5)
                s += w * ((r - 3.5) if p.isupper() else (3.5 - r))
    return s


def _place(grid, white_up: bool) -> chess.Board:
    b = chess.Board(None)
    for r, row in enumerate(grid):
        for c, p in enumerate(row):
            if p != ".":
                b.set_piece_at(_square(r, c, white_up), chess.Piece.from_symbol(p))
    return b


def _square(r: int, c: int, white_up: bool) -> int:
    return chess.square(c, 7 - r) if white_up else chess.square(7 - c, r)


def _problem(b: chess.Board) -> str:
    for col in chess.COLORS:
        k = len(b.pieces(chess.KING, col))
        if k != 1:
            return f"I see {'no' if not k else k} {side(col).lower()} king{'s' if k > 1 else ''}"
        if len(b.pieces(chess.PAWN, col)) > 8:
            return f"I count more than eight {side(col).lower()} pawns"
        if chess.popcount(b.occupied_co[col]) > 16:
            return f"I count more than sixteen {side(col).lower()} pieces"
    if b.pawns & (chess.BB_RANK_1 | chess.BB_RANK_8):
        return "a pawn seems to stand on the first or last rank"
    return ""


def build(grid, confidence, second, highlights, my_color: str = "", side_to_move: str = "") -> Position:
    grid = [list(r) for r in grid]
    score = _side_score(grid)
    mine = {"white": True, "black": False}.get(my_color)
    if abs(score) < 2.0 and mine is not None:
        white_up, orient_sure = mine, True
    else:
        white_up, orient_sure = score >= 0, abs(score) >= 2.0
    cells = sorted((confidence[r][c], r, c) for r in range(8) for c in range(8))
    board = _place(grid, white_up)
    trouble = _problem(board)
    if trouble:                                      # try the runner-up on the least certain squares before giving up
        weak = [(r, c) for p, r, c in cells if p < 0.97][:6]
        for n in (1, 2):
            for combo in itertools.combinations(weak, n):
                g = [row[:] for row in grid]
                for r, c in combo:
                    g[r][c] = second[r][c]
                b = _place(g, white_up)
                if not _problem(b):
                    grid, board, trouble = g, b, ""
                    for r, c in combo:
                        confidence[r][c] = min(confidence[r][c], SHAKY)
                    break
            if not trouble:
                break
    if trouble:
        raise Unreadable(trouble)

    bottom = white_up
    player = mine if mine is not None else bottom
    # Whose move is it? In order of reliability: what the user said, who is in check, the highlighted last move, and finally the user's own side.
    in_check = [c for c in chess.COLORS if board.is_attacked_by(not c, board.king(c))]
    if len(in_check) == 2:
        raise Unreadable("both kings appear to be in check")
    tinted = [(r, c, grid[r][c]) for r, c in highlights]
    stood = [(r, c, p) for r, c, p in tinted if p != "."]
    left = [(r, c) for r, c, p in tinted if p == "."]
    last = None
    turn, why = player, "assumed, because no last move is visible"
    movers = {p.isupper() for _, _, p in stood}
    if stood and left and len(tinted) <= 3:
        mover = (not bottom) if (not bottom) in movers else bottom
        turn, why = not mover, f"{side(mover)}'s last move is highlighted"
        to = [(r, c) for r, c, p in stood if p.isupper() == mover]
        if len(to) == 1 and len(left) == 1:
            last = (_square(*left[0], white_up), _square(*to[0], white_up))
    if side_to_move in ("white", "black"):
        turn, why = side_to_move == "white", "as you said"
    if in_check and turn != in_check[0]:
        turn, why = in_check[0], f"{side(in_check[0])} is in check"
    board.turn = turn
    board.castling_rights = (chess.BB_A1 | chess.BB_H1) * bool(board.piece_at(chess.E1) == chess.Piece(chess.KING, True)) | \
                            (chess.BB_A8 | chess.BB_H8) * bool(board.piece_at(chess.E8) == chess.Piece(chess.KING, False))
    board.castling_rights = board.clean_castling_rights()
    if last:                                         # a pawn that has just moved two squares may be taken en passant
        a, z = last
        p = board.piece_at(z)
        if p and p.piece_type == chess.PAWN and p.color != turn and abs(chess.square_rank(a) - chess.square_rank(z)) == 2 and chess.square_file(a) == chess.square_file(z):
            board.ep_square = (a + z) // 2
            if not board.has_legal_en_passant():
                board.ep_square = None
    if not board.is_valid():
        raise Unreadable("the position I read cannot arise in a real game")
    doubts = [f"{chess.square_name(_square(r, c, white_up))} (read as {describe(grid[r][c])}, could be {describe(second[r][c])})" for p, r, c in cells if p < SURE][:6]
    solid = cells[0][0] >= SHAKY and len(doubts) <= 4 and orient_sure
    if not orient_sure:
        doubts.insert(0, "which way round the board is")
    return Position(board, bottom, player, why, last, doubts, solid)
