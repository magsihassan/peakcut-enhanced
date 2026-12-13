"""New: sound effects to drop on a clip, in the "Sound effects" window of the clip editor.

The built-in ones are all made here, from code (no recordings), so there is nothing to license and nothing a platform
can claim. Each is made once and kept as a small sound file in the data folder. People can also add their own sound
files; those are kept in their own part of the data folder and only they can use them."""
import json
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path

import numpy as np

from . import config, polish
from .media import NO_WINDOW

SR = polish.SR
MADE = 3                  # raise this when a built-in sound is changed, so the kept files are made again
OWN_MOST = 60             # sounds one person can add
OWN_LONGEST = 15.0        # seconds: a longer file is cut to this
OWN_KINDS = (".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac", ".opus", ".webm", ".mp4", ".mov")
MARKS_MOST = 60           # sounds on one clip


# ---------------------------------------------------------------- small building blocks
def _t(sec):
    return np.arange(int(sec * SR)) / SR


def _ph(f, n=None):
    """The running phase of a tone whose pitch (Hz) may change sample by sample."""
    f = np.broadcast_to(np.asarray(f, dtype=float), (n,) if n else np.shape(f))
    return 2 * np.pi * np.cumsum(f) / SR


def _rng(seed):
    return np.random.default_rng(seed)


def _noise(n, seed=1):
    return _rng(seed).standard_normal(n)


def _band(x, lo, hi, soft=0.15):
    """Only the sound between lo and hi Hz is kept, with soft edges (done in one go, so it is quick)."""
    n = len(x)
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1 / SR)
    keep = np.ones_like(f)
    if lo > 0:
        keep *= 1 / (1 + (lo / np.maximum(f, 1e-3)) ** (2 / soft * 0.3))
    if hi < SR / 2:
        keep *= 1 / (1 + (f / hi) ** (2 / soft * 0.3))
    return np.fft.irfft(spec * keep, n)


def _lp(x, hz):
    return _band(x, 0, hz)


def _hp(x, hz):
    return _band(x, hz, SR / 2)


def _unit(x):
    return x / (np.abs(x).max() + 1e-9)


def _sat(x, drive=2.0):
    return np.tanh(drive * x) / np.tanh(drive)


def _fade(x, a=0.003, r=0.012):
    n = len(x)
    e = np.ones(n)
    ai, ri = max(1, min(n, int(a * SR))), max(1, min(n, int(r * SR)))
    e[:ai] = np.linspace(0, 1, ai)
    e[-ri:] *= np.linspace(1, 0, ri)
    return x * e


def _mix(total, parts):
    """Sounds laid on one track: parts is [(seconds, sound, loudness)]."""
    out = np.zeros(int(total * SR))
    for at, s, g in parts:
        i = int(at * SR)
        if i >= len(out):
            continue
        s = s[: len(out) - i]
        out[i: i + len(s)] += g * s
    return out


def _room(x, secs=0.7, wet=0.2, seed=9):
    """A little space around the sound: it is blended with a soft, fading echo of itself."""
    n = int(secs * SR)
    t = np.arange(n) / SR
    ir = _lp(_noise(n, seed), 5000) * np.exp(-t * 6.9 / secs)
    ir[0] = 0
    size = len(x) + n
    wet_s = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(ir, size), size)[:size]
    y = np.concatenate([x, np.zeros(n)])
    return y + wet * _unit(wet_s) * np.abs(x).max()


def _harm(ph, top_f, kind="saw", most=60):
    """A tone with its overtones, never above what can be heard cleanly (no harsh digital fizz).
    kind: saw (bright, brassy), square (hollow, like old games) or soft (a few overtones only)."""
    k_max = int(max(1, min(most, 17000 / max(top_f, 1))))
    out = np.zeros_like(ph)
    for k in range(1, k_max + 1):
        if kind == "square" and k % 2 == 0:
            continue
        w = 1 / k if kind in ("saw", "square") else 1 / k ** 2
        out += w * np.sin(k * ph)
    return out


def _pulse(ph, top_f, duty=0.25):
    """A thin, buzzy game tone (a pulse a quarter of the time on)."""
    k_max = int(max(1, min(40, 17000 / max(top_f, 1))))
    out = np.zeros_like(ph)
    for k in range(1, k_max + 1):
        out += (2 / (k * np.pi)) * np.sin(k * np.pi * duty) * np.cos(k * ph - k * np.pi * duty)
    return out


def _bell(t, f0, ratios, decays, gains):
    out = np.zeros_like(t)
    for r, d, g in zip(ratios, decays, gains):
        out += g * np.sin(2 * np.pi * f0 * r * t) * np.exp(-t * d)
    return out


