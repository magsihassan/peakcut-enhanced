"""The professional touches a clip can have: the edit itself (cut parts, a slow-motion moment, a teaser up front),
sound effects, colour looks, cleaner voice, and bleeped swearing.

Everything here is worked out from numbers (times, loudness), so it can be tested without making a video. The
video itself is put together in render.py. Every touch is off unless asked for."""
import re
import subprocess
from pathlib import Path

import numpy as np

from . import config
from .media import NO_WINDOW

SR = 48000                 # sample rate of the sound effects track


# ---------------------------------------------------------------- the edit: which parts of the clip play, in order
RAMP_SPEED = 0.5           # the big moment plays at half speed
RAMP_BEFORE, RAMP_AFTER = 0.25, 0.75     # seconds of it slowed, around the moment


class Timeline:
    """The clip as it plays: pieces of the source clip in order, each at its own speed.

    A teaser (cold open) can come first, the parts cut out are left out, and one piece can be slowed down.
    `at(t)` says where a moment of the source clip lands in the finished clip (more than once when it is also in
    the teaser), so captions, emoji and effects can follow the edit."""

    def __init__(self, dur, cuts=(), teaser=None, ramp=None):
        self.src_dur = dur
        keeps, at = [], 0.0
        for a, b in sorted(cuts):
            if a > at:
                keeps.append((at, a))
            at = max(at, b)
        if dur > at:
            keeps.append((at, dur))
        pieces = []
        if teaser:
            pieces.append((teaser[0], teaser[1], 1.0, "teaser"))
        self.ramp = None
        for x, y in keeps:
            if ramp and x <= ramp[0] and ramp[1] <= y:
                self.ramp = ramp
                for a, b, sp in ((x, ramp[0], 1.0), (ramp[0], ramp[1], RAMP_SPEED), (ramp[1], y, 1.0)):
                    if b - a > 0.04:
                        pieces.append((a, b, sp, "main"))
            elif y - x > 0.04:
                pieces.append((x, y, 1.0, "main"))
        self.segs, out = [], 0.0
        for a, b, sp, kind in pieces:
            self.segs.append((round(a, 3), round(b, 3), sp, round(out, 3), kind))
            out += (b - a) / sp
        self.dur = round(out, 3)
        self.plain = (len(self.segs) == 1 and self.segs[0][2] == 1.0 and self.segs[0][0] <= 0.001
                      and abs(self.segs[0][1] - dur) < 0.001)
        # where one piece ends and a piece from somewhere else starts: the jump cuts
        self.joins = [o for i, (a, b, sp, o, k) in enumerate(self.segs)
                      if i and (abs(self.segs[i - 1][1] - a) > 0.01 or self.segs[i - 1][4] != k)]

    def at(self, t) -> list:
        """Every moment of the finished clip that shows source time t."""
        return [round(o + (t - a) / sp, 3) for a, b, sp, o, k in self.segs if a <= t < b]

    def source(self, u) -> float:
        """The moment of the source clip that plays at u seconds into the finished clip."""
        for a, b, sp, o, _k in self.segs:
            if u < o + (b - a) / sp:
                return a + max(0.0, u - o) * sp
        a, b, sp, o, _k = self.segs[-1] if self.segs else (0, 0, 1, 0, "")
        return b

    def main(self, t):
        """Where source time t plays in the clip itself (not in the teaser), or None if it was cut out."""
        got = [o + (t - a) / sp for a, b, sp, o, k in self.segs if k == "main" and a <= t < b]
        return round(got[0], 3) if got else None

    def words(self, words) -> list:
        """Words placed where they are heard in the finished clip. A word said in a cut part is gone, and a word
        in the teaser is shown there too."""
        out = []
        for w in words:
            mid = (w["s"] + w["e"]) / 2
            for a, b, sp, o, k in self.segs:
                if a <= mid < b:
                    out.append(dict(w, s=round(o + (max(w["s"], a) - a) / sp, 3), e=round(o + (min(w["e"], b) - a) / sp, 3)))
        return sorted(out, key=lambda w: w["s"])

    def stretches(self) -> list:
        """The finished clip split at its jump cuts: [(from, to)]."""
        marks = [0.0] + self.joins + [self.dur]
        return [(marks[i], marks[i + 1]) for i in range(len(marks) - 1) if marks[i + 1] - marks[i] > 0.01]


