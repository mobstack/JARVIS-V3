"""Takes JARVIS's own voice out of the microphone sound, so that a "stop" can be heard while he speaks.

He knows what he is playing. A filter learns, during the answer, how it reaches the microphone (delay, room, speakers) and subtracts it:
a frequency-domain Kalman filter in partitions, which keeps still by itself while somebody else talks.
"""
from __future__ import annotations

import numpy as np

N, PARTS = 512, 12                                  # 32 ms per block, 384 ms of delay and room in all
KEEP = 0.9995                                       # how slowly the room is assumed to change


class Echo:
    def __init__(self):
        bins = N + 1
        self.w = np.zeros((PARTS, bins), np.complex64)
        self.x = np.zeros((PARTS, bins), np.complex64)
        self.p = np.full((PARTS, bins), 1.0, np.float32)
        self.noise = np.full(bins, 1e-2, np.float32)
        self.old = np.zeros(N, np.float32)
        self.mic = self.ref = np.zeros(0, np.float32)
        self.last = 0.0

    def clean(self, mic: np.ndarray, ref: np.ndarray) -> np.ndarray:
        """Two equally long pieces at 16 kHz, in step. Returns what is left; it lags by less than one block."""
        self.mic, self.ref = np.concatenate([self.mic, mic]), np.concatenate([self.ref, ref])
        out = []
        while len(self.mic) >= N:
            out.append(self._block(self.mic[:N], self.ref[:N]))
            self.mic, self.ref = self.mic[N:], self.ref[N:]
        return np.concatenate(out) if out else np.zeros(0, np.float32)

    def _block(self, d, x):
        self.x = np.roll(self.x, 1, 0)
        self.x[0] = np.fft.rfft(np.concatenate([self.old, x]))
        self.old = x
        e = d - np.fft.irfft((self.w * self.x).sum(0))[N:]
        if float(np.dot(e, e)) > 4 * float(np.dot(d, d)) + 1e-6:      # it has learnt nonsense: start again
            self.w[:], self.p[:] = 0, 1.0
            e = d
        spectrum = np.fft.rfft(np.concatenate([np.zeros(N, np.float32), e]))
        self.noise = 0.7 * self.noise + 0.3 * np.abs(spectrum) ** 2
        power = np.abs(self.x) ** 2
        gain = self.p * np.conj(self.x) / ((self.p * power).sum(0) + 2 * self.noise + 1e-6)
        step = np.fft.irfft(gain * spectrum, axis=1)
        step[:, N:] = 0                                              # a filter of this length only: no wrapping round
        self.w = (self.w + np.fft.rfft(step, axis=1)).astype(np.complex64)
        self.p = np.maximum(KEEP * (1 - 0.5 * (gain * self.x).real) * self.p + (1 - KEEP) * np.abs(self.w) ** 2, 1e-8).astype(np.float32)
        return e.astype(np.float32)


def at_16k(pcm: np.ndarray, before: float, n: int) -> np.ndarray:
    """Stretches a piece of any rate to n samples, joined to the piece before it by its last sample."""
    x = np.concatenate([[before], pcm])
    return np.interp(np.arange(1, n + 1) * len(pcm) / n, np.arange(len(x)), x).astype(np.float32)