def _metal(t, seed=3):
    """The shimmer of a cymbal: six off-key square tones, only their highest part kept, with a hiss."""
    out = np.zeros_like(t)
    for f in (205.3, 304.4, 369.6, 522.7, 540.0, 800.0):
        out += np.sign(np.sin(2 * np.pi * f * 1.7 * t))
    return _unit(_hp(out, 6500)) * 0.6 + _unit(_hp(_noise(len(t), seed), 7000)) * 0.5


def _thump(f0, sec, drop=0.6, speed=25, decay=12):
    t = _t(sec)
    return np.sin(_ph(f0 * (1 + drop * np.exp(-t * speed)))) * np.exp(-t * decay)


# ---------------------------------------------------------------- hits
def s_boom():
    t = _t(1.7)
    body = np.sin(_ph(44 + 72 * np.exp(-t * 9))) * np.exp(-t * 2.1)
    punch = np.sin(_ph(110 + 320 * np.exp(-t * 40))) * np.exp(-t * 17) * 0.6
    click = _unit(_lp(_noise(len(t), 2), 2500)) * np.exp(-t * 90) * 0.3
    return _room(_sat(body + punch + click, 2.2), 1.2, 0.16)


def s_bass_drop():
    t = _t(2.3)
    f = 26 + 96 * np.exp(-t * 0.95)
    ph = _ph(f)
    x = (np.sin(ph) + 0.35 * np.sin(2 * ph)) * np.exp(-t * 0.8)
    return _fade(_sat(x, 3.0), 0.004, 0.25)


def s_punch():
    t = _t(0.5)
    low = np.sin(_ph(55 + 150 * np.exp(-t * 30))) * np.exp(-t * 12)
    snap = _unit(_band(_noise(len(t), 5), 800, 4000)) * np.exp(-t * 60)
    return _room(_sat(low + 0.7 * snap, 2.0), 0.3, 0.1)


def s_slap():
    t = _t(0.35)
    crack = _unit(_band(_noise(len(t), 6), 1200, 5000)) * np.exp(-t * 70)
    body = _unit(_band(_noise(len(t), 7), 250, 1400)) * np.exp(-t * 35) * 0.7
    return _room(crack + body, 0.25, 0.14)


def s_thud():
    t = _t(0.6)
    low = np.sin(_ph(46 + 64 * np.exp(-t * 20))) * np.exp(-t * 9)
    dull = _unit(_lp(_noise(len(t), 8), 420)) * np.exp(-t * 22) * 0.8
    return _sat(low + dull, 1.8)


def s_explosion():
    t = _t(3.2)
    n = len(t)
    crack = _unit(_band(_noise(n, 10), 200, 6000)) * np.exp(-t * 13)
    rumble = _unit(_lp(_noise(n, 11), 170)) * np.exp(-t * 1.5)
    boom = np.sin(_ph(38 + 55 * np.exp(-t * 8))) * np.exp(-t * 2.4)
    sparks = _rng(12).random(n) > 0.9985
    debris = _unit(_band(sparks * _noise(n, 13), 1500, 7000)) * np.exp(-t * 2.5) * 0.4
    return _room(_sat(crack + 1.6 * rumble + boom + debris, 2.4), 1.6, 0.2)


def s_glass():
    t = _t(1.6)
    n = len(t)
    hit = _unit(_hp(_noise(n, 14), 2500)) * np.exp(-t * 25)
    rng = _rng(15)
    tinkles = np.zeros(n)
    for _ in range(26):
        at = rng.uniform(0.0, 0.9) ** 1.6
        f = rng.uniform(3000, 9000)
        tt = _t(0.35)
        tinkles = tinkles + _mix(1.6, [(at, np.sin(2 * np.pi * f * tt) * np.exp(-tt * rng.uniform(14, 30)), rng.uniform(0.2, 0.6))])[:n]
    return _room(hit + 0.8 * _unit(tinkles), 0.6, 0.15)


# ---------------------------------------------------------------- funny
def s_air_horn():
    parts = []
    for at, sec in ((0.0, 0.17), (0.23, 0.17), (0.46, 0.8)):
        t = _t(sec)
        f = 415 * (1 - 0.025 * np.exp(-t * 30))
        x = sum(_harm(_ph(f * r), 415 * r * 1.0, "saw", 30) for r in (1.0, 1.007, 1.19, 1.5))
        parts.append((at, _fade(_sat(_unit(_band(x, 300, 4200)), 3.0), 0.01, 0.035), 1.0))
    return _room(_mix(1.3, parts), 0.5, 0.12)