def ramp_for(levels, dur, cuts, step=0.1):
    """The stretch to slow down: around the loudest moment of the clip (the same one a teaser opens on), or the
    next loudest if that one is too near a cut or an end."""
    if levels is None or len(levels) < 20:
        return None
    sm = np.convolve(levels, np.ones(3) / 3, mode="same")
    order = np.argsort(-sm[: max(1, len(sm) - 5)])
    base = float(np.median(sm))
    for i in order[:40]:
        if float(sm[i]) < base + 8:
            return None
        m = float(i) * step
        a, b = m - RAMP_BEFORE, m + RAMP_AFTER
        if a < 0.5 or b > dur - 0.3:
            continue
        if any(x < b and a < y for x, y in cuts):
            continue
        return (round(a, 2), round(b, 2))
    return None


def biggest_moment(levels, dur, step=0.1):
    """The loudest moment of the clip, clear of its very start and end, or None if nothing stands out."""
    if levels is None or len(levels) < 20:
        return None
    sm = np.convolve(levels, np.ones(3) / 3, mode="same")
    i = int(np.argmax(sm[: max(1, len(sm) - 5)]))
    if float(sm[i]) < float(np.median(sm)) + 8:
        return None
    return round(i * step, 2)


def teaser_near(words, moment, dur):
    """A teaser to open on when the AI didn't pick one: the words around the loudest moment."""
    if moment is None or moment < 3.0:
        return None
    a, b = moment - 0.8, moment + 1.6
    inside = [w for w in words if a - 0.6 <= w["s"] <= b]
    if inside:
        a, b = min(a, inside[0]["s"]), max(b, min(inside[-1]["e"], moment + 3.0))
    a, b = max(0.0, a), min(dur, b)
    return (round(a, 2), round(b, 2)) if b - a >= 1.0 else None


HAND_TEASER = (0.5, 10.0)     # the shortest and longest cold open someone can choose by hand, in seconds


def hand_teaser(at, dur):
    """A cold open chosen by hand, in seconds of the clip: used as it is, only kept inside the clip."""
    try:
        a, b = (float(v) for v in at[:2])
    except (TypeError, ValueError, IndexError):
        return None
    a, b = max(0.0, a), min(dur, b)
    if b - a < HAND_TEASER[0]:
        return None
    return (round(a, 2), round(min(b, a + HAND_TEASER[1]), 2))


# ---------------------------------------------------------------- new: reaction stickers
STICKERS = {          # kind -> (text on the sticker, the emoji beside it)
    "lol": ("LOL", "1f602"), "dead": ("I'M DEAD", "1f480"), "noway": ("NO WAY", "1f633"), "omg": ("OMG", "1f631"),
    "fire": ("SHEESH", "1f525"), "fail": ("FAIL", "274c"), "win": ("W", "1f3c6"), "what": ("WHAT?!", "1f92f"),
    "cry": ("BRUH", "1f62d")}
STICKER_MOST = 3
_STICKER_WORDS = {"lol": "lol lmao haha hahaha laughing", "dead": "dead dying died rip", "noway": "no way unbelievable",
                  "what": "what wtf huh", "fail": "fail failed missed oops", "win": "won win clutch gg",
                  "fire": "insane crazy sheesh fire", "cry": "bruh bro", "omg": "omg oh my god scream"}


