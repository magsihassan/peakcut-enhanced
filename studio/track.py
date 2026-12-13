"""Following something as it moves: a face for the "follow the person" framing, or a box to blur.

The picture is looked at small and in grey, a few times a second. The part to follow is cut out of the picture at
the moment it was chosen, and in every other picture the place that looks most like it, near where it last was, is
where it went. Its look is slowly updated, so a head that turns is still followed. When nothing looks like it any
more (it left the picture, or something covered it), it is held where it was last seen.

Only numpy and ffmpeg, which are already here. The path that comes out is smoothed, so a frame that follows it
glides like a camera operator would, instead of shaking with every step."""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from .media import NO_WINDOW

LOOK_W = 256            # pixels across, the picture as it is looked at
RATE = 8.0              # pictures a second
SEARCH = 0.14           # how far it may move between two pictures, as a part of the width
KEEP = 0.45             # how alike a place must be to be taken as it (0 to 1)
LEARN = 0.12            # how much of its new look is learnt each picture
SMOOTH = 1.1            # seconds over which the path is smoothed


def frames(src: Path, start: float, end: float):
    """(pictures, width, height): grey pictures of src from start to end, RATE a second, LOOK_W across."""
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                            "-of", "csv=p=0", str(src)], capture_output=True, text=True, timeout=60,
                           creationflags=NO_WINDOW).stdout.strip().split(",")
    sw, sh = int(probe[0]), int(probe[1])
    h = max(2, int(round(LOOK_W * sh / sw / 2)) * 2)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, start):.3f}", "-t", f"{max(0.1, end - start):.3f}",
                          "-i", str(src), "-vf", f"fps={RATE},scale={LOOK_W}:{h},format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, timeout=600, creationflags=NO_WINDOW).stdout
    n = len(raw) // (LOOK_W * h)
    return np.frombuffer(raw[: n * LOOK_W * h], dtype=np.uint8).reshape(n, h, LOOK_W).astype(np.float32), LOOK_W, h


def _best(pic, tmpl, cx, cy, reach):
    """Where in pic, within reach of (cx, cy), tmpl fits best: (x, y of its middle, how alike from 0 to 1)."""
    th, tw = tmpl.shape
    H, W = pic.shape
    x0, y0 = max(0, int(cx - tw / 2 - reach)), max(0, int(cy - th / 2 - reach))
    x1, y1 = min(W, int(cx + tw / 2 + reach) + 1), min(H, int(cy + th / 2 + reach) + 1)
    area = pic[y0:y1, x0:x1]
    if area.shape[0] < th or area.shape[1] < tw:
        return cx, cy, 0.0
    win = np.lib.stride_tricks.sliding_window_view(area, (th, tw))       # every place it could be
    t = tmpl - tmpl.mean()
    tn = np.sqrt((t * t).sum()) or 1.0
    wm = win.mean(axis=(2, 3), keepdims=True)
    wc = win - wm
    score = (wc * t).sum(axis=(2, 3)) / (np.sqrt((wc * wc).sum(axis=(2, 3))) * tn + 1e-6)
    j, i = np.unravel_index(int(np.argmax(score)), score.shape)
    return x0 + i + tw / 2, y0 + j + th / 2, float(score[j, i])


def follow(pics, box, first: int) -> np.ndarray:
    """The middle of `box` (x, y, w, h in parts of the picture, as it is in picture `first`) in every picture,
    as parts of the picture: an array of (x, y)."""
    n, H, W = pics.shape
    bw, bh = max(8, int(box[2] * W)), max(8, int(box[3] * H))
    cx0, cy0 = (box[0] + box[2] / 2) * W, (box[1] + box[3] / 2) * H
    out = np.zeros((n, 2))
    first = max(0, min(n - 1, first))
    reach = SEARCH * W

    def cut(pic, cx, cy):
        x, y = int(round(cx - bw / 2)), int(round(cy - bh / 2))
        x, y = max(0, min(W - bw, x)), max(0, min(H - bh, y))
        return pic[y:y + bh, x:x + bw].copy()

    for step in (1, -1):                 # forwards from the chosen picture, then backwards from it
        tmpl, cx, cy = cut(pics[first], cx0, cy0), cx0, cy0
        rng = range(first, n) if step == 1 else range(first, -1, -1)
        for k in rng:
            if k != first:
                x, y, alike = _best(pics[k], tmpl, cx, cy, reach)
                if alike >= KEEP:
                    cx, cy = x, y
                    tmpl = (1 - LEARN) * tmpl + LEARN * cut(pics[k], cx, cy)
            out[k] = (cx / W, cy / H)
    return out


def smooth(path: np.ndarray, rate=RATE, seconds=SMOOTH) -> np.ndarray:
    """The path, gliding: an average over a moment either side, so small steps don't shake the frame."""
    k = max(1, int(round(seconds * rate)))
    if len(path) < 3 or k < 2:
        return path
    pad = np.pad(path, ((k, k), (0, 0)), mode="reflect", reflect_type="odd")    # carries the motion on past the ends
    ker = np.ones(k) / k
    out = np.stack([np.convolve(np.convolve(pad[:, i], ker, "same"), ker, "same") for i in range(2)], axis=1)
    return out[k:-k]


def track(src: Path, start: float, end: float, box, at: float, glide=True) -> list:
    """[(seconds from start, x, y)]: where the middle of `box` (chosen at `at` seconds into the source) is
    through start..end, as parts of the picture."""
    pics, _w, _h = frames(src, start, end)
    if not len(pics):
        return []
    path = follow(pics, box, int(round((at - start) * RATE)))
    if glide:
        path = smooth(path)
    return [(round(i / RATE, 3), round(float(x), 4), round(float(y), 4)) for i, (x, y) in enumerate(path)]


def at_time(path, t) -> tuple:
    """Where the path is at t seconds (in between two pictures: in between their places)."""
    if not path:
        return None
    ts = [p[0] for p in path]
    i = int(np.searchsorted(ts, t))
    if i <= 0:
        return path[0][1:]
    if i >= len(path):
        return path[-1][1:]
    (t0, x0, y0), (t1, x1, y1) = path[i - 1], path[i]
    f = (t - t0) / max(1e-6, t1 - t0)
    return (x0 + (x1 - x0) * f, y0 + (y1 - y0) * f)


def commands(points) -> str:
    """An ffmpeg command file (for sendcmd) from [(seconds, {filter@name: {option: value}})], one line a step."""
    lines = []
    for t, sets in points:
        parts = [f"{target} {opt} {val}" for target, opts in sets.items() for opt, val in opts.items()]
        lines.append(f"{t:.3f} " + ", ".join(parts) + ";")
    return "\n".join(lines) + "\n"