def s_sad_trombone():
    notes = ((233.1, 0.42), (220.0, 0.42), (207.7, 0.42), (196.0, 1.25))
    parts, at = [], 0.0
    for i, (f0, sec) in enumerate(notes):
        t = _t(sec)
        u = t / sec
        f = f0 * (1 - 0.03 * np.exp(-t * 20))
        if i == 3:
            f = f * (1 + 0.016 * np.sin(2 * np.pi * 5.5 * t) * np.minimum(1, t * 3))
        tone = _harm(_ph(f), f0, "saw", 40)
        cut = 0.012 + 0.09 * np.sin(np.pi * np.minimum(u * 1.4, 1)) ** 1.5     # the "wah" of the mute
        x = polish._lowpass(tone, cut)
        parts.append((at, _fade(_unit(x), 0.02, 0.06), 1.0))
        at += sec + 0.02
    return _room(_mix(at + 0.1, parts), 0.6, 0.15)


def s_rimshot():
    tom1 = _thump(180, 0.25, 0.5, 30, 11) + 0.1 * _noise(int(0.25 * SR), 16) * np.exp(-_t(0.25) * 40)
    tom2 = _thump(128, 0.3, 0.5, 30, 10) + 0.1 * _noise(int(0.3 * SR), 17) * np.exp(-_t(0.3) * 40)
    t = _t(1.5)
    cym = _metal(t, 18) * np.exp(-t * 2.7)
    kick = _thump(52, 0.4, 2.0, 30, 9)
    return _mix(2.0, [(0.0, tom1, 0.9), (0.17, tom2, 0.9), (0.42, kick, 0.8), (0.42, cym, 0.7)])


def s_boing():
    t = _t(0.75)
    f = 150 * (1 + 0.9 * t) * (1 + 0.25 * np.sin(2 * np.pi * 16 * t) * np.exp(-t * 3))
    x = _sat(np.sin(_ph(f)), 3.0)
    return _fade(_band(x, 100, 3000) * np.exp(-t * 3.2), 0.004, 0.05)


def _whistle(sec, f):
    t = _t(sec)
    f = f * (1 + 0.012 * np.sin(2 * np.pi * 6 * t))
    ph = _ph(f)
    x = np.sin(ph) + 0.12 * np.sin(2 * ph) + 0.05 * _unit(_band(_noise(len(t), 19), 1500, 5000))
    return _fade(x, 0.03, 0.08)


def s_whistle_up():
    u = _t(0.7) / 0.7
    return _whistle(0.7, 500 * 2 ** (1.6 * u))


def s_whistle_down():
    u = _t(1.1) / 1.1
    return _whistle(1.1, 1700 * 2 ** (-2.0 * u ** 1.3))


def s_pop():
    t = _t(0.18)
    f = 350 + 1300 * (1 - np.exp(-t * 60))
    tone = np.sin(_ph(f)) * np.exp(-t * 35)
    click = _noise(len(t), 20) * np.exp(-t * 600) * 0.4
    return _fade(tone + click, 0.001, 0.01)


def s_bubble():
    parts = []
    for at, f0 in ((0.0, 380), (0.11, 520), (0.2, 450)):
        t = _t(0.09)
        f = f0 * (1 + 2.5 * t / 0.09)
        parts.append((at, np.sin(_ph(f)) * np.exp(-t * 30) * np.sin(np.pi * t / 0.09) ** 0.5, 1.0))
    return _mix(0.35, parts)


def s_crickets():
    sec = 2.6
    t = _t(sec)
    out = np.zeros(len(t))
    for f, period, off, g in ((4400, 0.42, 0.0, 1.0), (4750, 0.55, 0.2, 0.6)):
        gate = np.zeros(len(t))
        c = off
        while c < sec - 0.1:
            for p in range(3):              # one chirp is three tiny pulses
                a = int((c + p * 0.022) * SR)
                w = int(0.014 * SR)
                gate[a: a + w] = np.sin(np.linspace(0, np.pi, w)) ** 2
            c += period
        out += g * gate * np.sin(2 * np.pi * f * t)
    return _fade(out + 0.02 * _unit(_lp(_noise(len(t), 21), 600)), 0.2, 0.3)


def s_honk():
    parts = []
    for at in (0.0, 0.28):
        t = _t(0.22)
        f = 330 * (1 - 0.06 * t / 0.22)
        x = _band(_sat(np.sin(_ph(f)), 4.0), 500, 2600)
        parts.append((at, _fade(_unit(x), 0.01, 0.04), 1.0))
    return _mix(0.55, parts)


def s_squeak():
    t = _t(0.28)
    u = t / 0.28
    f = (1100 + 700 * np.sin(np.pi * u)) * (1 + 0.02 * np.sin(2 * np.pi * 30 * t))
    return _sat(np.sin(_ph(f)), 3.0) * np.sin(np.pi * u) ** 0.6