def stickers_by_rule(words, loud, dur) -> list:
    """Stickers picked without an AI: on the words that call for one, and the loudest moment. [{t, kind}]."""
    out = []
    keys = {k: v.split() for k, v in _STICKER_WORDS.items()}
    for i, w in enumerate(words):
        k = re.sub(r"[^a-z']", "", w["w"].lower())
        two = k + " " + re.sub(r"[^a-z']", "", words[i + 1]["w"].lower()) if i + 1 < len(words) else k
        for kind, ws in keys.items():
            if (k in ws or two in ws) and 0.5 <= w["s"] <= dur - 1.0:
                out.append({"t": round(w["s"], 2), "kind": kind})
                break
    for t in loud[:1]:
        out.append({"t": round(t, 2), "kind": "omg"})
    picked = []
    for it in sorted(out, key=lambda x: x["t"]):
        if all(abs(it["t"] - p["t"]) >= 2.5 for p in picked):
            picked.append(it)
    return picked[:STICKER_MOST]


def snap_teaser(words, a, b, dur):
    """A teaser the AI picked, moved onto whole words and kept short."""
    if not (isinstance(a, (int, float)) and isinstance(b, (int, float))) or b <= a:
        return None
    inside = [w for w in words if w["e"] > a - 0.3 and w["s"] < b + 0.3]
    if inside:
        a, b = inside[0]["s"] - 0.1, inside[-1]["e"] + 0.15
    a, b = max(0.0, a), min(dur, b)
    if b - a > 4.0:
        b = a + 4.0
    if b - a < 1.0 or a < 2.0:
        return None
    return (round(a, 2), round(b, 2))


# ---------------------------------------------------------------- sound effects, made here (no files to license)
def _env(n, attack, release):
    e = np.ones(n)
    a, r = max(1, int(attack * SR)), max(1, int(release * SR))
    e[:a] = np.linspace(0, 1, a)
    e[-r:] *= np.linspace(1, 0, r)
    return e


def _lowpass(x, cut):
    """A simple one-pole low-pass whose cut-off (0..1 per sample) can change over time."""
    y = np.empty_like(x)
    acc = 0.0
    cut = np.broadcast_to(cut, x.shape)
    for i in range(len(x)):
        acc += cut[i] * (x[i] - acc)
        y[i] = acc
    return y


def whoosh(seconds=0.38, seed=1):
    n = int(seconds * SR)
    t = np.linspace(0, 1, n)
    noise = np.random.default_rng(seed).standard_normal(n)
    sweep = 0.02 + 0.35 * np.sin(np.pi * t) ** 2          # opens and closes: air rushing past
    s = _lowpass(noise, sweep) - 0.6 * _lowpass(noise, sweep * 0.15)
    s *= np.sin(np.pi * t) ** 2
    return 0.55 * s / (np.abs(s).max() + 1e-9)


def boom(seconds=1.0, seed=2):
    n = int(seconds * SR)
    t = np.arange(n) / SR
    f = 38 + 75 * np.exp(-t * 7)                            # a deep thud that drops in pitch
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 3.4)
    click = _lowpass(np.random.default_rng(seed).standard_normal(n), 0.25) * np.exp(-t * 55)
    s = np.tanh(1.8 * (body + 0.5 * click))
    return 0.9 * s / (np.abs(s).max() + 1e-9) * _env(n, 0.002, 0.08)


def riser(seconds=1.5, seed=3):
    n = int(seconds * SR)
    t = np.linspace(0, 1, n)
    f = 160 * 2 ** (3.0 * t)                               # climbs three octaves to the moment
    tone = np.sin(2 * np.pi * np.cumsum(f) / SR)
    air = _lowpass(np.random.default_rng(seed).standard_normal(n), 0.03 + 0.4 * t)
    s = (0.35 * tone + air / (np.abs(air).max() + 1e-9)) * t ** 2.2
    return 0.5 * s / (np.abs(s).max() + 1e-9) * _env(n, 0.01, 0.03)


def beep(seconds):
    n = max(1, int(seconds * SR))
    t = np.arange(n) / SR
    return 0.42 * np.sin(2 * np.pi * 1000 * t) * _env(n, 0.005, 0.005)


