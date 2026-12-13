"""Gameplay videos to play under a clip, for the "IRL on top, gameplay below" layout.

Each person has their own, kept in a "gameplay" folder in their part of the data folder. A clip uses the one picked
for it, or, when none is picked, one chosen from the list by the clip itself (so a re-make keeps the same video and
the same stretch of it). The gameplay's own sound is never used."""
import json
import re
import shutil
import subprocess
import zlib
from pathlib import Path

from . import config
from .media import NO_WINDOW

KINDS = (".mp4", ".mov", ".mkv", ".webm", ".m4v")
MOST = 40                 # gameplay videos one person can keep
SHORTEST = 5.0            # seconds: anything shorter is not worth playing under a clip
STRIP_N, STRIP_W, STRIP_H = 10, 160, 90     # the strip of pictures to choose a part on
SPEEDS = (0.5, 2.0)       # how slow and how fast a gameplay video can play under a clip


def speed_of(clip: dict) -> float:
    """How fast the clip plays its gameplay video: 1 is normal speed."""
    try:
        v = float(clip.get("bg_speed") or 1)
    except (TypeError, ValueError):
        return 1.0
    return min(SPEEDS[1], max(SPEEDS[0], v)) if v == v else 1.0


def folder(uid: str) -> Path:
    return config.user_dir(uid) / "gameplay"


def _length(path: Path) -> float:
    """Seconds of video in the file, or 0 when it has none or can't be read."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream=codec_type:format=duration", "-of", "default=nw=1", str(path)],
                             capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return 0.0
    if "codec_type=video" not in out:
        return 0.0
    m = re.search(r"duration=([\d.]+)", out)
    return float(m.group(1)) if m else 0.0


def length(f: Path) -> float:
    """Seconds long, measured once and remembered."""
    note = f.parent / "strips" / (f.name + ".json")
    try:
        got = json.loads(note.read_text(encoding="utf-8"))
        if got.get("size") == f.stat().st_size:
            return float(got["seconds"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    seconds = round(_length(f), 2)
    try:
        note.parent.mkdir(exist_ok=True)
        note.write_text(json.dumps({"size": f.stat().st_size, "seconds": seconds}), encoding="utf-8")
    except OSError:
        pass
    return seconds


def videos(uid: str) -> list:
    """[{name, mb, seconds}], by name."""
    d = folder(uid)
    if not d.is_dir():
        return []
    return [{"name": f.name, "mb": round(f.stat().st_size / 1e6, 1), "seconds": length(f)}
            for f in sorted(d.iterdir(), key=lambda f: f.name.lower()) if f.is_file() and f.suffix.lower() in KINDS]


def strip(uid: str, name: str) -> tuple:
    """(picture, seconds): ten pictures across a gameplay video, side by side, to choose the part that plays.
    Made once; each picture is read on its own, so even a long video takes a moment."""
    f = file(uid, name)
    if not f:
        raise FileNotFoundError("No such gameplay video")
    seconds = length(f)
    out = f.parent / "strips" / (f.name + ".jpg")
    if out.is_file() and out.stat().st_mtime >= f.stat().st_mtime:
        return out, seconds
    out.parent.mkdir(exist_ok=True)
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for i in range(STRIP_N):
        cmd += ["-ss", f"{seconds * (i + 0.5) / STRIP_N:.2f}", "-i", str(f)]
    fit = f"scale={STRIP_W}:{STRIP_H}:force_original_aspect_ratio=increase,crop={STRIP_W}:{STRIP_H},setsar=1"
    graph = "".join(f"[{i}:v:0]{fit}[p{i}];" for i in range(STRIP_N)) + "".join(f"[p{i}]" for i in range(STRIP_N))
    cmd += ["-filter_complex", graph + f"hstack={STRIP_N}", "-frames:v", "1", "-q:v", "5", str(out)]
    subprocess.run(cmd, capture_output=True, timeout=120, creationflags=NO_WINDOW, check=True)
    return out, seconds


def file(uid: str, name: str) -> Path | None:
    """The gameplay video of that name, only if it is one of this person's."""
    name = str(name or "")
    if not name or name != Path(name).name or Path(name).suffix.lower() not in KINDS:
        return None
    f = folder(uid) / name
    return f if f.is_file() else None


def add(uid: str, src: Path, name: str) -> str:
    """Keeps an uploaded file as a gameplay video. Returns the name it is kept under."""
    ext = Path(name).suffix.lower()
    if ext not in KINDS:
        raise ValueError("Add a video file (mp4, mov, mkv or webm).")
    if len(videos(uid)) >= MOST:
        raise ValueError(f"You already have {MOST} gameplay videos. Remove one first.")
    if _length(src) < SHORTEST:
        raise ValueError("That file has no video in it, or it is shorter than 5 seconds.")
    stem = re.sub(r"[^\w\- ]", "_", Path(name).stem).strip(" ._")[:60] or "gameplay"
    d = folder(uid)
    d.mkdir(parents=True, exist_ok=True)
    final, n = f"{stem}{ext}", 2
    while (d / final).exists():
        final, n = f"{stem} {n}{ext}", n + 1
    shutil.move(str(src), d / final)
    return final


def remove(uid: str, name: str) -> bool:
    f = file(uid, name)
    if not f:
        return False
    f.unlink(missing_ok=True)
    for extra in (".json", ".jpg"):
        (f.parent / "strips" / (f.name + extra)).unlink(missing_ok=True)
    return True


def _share(key: str) -> float:
    """A number from 0 to 1 that is always the same for the same key."""
    return (zlib.crc32(key.encode("utf-8")) % 100000) / 100000


def pick(uid: str, chosen: str, key: str) -> Path | None:
    """The gameplay video for a clip: the one picked for it, or else one chosen by the clip from the list."""
    f = file(uid, chosen)
    if f:
        return f
    names = [v["name"] for v in videos(uid)]
    return folder(uid) / names[int(_share(key) * len(names))] if names else None


def start_at(path: Path, seconds: float, key: str, chosen=None) -> float:
    """Where in the gameplay video the clip starts playing it: where the person put it, or else somewhere along it,
    the same on every re-make. Always early enough for the whole clip to play; a video shorter than the clip
    simply plays from the top and starts again."""
    room = length(path) - seconds
    if chosen is not None:
        try:
            return round(max(0.0, min(room, float(chosen))), 2) if room > 0 else 0.0
        except (TypeError, ValueError):
            pass
    room -= 1
    return round(_share(key + "@") * room, 2) if room > 1 else 0.0