# ---------------------------------------------------------------- moves (going from one bit to the next)
def s_whoosh():
    return polish.whoosh(0.6, seed=4)


def s_swipe():
    return _hp(polish.whoosh(0.24, seed=7), 800)


def s_riser():
    return polish.riser(2.2, seed=5)


def s_reverse():
    t = _t(1.1)
    u = t / 1.1
    air = _unit(_band(_noise(len(t), 23), 700, 7000))
    return _fade((0.4 * _metal(t, 22) + air) * u ** 3, 0.01, 0.012)


def s_tape_stop():
    t = _t(1.3)
    u = t / 1.3
    speed = (1 - u) ** 1.6
    x = np.zeros(len(t))
    for f in (220, 277.2, 329.6, 440):
        ph = _ph(f * speed)
        x += sum(np.sin(k * ph) / k for k in range(1, 7))
    kick_ph = _ph(55 * speed)
    x += 1.5 * np.sin(kick_ph) * (np.sin(np.pi * 2 * np.cumsum(speed) / SR) > 0.7)
    y = polish._lowpass(_unit(x), 0.01 + 0.25 * speed)
    return _fade(y * speed ** 0.4, 0.005, 0.02)


def s_scratch():
    src_t = _t(2.0)
    rec = sum(np.sin(2 * np.pi * f * src_t) for f in (196, 246.9, 293.7, 392)) / 4 + 0.4 * _unit(_band(_noise(len(src_t), 24), 300, 3000))
    t = _t(0.6)
    speed = 2.8 * np.sin(2 * np.pi * 3.4 * t)          # the record pushed back and forth by hand
    idx = np.clip(0.5 * SR + np.cumsum(speed), 0, len(rec) - 2)
    x = np.interp(idx, np.arange(len(rec)), rec)
    amp = np.clip(np.abs(speed) / 2.8, 0, 1) ** 0.7
    hiss = _unit(_band(_noise(len(t), 25), 1000, 6000)) * np.abs(speed) / 2.8 * 0.3
    return _fade(_band(x * amp + hiss, 200, 7000), 0.005, 0.03)