def pop(seed=1):
    """New: a short bright pop, for a reaction sticker landing on screen."""
    n = int(0.16 * SR)
    t = np.arange(n) / SR
    f = 1250 + 40 * (seed % 7)
    tone = np.sin(2 * np.pi * (f * t - 2600 * t * t)) * np.exp(-t * 32)
    click = np.random.default_rng(seed).standard_normal(n) * np.exp(-t * 400) * 0.25
    return 0.55 * (tone + click)


def fx_track(path: Path, dur, whooshes=(), booms=(), risers_to=(), beeps=(), pops=(), placed=()):
    """One sound track as long as the clip, with every effect where it belongs. Returns False if it is silent."""
    import soundfile as sf
    n = int((dur + 0.1) * SR)
    out = np.zeros(n)

    def put(sound, at):
        i = int(max(0.0, at) * SR)
        if i >= n:
            return
        part = sound[: n - i]
        out[i: i + len(part)] += part

    for t in whooshes:
        put(whoosh(seed=int(t * 10) % 97 + 1), t - 0.19)
    for t in booms:
        put(boom(), t)
    for t in risers_to:
        r = riser()
        put(r, t - len(r) / SR)
    for a, b in beeps:
        put(beep(b - a), a)
    for t in pops:
        put(pop(seed=int(t * 10) % 13 + 1), t)
    loaded = {}
    for t, f, vol in placed:                      # new: the sound effects put on the clip by hand
        if f not in loaded:
            try:
                from . import sfx
                loaded[f] = sfx.load(f)
            except Exception:  # noqa: BLE001 - a sound that can't be read is left out
                loaded[f] = None
        if loaded[f] is not None:
            put(loaded[f] * float(vol), t)
    if not out.any():
        return False
    sf.write(str(path), np.clip(out, -1, 1).astype(np.float32), SR, subtype="PCM_16")
    return True


# ---------------------------------------------------------------- the voice: clean, clear, steady
# A low rumble cut, background hiss taken down, the voice brought forward from the game sound (the voice sits in the
# middle of a stream's stereo, the game is spread wide), and an even level.
VOICE_CLEAN = ("highpass=f=70,afftdn=nr=10:nf=-32:tn=1,aformat=channel_layouts=stereo,"
               "dialoguenhance=original=1:enhance=1.6:voice=2,pan=stereo|FL=FL+FC|FR=FR+FC,"
               "acompressor=threshold=0.125:ratio=3:attack=8:release=180:makeup=1.6")


# ---------------------------------------------------------------- swearing, bleeped
SWEAR_ANYWHERE = ("fuck", "shit", "bitch", "nigg")            # also inside a word: bullshit, motherfucker
SWEAR_START = ("cunt", "asshole", "dick", "pussy", "bastard", "faggot", "fag", "retard", "whore", "slut", "cock", "twat", "wank")
SWEAR_NOT = ("dickens", "cockpit", "cocktail", "cockroach", "scunthorpe", "fagioli")


# new: what happens to the sound of a sworn word. The captions always show it starred (f***).
BLEEP_HOW = {"beep": "Beep over it", "mute": "Mute it (silence)", "muffle": "Muffle it (as if behind a wall)",
             "text": "Leave the sound (captions only)"}
MUTE_FADE = 0.02          # seconds the sound takes to fade out and back in around a muted word, so it doesn't click


def bleep_how(clip) -> str:
    """How a clip hides its swearing: "beep" (the way it always was), "mute", "muffle" or "text"."""
    v = (clip or {}).get("bleep_how")
    return v if v in BLEEP_HOW else "beep"


def _gate(spans) -> str:
    """1 everywhere except over each (start, end), where it is 0, sliding between the two in MUTE_FADE seconds."""
    return "*".join(f"clip((abs(t-{(a + b) / 2:.3f})-{(b - a) / 2:.3f})/{MUTE_FADE},0,1)" for a, b in spans)


def mute_filter(spans) -> str:
    """The sound silent over each (start, end), fading out and back in quickly instead of cutting, so no click.
    The sound is cut into small frames first, so the fade is smooth."""
    return f"asetnsamples=n=128:p=0,volume=volume='{_gate(spans)}':eval=frame"


