"""Speech in both directions, computed locally with sherpa-onnx."""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np

THREADS = max(1, min(4, (os.cpu_count() or 2) // 2 + (1 if (os.cpu_count() or 2) <= 4 else 0)))


# ---------------------------------------------------------------- hearing

class Ears:
    """Speech to text with NVIDIA Parakeet (110 million weights, English, int8)."""

    def __init__(self, folder: Path):
        import sherpa_onnx as so
        self._rec = so.OfflineRecognizer.from_transducer(
            encoder=str(folder / "encoder.int8.onnx"), decoder=str(folder / "decoder.int8.onnx"),
            joiner=str(folder / "joiner.int8.onnx"), tokens=str(folder / "tokens.txt"),
            num_threads=THREADS, model_type="nemo_transducer")

    def wake(self) -> None:
        """A fraction of a second of silence through the whole model, so that all of it is in memory when your words arrive."""
        s = self._rec.create_stream()
        s.accept_waveform(16000, np.zeros(8000, np.float32))
        self._rec.decode_stream(s)

    def transcribe(self, pcm: bytes, rate: int, plain: bool = False) -> str:
        """plain: exactly what was heard, without repairing JARVIS's name."""
        x = np.frombuffer(pcm[: len(pcm) & ~1], np.int16).astype(np.float32) / 32768
        x = trim(x, rate)
        if len(x) < rate * 0.12:
            return ""
        peak = float(np.max(np.abs(x)))
        if peak < 0.004:
            return ""
        x = x * min(20.0, 0.7 / peak)                                # quiet microphones: bring speech to a normal level
        pad = np.zeros(int(rate * 0.12), np.float32)                 # words at the very edge are recognised better with a little air
        out = []
        for part in split_long(x, rate):
            s = self._rec.create_stream()
            s.accept_waveform(rate, np.concatenate([pad, part, pad]))
            self._rec.decode_stream(s)
            out.append(s.result.text.strip())
        text = " ".join(t for t in out if t)
        return text if plain else tidy(text)


class Name:
    """Notices "Hey Jarvis" in a stream of sound (sherpa-onnx keyword spotter, 3 million weights)."""

    STOP = "▁ST O P :2.0 #0.15 @STOP"

    def __init__(self, folder: Path):
        import sherpa_onnx as so
        f = lambda n: str(folder / f"{n}-epoch-12-avg-2-chunk-16-left-64.int8.onnx")          # noqa: E731
        self._k = so.KeywordSpotter(tokens=str(folder / "tokens.txt"), encoder=f("encoder"), decoder=f("decoder"), joiner=f("joiner"), num_threads=1, provider="cpu",
                                    keywords_file=str(Path(__file__).resolve().parent.parent / "assets" / "wake_word.txt"))
        self._s = self._k.create_stream()
        self.restart()

    def restart(self) -> None:
        """He begins to speak: from here on "stop" counts too, in the sound his own voice was taken out of."""
        self._over, self._peak = self._k.create_stream(self.STOP), 0.0

    def over_him(self, x: np.ndarray) -> str:
        """"STOP", "HEY_JARVIS" or nothing."""
        self._peak = max(self._peak * 0.98, float(np.abs(x).max()) if len(x) else 0.0)
        self._over.accept_waveform(16000, x * min(8.0, 0.3 / max(0.001, self._peak)))
        word = ""
        while self._k.is_ready(self._over):
            self._k.decode_stream(self._over)
            found = self._k.get_result(self._over)
            if found:
                self._k.reset_stream(self._over)
                word = found
        return word

    def heard(self, pcm: bytes) -> bool:
        self._s.accept_waveform(16000, np.frombuffer(pcm[: len(pcm) & ~1], np.int16).astype(np.float32) / 32768)
        hit = False
        while self._k.is_ready(self._s):
            self._k.decode_stream(self._s)
            if self._k.get_result(self._s):
                self._k.reset_stream(self._s)
                hit = True
        return hit


def _energy(x: np.ndarray, rate: int, ms: int = 20) -> np.ndarray:
    n = int(rate * ms / 1000)
    k = len(x) // n
    return np.sqrt(np.mean(x[: k * n].reshape(k, n) ** 2, 1)) if k else np.zeros(0, np.float32)


def trim(x: np.ndarray, rate: int) -> np.ndarray:
    """Cuts silence before and after speech, relative to the room's own noise."""
    e = _energy(x, rate)
    if len(e) < 5:
        return x
    floor = float(np.percentile(e, 10))
    limit = max(0.0016, floor * 2.2, float(e.max()) * 0.035)
    loud = np.nonzero(e > limit)[0]
    if not len(loud):
        return x[:0] if e.max() < 0.0016 else x
    n = int(rate * 0.02)
    return x[max(0, loud[0] - 10) * n: (loud[-1] + 13) * n]


def split_long(x: np.ndarray, rate: int, limit: float = 24.0):
    """Very long recordings are cut at their quietest moments so memory stays flat."""
    while len(x) > limit * rate:
        a, b = int(rate * (limit - 9)), int(rate * limit)
        e = _energy(x[a:b], rate, 100)
        cut = a + (int(np.argmin(e)) * 2 + 1) * int(rate * 0.1) // 2
        yield x[:cut]
        x = x[cut:]
    yield x


_NAME = ("jervis", "jarvus", "jarves", "jarvis's", "jarviss", "travis", "jarvi", "charvis", "jharvis", "javis", "yarvis", "garvis", "jarbis", "chavis")


def tidy(text: str) -> str:
    """Repairs the one word speech models get wrong most often: the assistant's own name."""
    words = text.split()
    for i, w in enumerate(words[:3]):
        bare = w.strip(".,!?").lower()
        if bare in _NAME:
            words[i] = w.lower().replace(bare, "Jarvis")
    return " ".join(words)


# ---------------------------------------------------------------- speaking

class Voice:
    """Text to speech. Two voices share this code: 'swift' (Piper) and 'studio' (Kokoro)."""

    def __init__(self, kind: str, folder: Path):
        import sherpa_onnx as so
        self.kind = kind
        d = str(folder)
        data = os.path.join(d, "espeak-ng-data")
        if kind == "studio":
            k = so.OfflineTtsKokoroModelConfig(model=os.path.join(d, "model.onnx"), voices=os.path.join(d, "jarvis-voice.bin"),
                                               tokens=os.path.join(d, "tokens.txt"), data_dir=data,
                                               lexicon=os.path.join(d, "lexicon-gb-en.txt"), length_scale=1.0)
            model = so.OfflineTtsModelConfig(kokoro=k, num_threads=THREADS)
            self.sid, self.pace, self.pitch = 0, 0.93, 0.965
        else:
            onnx = next(p for p in os.listdir(d) if p.endswith(".onnx"))
            v = so.OfflineTtsVitsModelConfig(model=os.path.join(d, onnx), tokens=os.path.join(d, "tokens.txt"), data_dir=data,
                                             noise_scale=0.60, noise_scale_w=0.72, length_scale=1.0)
            model = so.OfflineTtsModelConfig(vits=v, num_threads=THREADS)
            self.sid, self.pace, self.pitch = 0, 1.06, 0.965         # a touch deeper than the original recording
        self._tts = so.OfflineTts(so.OfflineTtsConfig(model=model, max_num_sentences=1))
        self.rate = self._tts.sample_rate

    def wake(self) -> None:
        self._tts.generate("Yes.", sid=self.sid, speed=1.5)

    def say(self, text: str, speed: float = 1.0) -> tuple[bytes, int]:
        a = self._tts.generate(text, sid=self.sid, speed=max(0.5, min(2.0, speed * self.pace / self.pitch)))
        x = np.asarray(a.samples, np.float32)
        if not len(x):
            return b"", self.rate
        x = master(x, a.sample_rate, self.pitch)
        return (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes(), a.sample_rate


_curves: dict = {}


def master(x: np.ndarray, rate: int, pitch: float) -> np.ndarray:
    """Finishing touches: slightly deeper, warmer low end, clear consonants, even loudness. No effects."""
    if pitch != 1.0:                                                  # resampling lowers pitch and formants together, like a larger speaker
        n = int(len(x) / pitch)
        x = np.interp(np.arange(n) * pitch, np.arange(len(x)), x).astype(np.float32)
    x = _shorten_edges(x, rate)
    n = 1 << int(np.ceil(np.log2(len(x) + 2048)))
    key = (n, rate)
    if key not in _curves:
        f = np.fft.rfftfreq(n, 1 / rate)
        db = 2.6 * np.exp(-0.5 * (np.log2(np.maximum(f, 1) / 130) / 0.75) ** 2)       # warmth
        db -= 1.6 * np.exp(-0.5 * (np.log2(np.maximum(f, 1) / 420) / 0.5) ** 2)       # less boxiness
        db += 1.8 * np.exp(-0.5 * (np.log2(np.maximum(f, 1) / 3200) / 0.55) ** 2)     # presence
        db -= 2.2 / (1 + np.exp(-(f - 7600) / 500))                                    # soften hiss
        g = 10 ** (db / 20)
        g[f < 55] *= (f[f < 55] / 55) ** 2                                             # no rumble
        _curves[key] = g.astype(np.float32)
        while len(_curves) > 6:
            _curves.pop(next(iter(_curves)))
    y = np.fft.irfft(np.fft.rfft(x, n) * _curves[key], n)[: len(x)].astype(np.float32)
    voiced = y[np.abs(y) > 0.02]
    level = float(np.sqrt(np.mean(voiced ** 2))) if len(voiced) else 0.0
    if level > 0:
        y *= 0.14 / level
    y = np.tanh(y * 1.05) / np.tanh(1.05) if float(np.max(np.abs(y))) > 0.9 else y    # gentle limiter
    k = min(len(y) // 2, rate // 200)
    if k:
        ramp = np.linspace(0, 1, k, dtype=np.float32)
        y[:k] *= ramp
        y[-k:] *= ramp[::-1]
    return y


def _shorten_edges(x: np.ndarray, rate: int) -> np.ndarray:
    """Removes the models' dead air at both ends; the pauses between sentences are added on purpose instead."""
    loud = np.nonzero(np.abs(x) > 0.012)[0]
    if not len(loud):
        return x
    return x[max(0, loud[0] - rate // 50): min(len(x), loud[-1] + rate // 14)]


def blend_voice(source: Path, target: Path, speakers: int, recipe: dict[int, float]) -> None:
    """Creates JARVIS's own voice by mixing several British voices in Kokoro's style space.

    The file keeps its original size (the engine checks it); slot 0 becomes the new voice.
    """
    a = np.fromfile(source, np.float32).reshape(speakers, -1)
    total = sum(recipe.values())
    a[0] = sum(a[i] * (w / total) for i, w in recipe.items())
    a.tofile(target)
