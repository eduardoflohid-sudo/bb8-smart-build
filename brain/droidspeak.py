"""
BB-8's voice: no words, only droid beeps (like in the films).

Every phrase is made fresh, so BB-8 never sounds exactly the same twice. A phrase is a few
"syllables" (chirps, warbles, blips, trills, whistles) whose pitch, speed and shape depend
on the emotion. Longer meanings get longer phrases, so a long answer "sounds" long.

    wav = phrase("happy", syllables=5)      # 16 kHz mono 16-bit WAV bytes for the head's /play

Try it on your Mac:  python droidspeak.py   (plays every emotion through the Mac speaker)
"""

import io
import random
import wave

import numpy as np

SR = 16000

# pitch range (Hz), tempo (1 = normal, bigger = faster), syllable mix, how the phrase ends, loudness
EMOTIONS = {
    "happy":    dict(lo=1100, hi=2700, tempo=1.2, mix={"chirp": 4, "warble": 3, "blip": 2}, end="up", vol=0.8),
    "excited":  dict(lo=1400, hi=3200, tempo=1.6, mix={"chirp": 3, "blip": 3, "trill": 3, "warble": 1}, end="up", vol=0.9),
    "curious":  dict(lo=700, hi=2200, tempo=1.0, mix={"chirp": 3, "warble": 2, "blip": 1}, end="question", vol=0.75),
    "sad":      dict(lo=350, hi=1200, tempo=0.6, mix={"whistle": 4, "warble": 1}, end="down", vol=0.6),
    "scared":   dict(lo=1700, hi=3400, tempo=1.8, mix={"trill": 4, "blip": 3, "chirp": 1}, end="down", vol=0.9),
    "alert":    dict(lo=2000, hi=2500, tempo=1.4, mix={"blip": 1}, end="flat", vol=0.8),
    "thinking": dict(lo=900, hi=2500, tempo=1.5, mix={"blip": 5, "chirp": 1}, end="flat", vol=0.55),
    "sleepy":   dict(lo=250, hi=900, tempo=0.45, mix={"whistle": 3, "warble": 1}, end="down", vol=0.45),
    "proud":    dict(lo=1000, hi=2600, tempo=1.1, mix={"warble": 3, "chirp": 2}, end="up", vol=0.85),
    "love":     dict(lo=800, hi=1800, tempo=0.8, mix={"warble": 3, "whistle": 2}, end="up", vol=0.7),
    "yes":      dict(lo=1300, hi=2600, tempo=1.3, mix={"chirp": 1}, end="up", vol=0.8),
    "no":       dict(lo=450, hi=1100, tempo=1.0, mix={"whistle": 1}, end="down", vol=0.8),
}
MAX_SECONDS = 3.0               # real BB-8 phrases are short; longer meanings go on the translator
AVG_LEN = {"blip": 0.045, "chirp": 0.10, "warble": 0.20, "trill": 0.15, "whistle": 0.375}
DEFAULT_SYLLABLES = {"yes": 2, "no": 2, "alert": 3, "sleepy": 2, "sad": 2, "thinking": 6}