MUFFLE_HZ = 350           # a muffled word keeps only the sound below this, like a voice through a wall


def muffle_filter(spans) -> str:
    """New: over each (start, end) the sound is muffled instead of silenced: a copy with only its low end is faded
    in while the clear sound fades out, and back again after the word."""
    g = _gate(spans)
    return (f"asetnsamples=n=128:p=0,asplit=2[mfdry][mfwet];"
            f"[mfwet]lowpass=f={MUFFLE_HZ},lowpass=f={MUFFLE_HZ},volume=1.8,volume=volume='1-({g})':eval=frame[mfwet2];"
            f"[mfdry]volume=volume='{g}':eval=frame[mfdry2];[mfdry2][mfwet2]amix=inputs=2:normalize=0")


def is_swear(word: str) -> bool:
    k = re.sub(r"[^a-z]", "", str(word).lower())
    if not k or any(k.startswith(x) for x in SWEAR_NOT):
        return False
    return any(x in k for x in SWEAR_ANYWHERE) or any(k.startswith(x) for x in SWEAR_START)


def masked(word: str) -> str:
    """f***ing: the first letter kept, the rest starred; punctuation stays."""
    m = re.match(r"^(\W*)(\w)(\w*)(\W*)$", str(word))
    if not m:
        return "*" * min(6, len(str(word)))
    return m.group(1) + m.group(2) + "*" * min(6, len(m.group(3))) + m.group(4)


# ---------------------------------------------------------------- colour
LOOKS = {"": "As it is", "vibrant": "Vibrant", "cinematic": "Cinematic", "auto": "Auto fix (brighter, cleaner)"}


def look_filter(look, brightness=None) -> str:
    """The colour of the whole frame."""
    if look == "vibrant":
        return "eq=contrast=1.06:saturation=1.28:gamma=1.02"
    if look == "cinematic":
        # warm highlights, cool shadows, a touch more contrast, edges a little darker (curves are a lookup table:
        # the same look as a colour balance, at a fraction of the work)
        return ("curves=r='0/0 0.25/0.22 0.75/0.79 1/1':b='0/0.04 0.25/0.29 0.75/0.71 1/0.96',"
                "eq=contrast=1.08:saturation=1.06,vignette=angle=PI/5")
    if look == "auto":
        g = 1.0
        if brightness is not None and brightness < 100:                  # a dark stream: lifted, not washed out
            g = round(min(1.45, max(1.0, (100 / max(brightness, 25)) ** 0.5)), 2)
        return f"eq=gamma={g}:contrast=1.05:saturation=1.08"
    return ""