def s_glitch():
    rng = _rng(26)
    out, last = [], None
    total = 0
    while total < int(0.6 * SR):
        n = int(rng.uniform(0.012, 0.06) * SR)
        kind = rng.integers(0, 4)
        tt = np.arange(n) / SR
        if kind == 0:
            seg = np.sign(np.sin(2 * np.pi * rng.uniform(200, 2000) * tt)) * 0.7
        elif kind == 1:
            seg = np.round(_noise(n, int(rng.integers(1, 999))) * 3) / 3 * 0.5
        elif kind == 2 and last is not None:
            seg = np.resize(last, n)                 # a stutter: the bit before, again
        else:
            seg = np.zeros(n)
        out.append(_fade(seg, 0.001, 0.002))
        last = seg[: max(1, n // 3)]
        total += n
    return _sat(np.concatenate(out), 1.5)


# ---------------------------------------------------------------- game
def _notes(seq, kind="square", tail=6.0, duty=None):
    parts, end = [], 0.0
    for f, at, sec in seq:
        t = _t(sec)
        ph = _ph(np.full(len(t), f))
        x = _pulse(ph, f, duty) if duty else _harm(ph, f, kind, 30)
        parts.append((at, _fade(_unit(x) * np.exp(-t * tail), 0.002, 0.01), 0.8))
        end = max(end, at + sec)
    return _mix(end + 0.02, parts)


def s_coin():
    return _notes(((988, 0.0, 0.08), (1319, 0.075, 0.5)), "square", 6.0)


def s_level_up():
    fs = (523.3, 659.3, 784.0, 1046.5, 1318.5, 1568.0, 2093.0)
    seq = [(f, i * 0.055, 0.45 if i == len(fs) - 1 else 0.07) for i, f in enumerate(fs)]
    x = _notes(seq, tail=4.0, duty=0.25)
    return _mix(1.2, [(0.0, x, 1.0), (0.12, x, 0.35), (0.24, x, 0.15)])


def s_power_up():
    t = _t(0.8)
    u = t / 0.8
    step = np.array([1.0, 1.25, 1.5])[(t * 25).astype(int) % 3]
    f = 300 * 2 ** (2.3 * u) * step
    x = np.sign(np.sin(_ph(f)))
    return _fade(_lp(x, 9000) * 0.6, 0.005, 0.05)


def s_laser():
    parts = []
    for at in (0.0, 0.17):
        t = _t(0.28)
        f = 1900 * np.exp(-t * 9) + 180
        ph = _ph(f)
        parts.append((at, _fade(_sat(np.sin(ph) + 0.4 * np.sin(2 * ph), 2.0) * np.exp(-t * 6), 0.002, 0.02), 1.0))
    return _mix(0.5, parts)


def s_jump():
    t = _t(0.22)
    f = 280 * 2 ** (1.4 * t / 0.22)
    return _fade(_lp(np.sign(np.sin(_ph(f))), 8000) * 0.6, 0.003, 0.03)


def s_game_over():
    seq = [(494, 0.0, 0.2), (466, 0.24, 0.2), (440, 0.48, 0.2), (415, 0.72, 0.2)]
    x = _notes(seq, "square", 3.0)
    t = _t(0.9)
    f = 392 * (1 + 0.02 * np.sin(2 * np.pi * 7 * t))
    last = _fade(_unit(_lp(np.sign(np.sin(_ph(f))), 4000)) * np.exp(-t * 2.0), 0.005, 0.1)
    return _mix(1.9, [(0.0, x, 1.0), (0.96, last, 0.8)])


# ---------------------------------------------------------------- alerts
def s_ding():
    t = _t(1.3)
    one = _bell(t, 1046.5, (1, 2.0, 2.76, 5.4), (3, 4, 6, 9), (1, 0.4, 0.25, 0.1))
    two = _bell(t, 1568.0, (1, 2.0, 2.76, 5.4), (2.5, 4, 6, 9), (1, 0.4, 0.25, 0.1))
    return _mix(1.45, [(0.0, one, 0.8), (0.12, two, 1.0)])


def s_wrong():
    t = _t(0.75)
    x = np.sign(np.sin(2 * np.pi * 110 * t)) + np.sign(np.sin(2 * np.pi * 116.5 * t))
    return _fade(_band(_sat(x * 0.5, 2.0), 80, 3000), 0.01, 0.06)


def s_ping():
    parts = []
    for at, f in ((0.0, 880), (0.09, 1320)):
        t = _t(0.7)
        parts.append((at, (np.sin(2 * np.pi * f * t) + 0.2 * np.sin(4 * np.pi * f * t)) * np.exp(-t * 5), 1.0))
    return _fade(_mix(0.8, parts), 0.002, 0.05)


def s_kaching():
    parts = []
    for at in (0.0, 0.02, 0.05, 0.08):                          # the drawer's catch
        t = _t(0.012)
        parts.append((at, _unit(_band(_noise(len(t), int(at * 1000) + 30), 2000, 6000)), 0.5))
    parts.append((0.1, _thump(90, 0.2, 0.5, 30, 20), 0.6))       # the drawer flying open
    t = _t(1.5)
    ring = _bell(t, 2637, (1, 1.502, 2.003, 2.69), (2.2, 2.8, 3.5, 5), (1, 0.6, 0.4, 0.25))
    parts.append((0.12, ring * (1 + 0.15 * np.sin(2 * np.pi * 9 * t)), 0.9))
    return _mix(1.7, parts)


def s_shutter():
    parts = []
    for at in (0.0, 0.07):
        t = _t(0.05)
        click = _unit(_band(_noise(len(t), int(at * 100) + 40), 1500, 9000)) * np.exp(-t * 180)
        parts.append((at, click + 0.4 * np.sin(2 * np.pi * 200 * t) * np.exp(-t * 60), 1.0))
    t = _t(0.03)
    parts.append((0.025, _unit(_band(_noise(len(t), 42), 2000, 5000)) * 0.15, 1.0))
    return _mix(0.15, parts)


def s_censor():
    return polish.beep(0.55) / 0.42


def s_siren():
    t = _t(2.2)
    f = 865 + 95 * np.tanh(8 * np.sin(2 * np.pi * 1.43 * t))     # wee-woo
    x = _harm(_ph(f), 960, "saw", 8)
    return _room(_fade(_lp(x, 3000), 0.05, 0.1), 0.6, 0.15)


def s_tick():
    parts = []
    for i in range(6):
        t = _t(0.06)
        f = 3200 if i % 2 == 0 else 2300
        click = _unit(_band(_noise(len(t), 50 + i), f * 0.7, f * 1.3)) * np.exp(-t * 250) + 0.5 * np.sin(2 * np.pi * f * t) * np.exp(-t * 120)
        parts.append((i * 0.5, click, 1.0))
    return _mix(3.0, parts)


def s_alarm():
    parts = []
    for i in range(8):
        t = _t(0.09)
        parts.append((i * 0.15, _fade(_sat(np.sin(2 * np.pi * 2000 * t), 2.5), 0.003, 0.005), 1.0))
    return _mix(1.2, parts)


# ---------------------------------------------------------------- drama
def _chord(freqs, sec, tremolo=0.0):
    t = _t(sec)
    x = sum(_harm(_ph(np.full(len(t), f)), f, "saw", 40) for f in freqs)
    x = _lp(_unit(x), 1800)
    if tremolo:
        x = x * (1 + 0.15 * np.sin(2 * np.pi * tremolo * t))
    return _fade(x * np.exp(-t * (0.6 if sec > 1 else 3.0)), 0.015, 0.15)


def s_dun_dun():
    stab = _chord((73.4, 146.8, 174.6, 220.0), 0.3)
    last = _chord((69.3, 138.6, 164.8, 196.0), 1.9, tremolo=6)
    timp = _thump(70, 0.5, 0.6, 20, 5)
    x = _mix(2.9, [(0.0, stab, 0.9), (0.0, timp, 0.8), (0.42, stab, 0.9), (0.42, timp, 0.8), (0.84, last, 1.0), (0.84, timp, 1.0)])
    return _room(x, 1.6, 0.25)


def s_suspense():
    t = _t(3.0)
    x = sum(_harm(_ph(np.full(len(t), f)), f, "saw", 60) for f in (55.0, 55.4, 82.4, 110.3))
    x = _sat(_lp(_unit(x), 900) * 1.2, 3.0) * np.exp(-t * 1.1)
    boom = np.sin(_ph(40 + 50 * np.exp(-t * 8))) * np.exp(-t * 2.4)
    return _room(_fade(_unit(x) + 0.7 * boom, 0.02, 0.3), 2.0, 0.25)


def s_heartbeat():
    parts = []
    for b in (0.0, 0.85, 1.7):
        parts.append((b, _lp(_thump(55, 0.3, 0.6, 25, 14), 300), 1.0))
        parts.append((b + 0.2, _lp(_thump(65, 0.3, 0.6, 25, 16), 300), 0.7))
    return _mix(2.4, parts)


def s_drum_roll():
    rng = _rng(60)
    parts = []
    c = 0.0
    while c < 1.7:
        t = _t(0.08)
        snare = _unit(_band(_noise(len(t), int(c * 1000) + 61), 1000, 8000)) * np.exp(-t * 40) + 0.4 * np.sin(2 * np.pi * 190 * t) * np.exp(-t * 30)
        parts.append((c, snare, 0.25 + 0.75 * c / 1.7))
        c += 0.032 + rng.uniform(-0.004, 0.004)
    t = _t(1.8)
    parts.append((1.72, _metal(t, 62) * np.exp(-t * 2.0), 1.0))
    parts.append((1.72, _thump(52, 0.4, 2.0, 30, 9), 1.0))
    return _mix(3.5, parts)


def s_sparkle():
    rng = _rng(70)
    parts = []
    for _ in range(22):
        at = rng.uniform(0, 1) ** 1.8 * 0.9
        f = rng.uniform(2500, 7000)
        t = _t(0.4)
        parts.append((at, np.sin(2 * np.pi * f * t) * np.exp(-t * 12), rng.uniform(0.3, 0.8)))
    t = _t(1.4)
    parts.append((0.0, _unit(_hp(_noise(len(t), 71), 6000)) * 0.05 * np.exp(-t * 2), 1.0))
    return _room(_mix(1.5, parts), 1.0, 0.2)


def s_gong():
    t = _t(4.0)
    out = np.zeros(len(t))
    for r, d, g in ((1, 0.6, 1.0), (1.52, 0.9, 0.7), (2.0, 1.1, 0.5), (2.43, 1.4, 0.45), (3.01, 1.8, 0.3), (4.15, 2.5, 0.2), (5.4, 3.0, 0.12)):
        f = 98 * r
        out += g * (np.sin(2 * np.pi * f * t) + 0.5 * np.sin(2 * np.pi * f * 1.003 * t)) * np.exp(-t * d)
    strike = _unit(_lp(_noise(len(t), 72), 2000)) * np.exp(-t * 30) * 0.5
    return _fade(out + strike, 0.003, 0.4)


def s_applause():
    rng = _rng(80)
    sec = 3.0
    claps = []
    for i in range(8):                                   # a few different hands
        t = _t(0.03)
        c = rng.uniform(900, 2600)
        claps.append(_unit(_band(_noise(len(t), 81 + i), c * 0.6, c * 1.6)) * np.exp(-t * 90))
    parts = []
    for _ in range(700):
        at = rng.uniform(0, sec - 0.05)
        parts.append((at, claps[rng.integers(0, 8)], rng.uniform(0.2, 1.0)))
    x = _mix(sec, parts)
    t = _t(sec)
    env = np.minimum(1, t / 0.3) * np.where(t > 2.0, np.maximum(0, 1 - (t - 2.0)), 1)
    return x * env


# ---------------------------------------------------------------- the list shown in the window
GROUPS = ("Hits", "Funny", "Moves", "Game", "Alerts", "Drama")
BUILT = [
    # key, name, group, emoji, how it is made
    ("boom", "Deep boom", "Hits", "💥", s_boom),
    ("bass-drop", "Bass drop", "Hits", "🔊", s_bass_drop),
    ("punch", "Punch", "Hits", "👊", s_punch),
    ("slap", "Slap", "Hits", "👋", s_slap),
    ("thud", "Thud", "Hits", "🪨", s_thud),
    ("explosion", "Explosion", "Hits", "💣", s_explosion),
    ("glass", "Glass smash", "Hits", "🥂", s_glass),
    ("air-horn", "Air horn", "Funny", "📯", s_air_horn),
    ("sad-trombone", "Sad trombone", "Funny", "🎺", s_sad_trombone),
    ("rimshot", "Ba-dum-tss", "Funny", "🥁", s_rimshot),
    ("boing", "Boing", "Funny", "🌀", s_boing),
    ("whistle-up", "Slide whistle up", "Funny", "⬆️", s_whistle_up),
    ("whistle-down", "Falling whistle", "Funny", "⬇️", s_whistle_down),
    ("pop", "Cartoon pop", "Funny", "🎈", s_pop),
    ("bubble", "Bubbles", "Funny", "🫧", s_bubble),
    ("crickets", "Crickets (awkward)", "Funny", "🦗", s_crickets),
    ("honk", "Clown horn", "Funny", "🤡", s_honk),
    ("squeak", "Squeak", "Funny", "🐤", s_squeak),
    ("whoosh", "Whoosh", "Moves", "💨", s_whoosh),
    ("swipe", "Fast swipe", "Moves", "⚡", s_swipe),
    ("riser", "Riser", "Moves", "📈", s_riser),
    ("reverse", "Reverse swell", "Moves", "⏪", s_reverse),
    ("tape-stop", "Tape stop", "Moves", "📼", s_tape_stop),
    ("scratch", "Record scratch", "Moves", "💿", s_scratch),
    ("glitch", "Glitch", "Moves", "📺", s_glitch),
    ("coin", "Coin", "Game", "🪙", s_coin),
    ("level-up", "Level up", "Game", "⭐", s_level_up),
    ("power-up", "Power up", "Game", "🍄", s_power_up),
    ("laser", "Laser", "Game", "🔫", s_laser),
    ("jump", "Jump", "Game", "🦘", s_jump),
    ("game-over", "Game over", "Game", "👾", s_game_over),
    ("ding", "Correct ding", "Alerts", "✅", s_ding),
    ("wrong", "Wrong buzzer", "Alerts", "❌", s_wrong),
    ("ping", "Notification", "Alerts", "🔔", s_ping),
    ("kaching", "Ka-ching", "Alerts", "💰", s_kaching),
    ("shutter", "Camera click", "Alerts", "📸", s_shutter),
    ("censor", "Censor beep", "Alerts", "🤐", s_censor),
    ("siren", "Siren", "Alerts", "🚨", s_siren),
    ("tick", "Clock ticking", "Alerts", "⏰", s_tick),
    ("alarm", "Alarm beeps", "Alerts", "📟", s_alarm),
    ("dun-dun", "Dun dun dunnn", "Drama", "😱", s_dun_dun),
    ("suspense", "Suspense hit", "Drama", "🎬", s_suspense),
    ("heartbeat", "Heartbeat", "Drama", "💓", s_heartbeat),
    ("drum-roll", "Drum roll", "Drama", "🥁", s_drum_roll),
    ("sparkle", "Sparkle", "Drama", "✨", s_sparkle),
    ("gong", "Gong", "Drama", "🔔", s_gong),
    ("applause", "Applause", "Drama", "👏", s_applause),
]
_BY_KEY = {b[0]: b for b in BUILT}
OWN_RX = re.compile(r"own-[0-9a-f]{12}")


def _built_dir() -> Path:
    return config.DATA_DIR / "sounds"


def built_file(key: str) -> Path | None:
    """The kept sound file of a built-in sound, made the first time it is asked for."""
    import soundfile as sf
    b = _BY_KEY.get(key)
    if not b:
        return None
    out = _built_dir() / f"{key}.{MADE}.wav"
    if out.is_file():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    x = np.nan_to_num(b[4]())
    x = 0.89 * x / (np.abs(x).max() + 1e-9)          # every sound as loud at its peak, so none is lost or too loud
    heard = np.nonzero(np.abs(x) > 0.004)[0]          # the silent end cut off, so its block is as long as it sounds
    if len(heard):
        x = _fade(x[: min(len(x), heard[-1] + int(0.03 * SR))], 0.0005, 0.03)
    tmp = out.with_suffix(f".{os.getpid()}-{threading.get_ident()}.tmp.wav")     # two made at once never clash
    sf.write(str(tmp), x.astype(np.float32), SR, subtype="PCM_16")
    os.replace(tmp, out)
    return out


def _seconds(f: Path) -> float:
    try:
        import soundfile as sf
        return round(sf.info(str(f)).duration, 2)
    except Exception:  # noqa: BLE001
        return 0.0


def library() -> list:
    """Every built-in sound: [{k, name, group, icon, seconds}]. All are made on the first call (a few seconds)."""
    return [{"k": k, "name": name, "group": g, "icon": icon, "seconds": _seconds(built_file(k))}
            for k, name, g, icon, _fn in BUILT]


# ---------------------------------------------------------------- a person's own sounds
def _own_dir(uid: str) -> Path:
    return config.user_dir(uid) / "sounds"


def _own_index(uid: str) -> list:
    try:
        got = json.loads((_own_dir(uid) / "list.json").read_text(encoding="utf-8"))
        return [x for x in got if isinstance(x, dict) and OWN_RX.fullmatch(str(x.get("k", "")))]
    except (OSError, ValueError):
        return []


def _own_save(uid: str, items: list):
    d = _own_dir(uid)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "list.json.tmp"
    tmp.write_text(json.dumps(items, indent=1), encoding="utf-8")
    os.replace(tmp, d / "list.json")


def own(uid: str) -> list:
    """This person's own sounds: [{k, name, group: "Yours", icon, seconds}]."""
    return [dict(x, group="Yours", icon="🎵") for x in _own_index(uid) if (_own_dir(uid) / f"{x['k']}.wav").is_file()]


def add_own(uid: str, upload: Path, name: str) -> dict:
    """A sound file added to this person's sounds: changed to the same kind of file as the built-in ones (and cut to
    OWN_LONGEST seconds). Any file with sound in it works, even a video."""
    items = _own_index(uid)
    if len(items) >= OWN_MOST:
        raise ValueError(f"You already have {OWN_MOST} sounds of your own. Remove one first.")
    k = "own-" + os.urandom(6).hex()
    d = _own_dir(uid)
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"{k}.wav"
    p = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(upload), "-map", "0:a:0", "-t", f"{OWN_LONGEST}",
                        "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", str(out)],
                       capture_output=True, text=True, timeout=120, creationflags=NO_WINDOW)
    secs = _seconds(out) if p.returncode == 0 and out.is_file() else 0.0
    if secs < 0.05:
        out.unlink(missing_ok=True)
        raise ValueError("That file has no sound PeakCut can read. Try an mp3 or wav file.")
    name = re.sub(r"\s+", " ", re.sub(r"[^\w\-' !?.&()]", " ", Path(name).stem)).strip()[:40] or "My sound"
    item = {"k": k, "name": name, "seconds": secs}
    _own_save(uid, items + [item])
    return dict(item, group="Yours", icon="🎵")