def syllables_for(text, emotion="happy"):
    """How long a phrase should be: short for a reaction, longer for a long meaning."""
    if not text:
        return DEFAULT_SYLLABLES.get(emotion, 3)
    return int(min(10, max(2, 2 + len(text.split()) // 4)))


def _tone(freq, vol, harm=0.18):
    """A sine with a little 2nd harmonic, following a frequency curve (Hz per sample)."""
    phase = 2 * np.pi * np.cumsum(freq) / SR
    return vol * (np.sin(phase) + harm * np.sin(2 * phase)) / (1 + harm)


def _env(n, attack=0.08, release=0.25):
    t = np.linspace(0, 1, n, endpoint=False)
    return np.minimum(1, np.minimum(t / attack, (1 - t) / release)).clip(0, 1)


def _syllable(kind, lo, hi, tempo, rng, last=None):
    """One sound. `last` = 'up' | 'down' | 'question' shapes the final syllable."""
    span = hi - lo
    if kind == "blip":
        n = int(SR * rng.uniform(0.03, 0.06) / tempo)
        f = np.full(n, lo + span * rng.random())
    elif kind == "chirp":
        n = int(SR * rng.uniform(0.06, 0.14) / tempo)
        a, b = lo + span * rng.random(), lo + span * rng.random()
        t = np.linspace(0, 1, n) ** rng.choice([0.5, 1.0, 2.0])
        f = a + (b - a) * t
    elif kind == "warble":                        # BB-8's signature wobbly tone
        n = int(SR * rng.uniform(0.12, 0.28) / tempo)
        t = np.arange(n) / SR
        base = lo + span * rng.uniform(0.3, 0.8)
        f = base + rng.uniform(150, 450) * np.sin(2 * np.pi * rng.uniform(16, 32) * t)
        f += np.linspace(0, rng.uniform(-300, 300), n)
    elif kind == "trill":                         # fast flutter between two notes
        n = int(SR * rng.uniform(0.10, 0.20) / tempo)
        t = np.arange(n) / SR
        a = lo + span * rng.random()
        f = a + rng.uniform(250, 600) * (np.sin(2 * np.pi * rng.uniform(35, 55) * t) > 0)
    else:                                         # whistle: long smooth glide
        n = int(SR * rng.uniform(0.25, 0.5) / tempo)
        a, b = lo + span * rng.uniform(0.5, 1.0), lo + span * rng.uniform(0.0, 0.4)
        f = a + (b - a) * np.linspace(0, 1, n) ** 0.7
    if last == "up":
        f = np.linspace(f[0], max(f[0], hi) * 1.1, len(f))
    elif last == "down":
        f = np.linspace(max(f[0], lo * 1.5), lo * 0.8, len(f))
    elif last == "question":                      # the rising "hm?" at the end of a question
        n = int(SR * 0.22 / tempo)
        f = lo + (hi * 1.15 - lo) * np.linspace(0, 1, n) ** 2
    return f


def phrase(emotion="happy", syllables=None, seed=None, as_samples=False):
    """A fresh droid phrase for this emotion. Returns WAV bytes (or float samples)."""
    p = EMOTIONS.get(emotion, EMOTIONS["happy"])
    rng = np.random.default_rng(seed if seed is not None else random.getrandbits(32))
    kinds, weights = zip(*p["mix"].items())
    weights = np.array(weights, float) / sum(weights)
    per_syllable = (sum(w * AVG_LEN[k] for k, w in zip(kinds, weights)) + 0.06) / p["tempo"]
    n = min(syllables or DEFAULT_SYLLABLES.get(emotion, 3), max(2, int(MAX_SECONDS / per_syllable)))
    parts = [np.zeros(int(SR * 0.02))]
    for i in range(n):
        final = i == n - 1
        kind = rng.choice(kinds, p=weights)
        f = _syllable(kind, p["lo"], p["hi"], p["tempo"],
                      rng, last=p["end"] if final and p["end"] != "flat" else None)
        loud = p["vol"] * rng.uniform(0.75, 1.0)
        parts.append(_tone(f, loud) * _env(len(f)))
        gap = rng.uniform(0.015, 0.07) / p["tempo"]
        if rng.random() < 0.2:
            gap *= 3                               # an occasional pause, like a breath
        parts.append(np.zeros(int(SR * gap)))
    samples = np.concatenate(parts) * 0.5
    if as_samples:
        return samples
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


if __name__ == "__main__":                        # hear every emotion on this computer
    import os
    import subprocess
    import sys
    import tempfile
    for emo in EMOTIONS:
        print(emo)
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            f.write(phrase(emo, syllables_for("", emo) + 2))
        player = ["afplay"] if sys.platform == "darwin" else ["aplay", "-q"]
        subprocess.run(player + [f.name])
        os.unlink(f.name)