def brightness(src: Path, start: float, end: float):
    """How bright the clip is on average (0-255), from a few frames. None if it can't be told."""
    try:
        p = subprocess.run(["ffmpeg", "-v", "info", "-ss", f"{start:.2f}", "-t", f"{max(1.0, end - start):.2f}", "-i", str(src),
                            "-vf", f"fps=1/{max(1.0, (end - start) / 6):.2f},scale=320:-2,signalstats,"
                            "metadata=print:key=lavfi.signalstats.YAVG", "-an", "-f", "null", "-"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
                           timeout=120)
        vals = [float(v) for v in re.findall(r"lavfi\.signalstats\.YAVG=([\d.]+)", p.stderr)]
        return sum(vals) / len(vals) if vals else None
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- captions that react to the voice
def mark_loud(words, levels, step=0.1):
    """Words said much louder than the rest of the clip get `loud`: they are drawn bigger, in another colour,
    with a shake."""
    if levels is None or not words:
        return words
    means = []
    for w in words:
        seg = levels[max(0, int(w["s"] / step)): int(w["e"] / step) + 1]
        means.append(float(seg.mean()) if len(seg) else -99.0)
    real = [m for m in means if m > -90]
    if len(real) < 4:
        return words
    need = max(float(np.median(real)) + 6, float(np.percentile(real, 85)))
    return [dict(w, loud=True) if m >= need else w for w, m in zip(words, means)]


EXTRA_KEYS = ("jumpcut", "ramp", "impact", "react", "callouts", "sfx", "clean_audio", "bleep", "cold_open", "loop",
              "progress", "endcard", "stickers", "speakers")


def wants_levels(clip) -> bool:
    """Does any touch asked for need to know how loud the clip is, moment by moment?"""
    return any(clip.get(k) for k in ("zoom", "cut_silence", "ramp", "impact", "react", "sfx", "cold_open", "callouts",
                                     "stickers"))


def frames(rate) -> int:
    return int(rate or config.OUT_FPS)


# ---------------------------------------------------------------- a choppy webcam, made smooth
# Many streamers' webcams run at 15 or 30 frames a second inside a 60 fps stream: the face only moves every 2nd or
# 4th frame. Blown up to the full width (facecam on top), that steps visibly next to the smooth game. The missing
# frames are made by motion interpolation on the small webcam picture, before it is enlarged.
# (bilateral motion search over a small area: measured half the work of the thorough settings, and no visible
# difference on a webcam)
CAM_SMOOTH = "minterpolate=fps={rate}:mi_mode=mci:mc_mode=obmc:me_mode=bilat:me=epzs:vsbmc=0:search_param=16"
CAM_LOOK_SECONDS = 3.0     # each stretch of the clip looked at


def _ydif(src, start, seconds, crop):
    p = subprocess.run(["ffmpeg", "-v", "info", "-ss", f"{max(0.0, start):.2f}", "-t", f"{seconds:.2f}", "-i", str(src),
                        "-vf", f"crop={crop},signalstats,metadata=print:key=lavfi.signalstats.YDIF", "-an", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW, timeout=180)
    return [float(v) for v in re.findall(r"lavfi\.signalstats\.YDIF=([\d.]+)", p.stderr)][1:]


def step_of(diffs) -> int:
    """Every how many frames a picture really changes: 4 for a 15 fps webcam in a 60 fps video, 1 if it is smooth.

    A webcam's own clock drifts against the stream's, so the changes don't land in a fixed rhythm: the gaps between
    them are mostly 4 frames, now and then 3 or 5. So the frames that really changed are picked out (well above the
    faint flicker of compression on a repeated frame) and the most common gap between them is the answer."""
    d = np.asarray(diffs, dtype=float)
    if len(d) < 24:
        return 1
    real = np.where(d > max(0.5, 2.5 * float(np.median(d))))[0]
    if len(real) < 12:                          # too little movement to tell: left as it is
        return 1
    gaps = np.diff(real)
    counts = np.bincount(gaps)
    k = int(np.argmax(counts))
    if k < 2 or k > 6 or counts[k] < 0.45 * len(gaps) or (gaps == 1).mean() > 0.2:
        return 1
    return k


def webcam_rate(src, start, end, box, src_fps) -> float:
    """How many times a second the webcam really changes (its own frame rate), or 0 if it keeps up with the video.
    A few short stretches across the clip are looked at, and two of them have to agree: a big movement or a still
    moment can hide the rhythm in any one of them."""
    if not box or len(box) != 4 or src_fps < 20:
        return 0.0
    x, y, w, h = (int(v) for v in box)
    if w < 16 or h < 16:
        return 0.0
    span = max(0.0, end - start)
    look = min(CAM_LOOK_SECONDS, span)
    if look < 2:
        return 0.0
    at = [start + (span - look) * f for f in (0.1, 0.37, 0.63, 0.9)] if span > 2 * look else [start]
    votes = []
    for a in at:
        try:
            votes.append(step_of(_ydif(src, a, look, f"{w}:{h}:{x}:{y}")))
        except Exception:  # noqa: BLE001
            continue
    steps = [k for k in votes if k > 1]
    if not steps:
        return 0.0
    k = max(set(steps), key=steps.count)
    if steps.count(k) < min(2, len(votes)):
        return 0.0
    return round(src_fps / k, 3)