def remove_own(uid: str, k: str) -> bool:
    items = _own_index(uid)
    if not OWN_RX.fullmatch(k) or not any(x["k"] == k for x in items):
        return False
    _own_save(uid, [x for x in items if x["k"] != k])
    (_own_dir(uid) / f"{k}.wav").unlink(missing_ok=True)
    return True


def remove_all_own(uid: str):
    shutil.rmtree(_own_dir(uid), ignore_errors=True)


def file_for(uid: str, k: str) -> Path | None:
    """The sound file for a built-in sound or one of this person's own, or None if there is no such sound."""
    k = str(k or "")
    if OWN_RX.fullmatch(k):
        try:
            f = _own_dir(uid) / f"{k}.wav"
        except ValueError:
            return None
        return f if f.is_file() else None
    return built_file(k)


def known(uid: str, k: str) -> bool:
    return file_for(uid, k) is not None if OWN_RX.fullmatch(str(k or "")) else str(k or "") in _BY_KEY


def load(path, sr=SR):
    """A sound file as numbers (one channel, at the sound track's rate), for mixing into a clip."""
    import soundfile as sf
    x, rate = sf.read(str(path), dtype="float32", always_2d=True)
    x = x.mean(axis=1)
    if rate != sr and len(x) > 1:
        n = int(len(x) * sr / rate)
        x = np.interp(np.arange(n) * rate / sr, np.arange(len(x)), x).astype(np.float32)
    return x
