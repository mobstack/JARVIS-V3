"""Reads a chess position from a screenshot, entirely on this PC.

Two steps:
  1. find_board()  locates an 8x8 chequered board by looking for the lattice of square corners.
  2. BoardReader   classifies the 64 squares with a very small neural network run in plain numpy.

Nothing is guessed silently: every square carries a confidence, and the caller refuses to
recommend a move unless the position is confident *and* legal.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import numpy as np

SIZE = 32                                   # network input size per square
SYMBOLS = ".PNBRQKpnbrqk"                   # class order of the network


@dataclass
class Board:
    x: float
    y: float
    square: float
    score: float                            # 0..1, share of the board that looks like a chequerboard


@dataclass
class Reading:
    board: Board
    grid: list[str]                         # 8 strings of 8 symbols, exactly as seen on screen (top row first)
    confidence: list[list[float]]
    highlights: list[tuple[int, int]] = field(default_factory=list)      # (row, col) of tinted squares
    second: list[list[str]] = field(default_factory=list)                # runner-up symbol for each square


# ---------------------------------------------------------------- finding the board

def _box3(a: np.ndarray) -> np.ndarray:
    """3x3 mean filter without scipy."""
    p = np.pad(a, 1, mode="edge")
    c = p[:-2] + p[1:-1] + p[2:]
    return (c[:, :-2] + c[:, 1:-1] + c[:, 2:]) / 9.0


def _box(a: np.ndarray, r: int) -> np.ndarray:
    """Mean over a (2r+1)-wide window, any radius, via running sums."""
    for axis in (0, 1):
        p = np.concatenate([np.repeat(a.take([0], axis), r + 1, axis), a, np.repeat(a.take([-1], axis), r, axis)], axis)
        c = np.cumsum(p, axis, dtype=np.float64)
        n = a.shape[axis]
        a = ((c.take(np.arange(2 * r + 1, 2 * r + 1 + n), axis) - c.take(np.arange(0, n), axis)) / (2 * r + 1)).astype(np.float32)
    return a


def _corner_map(chan: np.ndarray, d: int) -> np.ndarray:
    """Signed strength of a chequer corner at every pixel (positive: top-left and bottom-right are lighter)."""
    h, w = chan.shape
    out = np.zeros((h, w), np.float32)
    tl = chan[:h - 2 * d, :w - 2 * d]
    tr = chan[:h - 2 * d, 2 * d:]
    bl = chan[2 * d:, :w - 2 * d]
    br = chan[2 * d:, 2 * d:]
    saddle = (tl + br - tr - bl) * 0.5
    spread = np.maximum(np.abs(tl - br), np.abs(tr - bl))
    out[d:h - d, d:w - d] = np.sign(saddle) * np.maximum(np.abs(saddle) - 1.2 * spread, 0)
    return _box(out, d - 1)                 # flat colours give a plateau around each corner: this centres the peak


def _peaks(m: np.ndarray, floor: float, limit: int = 900):
    """Strongest local maxima of |m|, one per 7x7 neighbourhood."""
    a = np.abs(m)
    if a.max() <= floor:
        return np.empty((0, 3), np.float32)
    h, w = a.shape
    bh, bw = h // 7, w // 7
    t = a[:bh * 7, :bw * 7].reshape(bh, 7, bw, 7).transpose(0, 2, 1, 3).reshape(bh, bw, 49)
    k = t.argmax(-1)
    v = np.take_along_axis(t, k[..., None], -1)[..., 0]
    by, bx = np.nonzero(v > floor)
    ky = k[by, bx]
    y = by * 7 + ky // 7
    x = bx * 7 + ky % 7
    s = v[by, bx]
    order = np.argsort(-s)[:limit * 2]
    y, x, s = y[order], x[order], s[order]
    keep: list[int] = []
    taken = np.zeros((h // 4 + 3, w // 4 + 3), bool)          # suppress duplicates across tile borders
    for i in range(len(y)):
        gy, gx = y[i] // 4 + 1, x[i] // 4 + 1
        if taken[gy - 1:gy + 2, gx - 1:gx + 2].any():
            continue
        taken[gy, gx] = True
        keep.append(i)
        if len(keep) >= limit:
            break
    y, x = y[keep], x[keep]
    return np.stack([x, y, np.sign(m[y, x])], 1).astype(np.float32)


def _lattices(p: np.ndarray, lo: float, hi: float):
    """Candidate (x0, y0, square) lattices supported by many corners with alternating sign."""
    if len(p) < 12:
        return []
    x, y, s = p[:, 0], p[:, 1], p[:, 2]
    dx = x[None] - x[:, None]
    dy = y[None] - y[:, None]
    opposite = s[None] * s[:, None] < 0
    right = (np.abs(dy) <= 1.5) & (dx >= lo) & (dx <= hi) & opposite
    down = (np.abs(dx) <= 1.5) & (dy >= lo) & (dy <= hi) & opposite
    bins = np.arange(lo, hi + 1.0, 0.5)
    hist = np.histogram(dx[right], bins)[0] + np.histogram(dy[down], bins)[0]
    if hist.sum() == 0:
        return []
    smooth = np.convolve(hist, [1, 1, 1], "same")
    out = []
    for b in np.argsort(-smooth)[:6]:
        if smooth[b] < 10:
            break
        near = bins[b] + 0.25
        both = np.concatenate([dx[right], dy[down]])
        sq = float(np.median(both[np.abs(both - near) <= 1.0])) if (np.abs(both - near) <= 1.0).any() else near
        if any(abs(sq - o) < 1.5 for o in out):
            continue
        out.append(sq)
    res = []
    for sq in out:
        # Vote for the phase of the lattice, then keep the densest cluster of corners on it.
        tol = max(1.6, sq * 0.035)
        for i in np.argsort(-((right & (np.abs(dx - sq) < tol)).sum(1) + (down & (np.abs(dy - sq) < tol)).sum(1)))[:6]:
            u = (x - x[i]) / sq
            v = (y - y[i]) / sq
            ru, rv = np.round(u), np.round(v)
            on = (np.abs(u - ru) * sq < tol + np.abs(ru) * 0.25) & (np.abs(v - rv) * sq < tol + np.abs(rv) * 0.25) \
                & (np.abs(ru) <= 7) & (np.abs(rv) <= 7) & (((ru + rv) % 2 == 0) == (s == s[i]))
            if on.sum() < 12:
                continue
            # Least-squares refinement of origin and spacing over the supporting corners.
            A = np.concatenate([np.stack([ru[on], np.ones(on.sum()), np.zeros(on.sum())], 1),
                                np.stack([rv[on], np.zeros(on.sum()), np.ones(on.sum())], 1)])
            b = np.concatenate([x[on], y[on]])
            (fs, fx, fy), *_ = np.linalg.lstsq(A, b, rcond=None)
            res.append((float(fx), float(fy), float(fs), ru[on], rv[on], float(s[i])))
    return res


def _corner_samples(img: np.ndarray, x0: float, y0: float, sq: float) -> np.ndarray | None:
    """Colour near each of the four corners of each square -> (4, 8, 8, 3)."""
    h, w = img.shape[:2]
    if x0 < -2 or y0 < -2 or x0 + 8 * sq > w + 2 or y0 + 8 * sq > h + 2:
        return None
    inset = max(1.5, sq * 0.075)
    r = max(0, int(sq * 0.022))
    grid = np.arange(8)
    samples = []
    for oy in (inset, sq - inset):
        for ox in (inset, sq - inset):
            yy = np.clip(np.round(y0 + grid * sq + oy).astype(int), r, h - 1 - r)
            xx = np.clip(np.round(x0 + grid * sq + ox).astype(int), r, w - 1 - r)
            patch = 0
            for j in range(-r, r + 1):
                for i in range(-r, r + 1):
                    patch = patch + img[yy[:, None] + j, xx[None, :] + i].astype(np.float32)
            samples.append(patch / (2 * r + 1) ** 2)
    return np.stack(samples)


def _corner_colours(img: np.ndarray, x0: float, y0: float, sq: float) -> np.ndarray | None:
    """Background colour of each square -> (8, 8, 3)."""
    c = _corner_samples(img, x0, y0, sq)
    return None if c is None else np.median(c, 0)


_LIGHT = (np.add.outer(np.arange(8), np.arange(8)) % 2 == 0)          # top-left square is always light


def _score(img: np.ndarray, x0: float, y0: float, sq: float) -> float:
    c = _corner_colours(img, x0, y0, sq)
    if c is None:
        return 0.0
    light, dark = np.median(c[_LIGHT], 0), np.median(c[~_LIGHT], 0)
    gap = float(np.linalg.norm(light - dark))
    if gap < 14 or light.sum() <= dark.sum():
        return 0.0
    dl, dd = np.linalg.norm(c - light, axis=2), np.linalg.norm(c - dark, axis=2)
    right = np.where(_LIGHT, dl < dd, dd < dl)
    tight = np.where(_LIGHT, dl, dd) < max(10.0, gap * 0.45)
    return float(0.5 * right.mean() + 0.5 * (right & tight).mean())


def find_board(img: np.ndarray) -> Board | None:
    """img: height x width x 3, uint8. Returns the most board-like region, or None."""
    h, w = img.shape[:2]
    best: Board | None = None
    # Work at a size where a corner patch of a few pixels suits both thumbnail and full-screen boards.
    longest = max(h, w)
    for target, d, lo, hi in ((1000, 4, 24, 130), (1900, 3, 18, 96), (3800, 3, 18, 64)):
        step = max(1, int(round(longest / target)))
        if target == 3800 and longest <= 2600:
            continue                        # only 4K-class screens need the full-resolution pass
        if step > 1:
            hh, ww = h // step * step, w // step * step
            small = img[:hh, :ww].reshape(hh // step, step, ww // step, step, 3).mean((1, 3), dtype=np.float32)
        else:
            small = img.astype(np.float32)
        found = _search(small, d, lo, min(hi, min(small.shape[:2]) / 8 + 1))
        if found:
            x0, y0, sq, sc = found
            x0, y0, sq = (x0 + 0.0) * step, (y0 + 0.0) * step, sq * step
            x0, y0, sq, sc = _refine(img, x0, y0, sq, sc)
            if best is None or sc * (1 + 0.1 * (sq * 8 / min(h, w))) > best.score * (1 + 0.1 * (best.square * 8 / min(h, w))):
                best = Board(x0, y0, sq, sc)
        if best and best.score > 0.93:
            break
    return best if best and best.score >= 0.80 else None


def _search(img: np.ndarray, d: int, lo: float, hi: float):
    luma = _box3(img @ np.array([0.114, 0.587, 0.299], np.float32))
    m = _corner_map(luma, d)
    # Boards whose colours differ mainly in hue (red/green, purple/blue) need a colour channel too.
    chroma = _box3((img[..., 2] - img[..., 0]) * 0.7)
    mc = _corner_map(chroma, d)
    m = np.where(np.abs(mc) > np.abs(m) * 1.3, mc, m)
    best = None
    for floor in (14.0, 6.0):
        pts = _peaks(m, floor)
        for fx, fy, sq, ru, rv, _sign in _lattices(pts, lo, hi):
            if sq < lo * 0.9:
                continue
            # The anchor is one of the 7x7 interior corners, so the board origin lies 1..7 squares up and left of it.
            places = []
            for left in range(-7, 0):
                ox = (ru - left >= 1) & (ru - left <= 7)
                for top in range(-7, 0):
                    places.append((int((ox & (rv - top >= 1) & (rv - top <= 7)).sum()), left, top))
            places.sort(reverse=True)
            for inside, left, top in places[:10]:
                if inside < 10:
                    break
                x0, y0 = fx + left * sq, fy + top * sq
                sc = _score(img, x0, y0, sq)
                rank = sc + 0.004 * inside
                if sc > 0.7 and (best is None or rank > best[4]):
                    best = (x0, y0, sq, sc, rank)
        if best and best[3] > 0.9:
            break
    return best[:4] if best else None


def _refine(img, x0, y0, sq, sc):
    """Nudges the frame by fractions of a square until the grid lines sit on the strongest edges."""
    g = img.astype(np.float32).sum(2)
    h, w = g.shape

    def edge(px, py, s):
        ys = np.clip(np.round(py + (np.arange(32) + 0.5) * s / 4).astype(int), 0, h - 1)
        xs = np.clip(np.round(px + (np.arange(32) + 0.5) * s / 4).astype(int), 0, w - 1)
        gx = np.clip(np.round(px + np.arange(1, 8) * s).astype(int), 2, w - 3)
        gy = np.clip(np.round(py + np.arange(1, 8) * s).astype(int), 2, h - 3)
        return (np.minimum(np.abs(g[ys][:, gx - 1] - g[ys][:, gx]), 120).mean()
                + np.minimum(np.abs(g[gy - 1][:, xs] - g[gy][:, xs]), 120).mean())

    best = (edge(x0, y0, sq), x0, y0, sq)
    for span in (max(1.5, sq * 0.03), 0.6):
        _, cx, cy, cs = best
        for ds in np.linspace(-span / 5, span / 5, 7):
            for ex in np.linspace(-span, span, 7):
                for ey in np.linspace(-span, span, 7):
                    e = edge(cx + ex - 4 * ds, cy + ey - 4 * ds, cs + ds)
                    if e > best[0]:
                        best = (e, cx + ex - 4 * ds, cy + ey - 4 * ds, cs + ds)
    _, x, y, s = best
    s2 = _score(img, x, y, s)
    return (x, y, s, s2) if s2 >= sc - 0.02 else (x0, y0, sq, sc)


# ---------------------------------------------------------------- reading the squares

def cut_squares(img: np.ndarray, b: Board) -> np.ndarray:
    """Area-averaged crops of the 64 squares -> (64, SIZE, SIZE, 3) float32."""
    n = SIZE * 8
    h, w = img.shape[:2]
    out = np.empty((n, n, 3), np.float32)
    # Integral-image resampling: exact box filter for any scale, no OpenCV or Pillow needed.
    y0, x0 = max(0, int(b.y) - 1), max(0, int(b.x) - 1)
    y1, x1 = min(h, int(b.y + 8 * b.square) + 3), min(w, int(b.x + 8 * b.square) + 3)
    crop = img[y0:y1, x0:x1].astype(np.float64)
    integral = np.zeros((crop.shape[0] + 1, crop.shape[1] + 1, 3))
    integral[1:, 1:] = crop.cumsum(0).cumsum(1)
    ey = np.clip(b.y - y0 + np.arange(n + 1) * b.square / SIZE, 0, crop.shape[0])
    ex = np.clip(b.x - x0 + np.arange(n + 1) * b.square / SIZE, 0, crop.shape[1])

    def at(ys, xs):
        iy, ix = np.minimum(ys.astype(int), crop.shape[0] - 1), np.minimum(xs.astype(int), crop.shape[1] - 1)
        fy, fx = (ys - iy)[:, None, None], (xs - ix)[None, :, None]
        a, c = integral[iy][:, ix], integral[iy][:, ix + 1]
        d, e = integral[iy + 1][:, ix], integral[iy + 1][:, ix + 1]
        return (a * (1 - fx) + c * fx) * (1 - fy) + (d * (1 - fx) + e * fx) * fy

    t = at(ey, ex)
    area = np.maximum(np.diff(ey)[:, None, None] * np.diff(ex)[None, :, None], 1e-6)
    out[:] = (t[1:, 1:] - t[:-1, 1:] - t[1:, :-1] + t[:-1, :-1]) / area
    return out.reshape(8, SIZE, 8, SIZE, 3).transpose(0, 2, 1, 3, 4).reshape(64, SIZE, SIZE, 3)


class BoardReader:
    """Tiny convolutional network (about 120 thousand weights) evaluated with numpy matrix products."""

    def __init__(self, path: str | None = None):
        path = path or os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "board_net.npz")
        with np.load(path) as z:
            self.w = {k: z[k].astype(np.float32) for k in z.files}

    def _forward(self, x: np.ndarray) -> np.ndarray:
        w = self.w
        x = (x - 128.0) / 64.0
        for i in range(3):
            k = w[f"c{i}"]
            n, h, ww, c = x.shape
            p = np.pad(x, ((0, 0), (1, 1), (1, 1), (0, 0)))
            v = np.lib.stride_tricks.sliding_window_view(p, (3, 3), axis=(1, 2))         # n,h,w,c,3,3
            cols = v.transpose(0, 1, 2, 4, 5, 3).reshape(n * h * ww, 9 * c)
            x = (cols @ k.reshape(9 * c, -1)).reshape(n, h, ww, -1) * w[f"g{i}"] + w[f"b{i}"]
            np.maximum(x, 0, out=x)
            x = x.reshape(n, h // 2, 2, ww // 2, 2, -1).max((2, 4))
        x = x.reshape(len(x), -1)
        x = np.maximum(x @ w["f0"] + w["fb0"], 0)
        x = x @ w["f1"] + w["fb1"]
        e = np.exp(x - x.max(1, keepdims=True))
        return e / e.sum(1, keepdims=True)

    def read(self, img: np.ndarray) -> Reading | None:
        """img: height x width x 3 in blue-green-red order, uint8."""
        b = find_board(img)
        if b is None:
            return None
        p = self._forward(cut_squares(img, b))
        order = np.argsort(-p, 1)
        best, second = order[:, 0], order[:, 1]
        conf = p[np.arange(64), best]
        grid = ["".join(SYMBOLS[i] for i in best[r * 8:r * 8 + 8]) for r in range(8)]
        return Reading(b, grid, conf.reshape(8, 8).round(3).tolist(), _highlights(img, b),
                       [[SYMBOLS[i] for i in second[r * 8:r * 8 + 8]] for r in range(8)])


def _highlights(img: np.ndarray, b: Board) -> list[tuple[int, int]]:
    """Squares tinted as a whole compared with the rest: normally the last move played.

    All four corners must differ, so coordinates, resize handles and piece edges do not count.
    """
    samples = _corner_samples(img, b.x, b.y, b.square)
    if samples is None:
        return []
    c = np.median(samples, 0)
    light, dark = np.median(c[_LIGHT], 0), np.median(c[~_LIGHT], 0)
    base = np.where(_LIGHT[..., None], light, dark)
    off = np.linalg.norm(samples - base, axis=3).min(0)
    limit = max(20.0, 0.2 * float(np.linalg.norm(light - dark)))
    ys, xs = np.nonzero(off > limit)
    return [(int(r), int(k)) for r, k in zip(ys, xs)] if len(ys) <= 6 else []
