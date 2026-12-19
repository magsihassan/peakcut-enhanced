"""Job pipeline: get video -> audio -> transcript -> AI picks -> rendered clips. One heavy task at a time."""
import collections
import json
import os
import math
import queue
import re
import shutil
import threading
import time
import traceback
import uuid
from pathlib import Path

from . import brain, config, creators, polish, ctx, facecam, gameplay, games, load, media, quality, render, roman, safe, sfx, speakers, transcribe, usage

class _FairQueue:
    """Whose video is next. Each person has their own line and the lines take turns, so someone who adds ten
    videos does not make everyone else wait behind all ten. Small tasks (re-making one clip) go first."""

    def __init__(self):
        self.cv = threading.Condition()
        self.quick = collections.deque()
        self.lines = {}                       # user -> their waiting videos, oldest first
        self.turn = collections.deque()       # users with something waiting, in the order they will be served
        self.epoch = 0                        # goes up whenever the line moves
        self._pos = (0.0, {})
        self.running = 0                      # videos being worked on right now
        self.last_start = 0.0
        self.held = False                     # videos are waiting only because the machine is near full

    def _room(self) -> bool:
        """May one more video start? One always may. More only while the machine has room, and a few seconds
        after the last one started, so its weight is already showing in the measurements."""
        if self.running == 0:
            return True
        return self.running < config.JOB_WORKERS and time.time() - self.last_start > 6 and not load.busy()

    def done(self):
        with self.cv:
            self.running = max(0, self.running - 1)
            self.cv.notify_all()

    def put(self, item, user=None):
        with self.cv:
            if user is None:
                self.quick.append(item)
            else:
                if user not in self.lines:
                    self.lines[user] = collections.deque()
                    self.turn.append(user)
                self.lines[user].append(item)
            self.epoch += 1
            self.cv.notify()

    def get(self, quick_only=False):
        with self.cv:
            while True:
                if self.quick:
                    self.epoch += 1
                    return self.quick.popleft()
                if not quick_only and self.turn:
                    if self._room():
                        break
                    if not self.held:
                        self.held = True
                        self.epoch += 1
                elif self.held:
                    self.held = False
                    self.epoch += 1
                self.cv.wait(1.0)             # looked at again every second: the line moves the moment there is room
            self.epoch += 1
            self.held = False
            self.running += 1
            self.last_start = time.time()
            user = self.turn.popleft()
            item = self.lines[user].popleft()
            if self.lines[user]:
                self.turn.append(user)
            else:
                del self.lines[user]
            return item

    def ahead(self) -> dict:
        """job id -> how many videos will start before it. Worked out at most once a second."""
        with self.cv:
            if time.time() - self._pos[0] < 1:
                return self._pos[1]
            out, lines, order, n = {}, {u: list(q) for u, q in self.lines.items()}, list(self.turn), 0
            depth = 0
            while order:
                nxt = []
                for u in order:
                    if depth < len(lines[u]):
                        out[lines[u][depth][1]] = n
                        n += 1
                        if depth + 1 < len(lines[u]):
                            nxt.append(u)
                order, depth = nxt, depth + 1
            self._pos = (time.time(), out)
            return out


_q = _FairQueue()
_live_q: "queue.Queue" = queue.Queue()   # live clips never wait behind a long video
_jobs: dict = {}
_by_user: dict = {}                       # user -> {job id: job}: listing one person's videos never scans everyone's
_lock = threading.RLock()
on_clip_ready: list = []   # callbacks (job, clip), run once when a clip first finishes

DEFAULTS = {"max_clips": 6, "min_len": 15, "max_len": 60, "style": "bounce", "layout": "blur", "quality": 720,
            "range_start": None, "range_end": None, "captions": True, "mode": "clips",
            "emoji": False, "zoom": False, "cut_silence": False, "hq": False, "look": "", "bleep_how": "beep",
            **{k: False for k in polish.EXTRA_KEYS}}
# The extras a clip can have, each on or off: emoji on key words, a punch-in on big moments, dead air cut out, and
# top quality (the best download there is, the source's own frame rate, sharper scaling and a finer encode).
# The professional touches (polish.EXTRA_KEYS) are extras too: hide jump cuts, slow motion on the big moment,
# shake and flash, captions that react to the voice, callouts, sound effects, voice clean-up, bleeped swearing, a
# teaser up front, a seamless loop, a progress bar and an end card. And a colour look, which is a choice, not a switch.
EFFECTS = ("emoji", "zoom", "cut_silence", "hq") + polish.EXTRA_KEYS
HQ_HEIGHT = 2160         # top quality downloads up to this: a 1440p or 4K video gives a much sharper facecam
# What a video is made into:
#   clips     the best moments are found and each becomes a short (what PeakCut has always done)
#   short     the video already is a clip (a Twitch clip, say): all of it becomes one short, nothing is picked
#   download  the video is only fetched and kept exactly as it is
MODES = ("clips", "short", "download")


LIMITS = {"max_clips": (1, 20), "min_len": (5, 120), "max_len": (10, 180), "quality": (360, 1080)}


def clean_options(options) -> dict:
    """Only known settings, each inside its allowed range. Raises ValueError on nonsense."""
    out = {}
    for k, v in (options if isinstance(options, dict) else {}).items():
        if k == "captions" or k in EFFECTS:
            if not isinstance(v, bool):
                raise ValueError("Captions must be on or off." if k == "captions" else "Extras must be on or off.")
            out[k] = v
            continue
        if k not in DEFAULTS or v in ("", None):
            continue
        if k in LIMITS:
            lo, hi = LIMITS[k]
            v = max(lo, min(hi, int(float(v))))
        elif k == "style":
            v = v if v in render.STYLES else DEFAULTS["style"]
        elif k == "layout":
            v = v if v in render.LAYOUTS else DEFAULTS["layout"]
        elif k == "look":
            v = v if v in polish.LOOKS else ""
        elif k == "bleep_how":                   # new: beep, mute, or only star the captions
            v = v if v in polish.BLEEP_HOW else "beep"
        elif k == "mode":
            if v not in MODES:
                raise ValueError("Choose what to make: clips, one short, or just the download.")
        else:                                    # range_start, range_end: seconds into the video
            v = float(v)
            if not math.isfinite(v) or v < 0:
                raise ValueError("That part of the video isn't valid.")
        out[k] = v
    if out.get("range_end") is not None and out["range_end"] <= out.get("range_start", 0):
        raise ValueError("The end of the chosen part must be after its start.")
    return out


def _dl_quality(o) -> tuple:
    """(height, best) to download a video at: the quality chosen, or the best there is with top quality on."""
    if o.get("hq"):
        return HQ_HEIGHT, True
    return int(o["quality"]), False


def effects_of(options) -> dict:
    """The extras a new clip gets: the ones switched on for its video."""
    out = {k: bool((options or {}).get(k)) for k in EFFECTS}
    out["look"] = (options or {}).get("look") if (options or {}).get("look") in polish.LOOKS else ""
    out["bleep_how"] = polish.bleep_how(options)
    return out


def job_dir(jid) -> Path:
    return Path(_jobs[jid]["dir"])


HIDDEN = ("dir", "user", "source_path", "recover")


def public(job) -> dict:
    """What the browser may see: no server paths, no owner id."""
    out = {k: v for k, v in job.items() if k not in HIDDEN}
    out["source"] = {k: v for k, v in job["source"].items() if k != "path"}
    out["clips"] = [dict({k: v for k, v in c.items() if k not in ("src", "fixed_words", "fixed_for", "versions")},
                         versions=versions_public(c)) for c in job["clips"]]
    ai = job.get("ai") or {}
    out["ai"] = {"tokens": ai.get("tokens", 0), "note": ai.get("note", ""), "used": bool(ai.get("model"))}   # never the model, never raw errors
    if job.get("status") == "queued":
        n = _q.ahead().get(job["id"])
        if n:
            out["stage"] = (f"High demand right now: {n} video{'s' if n != 1 else ''} ahead of yours" if _q.held else
                            f"Waiting in line: {n} video{'s' if n != 1 else ''} ahead of yours")
        elif n == 0 and _q.held:
            out["stage"] = "High demand right now: yours is next"
    return out


def save(job):
    ctx.bump(job.get("user"))
    with _lock:
        d = Path(job["dir"])
        for _ in range(5):
            try:
                text = json.dumps(job, indent=1)
                break
            except RuntimeError:  # changed mid-dump by another thread
                time.sleep(0.05)
        else:
            return
        tmp = d / "job.json.tmp"
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(d / "job.json")


def _set(job, **kw):
    with _lock:
        job.update(kw)
    save(job)


def _remap(path, folder: Path):
    """Paths saved before data moved into per-user folders (or on another machine): find the file by name."""
    if path and not Path(path).exists():
        cand = folder / Path(str(path).replace("\\", "/")).name
        if cand.exists():
            return str(cand)
    return path


def _load_file(f: Path, uid: str):
    try:
        job = json.loads(f.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return
    job.update(dir=str(f.parent), user=uid)
    job.setdefault("kind", "video")
    job.setdefault("creator", None)
    job.setdefault("options", {}).setdefault("captions", True)
    if job.get("source_path"):
        job["source_path"] = _remap(job["source_path"], f.parent)
    if job.get("source", {}).get("path"):
        job["source"]["path"] = _remap(job["source"]["path"], f.parent)
    if job.get("status") in ("queued", "running") and job.get("kind") != "live":
        # Picked up again as soon as the server is back (jobs.start), from the last finished part of the transcript.
        job.update(status="queued", stage="Picking up where it stopped", error=None, resume=True)
    if job.get("status") == "live":
        job.update(status="done", stage="Recording paused by a server update", was_live=True)
    buffered = job.get("kind") == "live" and any((f.parent / "buffer").glob("*.ts"))
    for c in job.get("clips", []):
        c.setdefault("captions", job["options"]["captions"])
        if c.get("src"):
            c["src"] = _remap(c["src"], f.parent / "clips")
        if c.get("status") in ("rendering", "queued"):
            if buffered and not c.get("src"):
                c["status"] = "queued"  # the stream is still on disk: live.recover() finishes these
                job["recover"] = True
            elif job.get("resume"):
                c["status"] = "queued"  # the video is being picked up again: this clip is made then
            elif job.get("kind") != "live" and (f.parent / "words.json").is_file():
                c["status"] = "queued"  # a single clip being re-made: jobs.start() makes it again
                job.setdefault("remake", []).append(c["id"])
            else:
                c.update(status="error", error="Interrupted by a restart. Open it and press Save and re-make.")
    _jobs[job["id"]] = job
    _by_user.setdefault(uid, {})[job["id"]] = job


def load_user(uid: str):
    d = config.USERS_DIR / uid
    for f in list((d / "jobs").glob("*/job.json")) + list((d / "creators").glob("*/*/*/job.json")):
        _load_file(f, uid)


def load_all():
    for d in config.USERS_DIR.iterdir():
        if d.is_dir():
            load_user(d.name)


def all_jobs() -> list:
    """Every user's jobs. Only for background work; never send this to a browser."""
    with _lock:
        return list(_jobs.values())


def list_jobs():
    u = ctx.uid()
    with _lock:
        return sorted((dict(j) for j in _by_user.get(u, {}).values()), key=lambda j: -j["created"])


def get(jid):
    """The job, only if it belongs to whoever this code is running for."""
    job = _jobs.get(jid)
    return job if job and job["user"] == ctx.uid() else None


def busy_count() -> int:
    u = ctx.uid()
    return sum(1 for j in list(_by_user.get(u, {}).values()) if j["kind"] == "video" and j["status"] in ("queued", "running"))


def waiting_total() -> int:
    return sum(1 for j in list(_jobs.values()) if j["kind"] == "video" and j["status"] == "queued")


def queue_epoch() -> int:
    return _q.epoch


def running_now() -> int:
    return _q.running


def create(source: dict, options: dict, enqueue=True, creator=None, kind="video") -> dict:
    jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:10]
    c = creators.get(creator) if creator else None
    if c:
        d = creators.root(c["id"]) / ("live" if kind == "live" else "videos") / jid
        base = {**DEFAULTS, **{k: c[k] for k in ("max_clips", "min_len", "max_len", "style", "layout", "captions")}}
    else:
        d, base, creator = config.user_dir(ctx.uid()) / "jobs" / jid, dict(DEFAULTS), None
    opts = {**base, **clean_options(options)}
    if opts["min_len"] >= opts["max_len"]:
        opts["min_len"] = max(5, opts["max_len"] - 5)
    job = {"id": jid, "user": ctx.uid(), "kind": kind, "creator": creator, "dir": str(d), "created": time.time(), "source": source,
           "options": opts, "status": "queued", "stage": "Waiting", "progress": 0.0,
           "title": source.get("name", ""), "uploader": "", "duration": 0, "clips": [], "error": None, "ai": {}}
    d.mkdir(parents=True)
    with _lock:
        _jobs[jid] = job
        _by_user.setdefault(job["user"], {})[jid] = job
    save(job)
    if enqueue:
        _q.put(("job", jid, None), user=job["user"])
    return job


def enqueue(job):
    save(job)
    _q.put(("job", job["id"], None), user=job["user"])


def submit(fn):
    """Run any heavy task (a render, a cleanup) on the single worker, in order."""
    _q.put(("fn", ctx.bind(fn), None))


def submit_live(fn):
    """Live-stream renders and cleanups: their own worker, so a long video can never hold them up."""
    _live_q.put(ctx.bind(fn))


def _live_worker():
    while True:
        fn = _live_q.get()
        try:
            fn()
        except Exception:  # noqa: BLE001
            traceback.print_exc()


def delete(jid):
    with _lock:
        job = _jobs.pop(jid, None)
        if job:
            _by_user.get(job["user"], {}).pop(jid, None)
    if job:
        ctx.bump(job["user"])
        shutil.rmtree(job["dir"], ignore_errors=True)
    return bool(job)


def _blurs(clip, raw) -> list:
    """Boxes to blur, as drawn on the clip's frame: [{box: [x, y, w, h] as parts of the picture, follow}]. Each is
    followed from the moment of that frame."""
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or len(raw) > render.BLUR_MOST:
        raise ValueError(f"A clip can have at most {render.BLUR_MOST} blurred boxes.")
    at = clip.get("frame_at")
    if at is None:
        at = (clip["start"] + clip["end"]) / 2
    out = []
    for b in raw:
        try:
            x, y, w, h = (float(v) for v in (b.get("box") if isinstance(b, dict) else None))
        except (TypeError, ValueError):
            raise ValueError("That blur box isn't valid.")
        if not all(math.isfinite(v) for v in (x, y, w, h)):
            raise ValueError("That blur box isn't valid.")
        x, y = max(0.0, min(1.0, x)), max(0.0, min(1.0, y))
        w, h = min(w, 1.0 - x), min(h, 1.0 - y)
        if w < 0.02 or h < 0.02:
            raise ValueError("That blur box is too small.")
        out.append({"box": [round(x, 4), round(y, 4), round(w, 4), round(h, 4)], "follow": bool(b.get("follow", True)),
                    "at": round(float(at), 2)})
    return out


def _sound_marks(job, raw) -> list:
    """New: the sound effects put on a clip, checked: [{k: which sound, t: seconds into the finished clip, v: loudness}]."""
    if not isinstance(raw, list):
        raise ValueError("Those sound effects aren't valid.")
    if len(raw) > sfx.MARKS_MOST:
        raise ValueError(f"A clip can have at most {sfx.MARKS_MOST} sound effects.")
    out = []
    for m in raw:
        if not isinstance(m, dict):
            raise ValueError("Those sound effects aren't valid.")
        k = str(m.get("k") or "")
        if not sfx.known(job["user"], k):
            raise ValueError("One of those sound effects isn't there any more. Remove it and try again.")
        try:
            t, v = float(m.get("t")), float(m.get("v", 1.0))
        except (TypeError, ValueError):
            raise ValueError("Those sound effects aren't valid.")
        if not (math.isfinite(t) and math.isfinite(v)) or not 0 <= t <= 200:
            raise ValueError("Those sound effects aren't valid.")
        out.append({"k": k, "t": round(t, 3), "v": round(max(0.0, min(2.0, v)), 2)})
    return sorted(out, key=lambda m: m["t"])


def _frame_box(job, box) -> list:
    """The part of the video to show on top in the IRL layout, as parts of the frame (x, y, width, height). It is
    given the band's shape and kept sensible by the renderer."""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        raise ValueError("That frame isn't valid.")
    try:
        vals = [float(v) for v in box]
    except (TypeError, ValueError):
        raise ValueError("That frame isn't valid.")
    if not all(math.isfinite(v) and -5 <= v <= 5 for v in vals):
        raise ValueError("That frame isn't valid.")
    if not (job.get("width") and job.get("height")):
        raise ValueError("The size of this video isn't known yet.")
    return render.split_frame(vals, int(job["width"]), int(job["height"]))


def _hand_box(job, box) -> list:
    """A webcam box someone drew on a frame, as parts of the frame (x, y, width, height from 0 to 1), turned into
    pixels of the video. Anything that is not a sensible box inside the picture is refused."""
    if not isinstance(box, (list, tuple)) or len(box) != 4:
        raise ValueError("Draw a box around the webcam first.")
    try:
        fx, fy, fw, fh = (float(v) for v in box)
    except (TypeError, ValueError):
        raise ValueError("Draw a box around the webcam first.")
    if not all(math.isfinite(v) for v in (fx, fy, fw, fh)):
        raise ValueError("Draw a box around the webcam first.")
    fx, fy = max(0.0, min(1.0, fx)), max(0.0, min(1.0, fy))
    fw, fh = min(fw, 1.0 - fx), min(fh, 1.0 - fy)
    if fw < 0.04 or fh < 0.04:
        raise ValueError("That box is too small. Draw it around the whole webcam.")
    w, h = int(job.get("width") or 0), int(job.get("height") or 0)
    if not w or not h:
        raise ValueError("This video hasn't been read yet. Try again when it has finished.")
    x, y = int(round(fx * w)), int(round(fy * h))
    return [x, y, max(16, min(w - x, int(round(fw * w)))), max(16, min(h - y, int(round(fh * h))))]


def frame_for(job, clip) -> Path:
    """One still from the middle of a clip, from the video it is cut from (not the finished short), so the webcam
    can be marked on it. Made once and kept."""
    out = Path(job["dir"]) / "clips" / f"{clip['id']}.frame.jpg"
    if out.is_file() and clip.get("frame_at") is not None:
        return out
    if clip.get("src") and Path(clip["src"]).is_file():
        src, t = Path(clip["src"]), (clip["start"] + clip["end"]) / 2 - clip.get("src_offset", 0.0)
    elif job.get("source_path") and Path(job["source_path"]).is_file():
        src, t = Path(job["source_path"]), (clip["start"] + clip["end"]) / 2
    else:
        raise FileNotFoundError("The original video is no longer here.")
    out.parent.mkdir(parents=True, exist_ok=True)
    media.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, t):.2f}", "-i", str(src), "-frames:v", "1",
               "-vf", "scale=960:-2", "-q:v", "4", str(out)], timeout=60)
    clip["frame_at"] = round(t + clip.get("src_offset", 0.0) if clip.get("src") else t, 2)   # in seconds of the video
    save(job)
    return out


STRIP_N = 10                 # pictures in the strip a clip is trimmed on
STRIP_W, STRIP_H = 192, 108


def strip_for(job, clip) -> tuple:
    """A row of small pictures across the clip and a little either side of it, to drag its start and end on.
    Returns (picture file, from, to): the seconds of the video the row covers. Made once for each stretch."""
    dur = float(job.get("duration") or 0) or clip["end"] + 30
    if clip.get("src") and Path(clip["src"]).is_file():
        src, off = Path(clip["src"]), clip.get("src_offset", 0.0)
        lo_b, hi_b = off, clip.get("src_end", dur)
    elif job.get("source_path") and Path(job["source_path"]).is_file():
        src, off, lo_b, hi_b = Path(job["source_path"]), 0.0, 0.0, dur
    else:
        raise FileNotFoundError("The original video is no longer here.")
    pad = max(10.0, (clip["end"] - clip["start"]) * 0.5)
    lo, hi = round(max(lo_b, clip["start"] - pad), 1), round(min(hi_b, clip["end"] + pad), 1)
    if hi - lo < 1:
        raise FileNotFoundError("There is too little of the video here to trim on.")
    out = Path(job["dir"]) / "clips" / f"{clip['id']}.strip.jpg"
    if out.is_file() and clip.get("strip") == [lo, hi]:
        return out, lo, hi
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd, parts = ["ffmpeg", "-y", "-v", "error"], []
    for i in range(STRIP_N):
        t = lo + (i + 0.5) * (hi - lo) / STRIP_N - off
        cmd += ["-ss", f"{max(0.0, t):.2f}", "-i", str(src)]
        parts.append(f"[{i}:v]scale={STRIP_W}:{STRIP_H}:force_original_aspect_ratio=increase,"
                     f"crop={STRIP_W}:{STRIP_H},setsar=1[p{i}]")
    fc = ";".join(parts) + ";" + "".join(f"[p{i}]" for i in range(STRIP_N)) + f"hstack=inputs={STRIP_N}[s]"
    media.run(cmd + ["-filter_complex", fc, "-map", "[s]", "-frames:v", "1", "-q:v", "5", str(out)], timeout=90)
    clip["strip"] = [lo, hi]
    save(job)
    return out, lo, hi


CAPTION_EDIT_MAX = 3000      # words in one clip's edited captions


def _edited(clip, raw) -> dict:
    """Captions typed in by hand: each word with when it is said. They replace what was heard over the stretch
    of video the clip covered when they were edited, and stay through later re-makes and trims."""
    if not isinstance(raw, list) or len(raw) > CAPTION_EDIT_MAX:
        raise ValueError("Those captions aren't valid.")
    lo, hi = float(clip["start"]), float(clip["end"])
    out = []
    for x in raw:
        if not isinstance(x, dict):
            raise ValueError("Those captions aren't valid.")
        w = re.sub(r"[\x00-\x1f\x7f{}\\]+", "", str(x.get("w", ""))).strip()[:40]
        try:
            a, b = float(x.get("s")), float(x.get("e"))
        except (TypeError, ValueError):
            raise ValueError("Those captions aren't valid.") from None
        if not (math.isfinite(a) and math.isfinite(b)) or not lo - 2 <= a <= hi + 2 or not 0 <= b - a <= 10:
            raise ValueError("Those captions aren't valid.")
        if w:
            out.append({"w": w, "s": round(a, 2), "e": round(b, 2)})
    out.sort(key=lambda w: w["s"])
    return {"edited_words": out, "edited_span": [round(lo - 0.05, 2), round(hi, 2)]}


def _with_edits(clip, words) -> list:
    """The words of a clip, with the ones typed in by hand in place of what was heard."""
    span = clip.get("edited_span")
    if not span:
        return words
    a, b = span
    mine = [dict(w) for w in clip.get("edited_words") or []]
    return sorted([w for w in words if not a <= w["s"] < b] + mine, key=lambda w: w["s"])


def caption_words_for(job, clip) -> list:
    """The captions of a clip as they are drawn on it, to edit. Nothing is asked of the AI here: a clip that was
    made shows the words it was made with."""
    span = [round(clip["start"], 2), round(clip["end"], 2), "en2"]
    if clip.get("fixed_for") == span and clip.get("fixed_words"):
        raw = clip["fixed_words"]
    else:
        f = Path(job["dir"]) / "words.json"
        try:
            words = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else []
        except ValueError:
            words = []
        raw = [w for w in words if clip["start"] - 1 <= w["s"] <= clip["end"] + 1]
    out = _with_edits(clip, roman.words(raw))
    return [{"w": str(w["w"]), "s": round(float(w["s"]), 2), "e": round(float(w["e"]), 2)}
            for w in out if clip["start"] - 0.05 <= w["s"] < clip["end"]]


SKIP_MAX = 20                # parts cut out of one clip
SKIP_MIN = 0.2               # seconds: anything shorter is not a part


def _skips(raw) -> list:
    """Parts cut out of the middle of a clip, as [[from, to], ...] in seconds of the video, checked."""
    if not isinstance(raw, list) or len(raw) > SKIP_MAX:
        raise ValueError("Those cut parts aren't valid.")
    out = []
    for x in raw:
        try:
            a, b = float(x[0]), float(x[1])
        except (TypeError, ValueError, IndexError, KeyError):
            raise ValueError("Those cut parts aren't valid.") from None
        if not (math.isfinite(a) and math.isfinite(b)) or a < 0 or b <= a:
            raise ValueError("Those cut parts aren't valid.")
        out.append([a, b])
    return out


def _fit_skips(skips, start, end) -> list:
    """The cut parts inside the clip, joined where they touch. What is left has to still be a clip."""
    parts = sorted([max(a, start), min(b, end)] for a, b in skips)
    merged = []
    for a, b in parts:
        if b - a < SKIP_MIN:
            continue
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    merged = [[round(a, 2), round(b, 2)] for a, b in merged]
    if end - start - sum(b - a for a, b in merged) < 3:
        raise ValueError("What is left after the cut parts must be at least 3 seconds long.")
    return merged


def _changed(job, clip, changes: dict) -> dict:
    """The clip as it would be with these changes, checked. Nothing is saved."""
    new = dict(clip)
    for k in ("captions",) + EFFECTS:
        if k in changes:
            new.update(clean_options({k: changes[k]}))
    if "look" in changes:
        new["look"] = changes["look"] if changes["look"] in polish.LOOKS else ""
    if "bleep_how" in changes:                   # new: how swearing is hidden
        new["bleep_how"] = polish.bleep_how(changes)
    if changes.get("caption_reset"):
        new.update(edited_words=None, edited_span=None)
    elif changes.get("caption_words") is not None:
        new.update(_edited(clip, changes["caption_words"]))
    for k in ("start", "end"):
        if k in changes:
            new[k] = round(float(changes[k]), 2)
    if "src_offset" in clip:  # live clip: can only move inside the saved piece of stream
        new["start"] = max(new["start"], clip["src_offset"])
        new["end"] = min(new["end"], clip["src_end"])
    if not (math.isfinite(new["start"]) and math.isfinite(new["end"])) or new["start"] < 0:
        raise ValueError("Those times aren't valid.")
    if not 3 <= new["end"] - new["start"] <= 180:
        raise ValueError("A clip can be 3 to 180 seconds long.")
    for k in ("hook", "title", "description", "style", "layout"):
        if k in changes:
            new[k] = str(changes[k])[:{"hook": 60, "title": 100, "description": 2000}.get(k, 20)]
    if "hashtags" in changes:
        raw = changes["hashtags"]
        words = raw if isinstance(raw, list) else str(raw or "").replace(",", " ").split()
        tags, seen = [], set()
        for t in words[:40]:
            t = re.sub(r"\W", "", str(t))[:30]
            if t and t.lower() not in seen:
                seen.add(t.lower())
                tags.append(t)
        new["hashtags"] = tags[:15]
    if new.get("style") not in render.STYLES:
        new["style"] = DEFAULTS["style"]
    if new.get("layout") not in render.LAYOUTS:
        new["layout"] = DEFAULTS["layout"]
    if changes.get("facecam_box") is not None:
        new["facecam"] = _hand_box(job, changes["facecam_box"])
    if changes.get("frame_box") is not None:
        new["frame"] = _frame_box(job, changes["frame_box"])
    if "bg" in changes:
        name = str(changes["bg"] or "")
        if name and not gameplay.file(job["user"], name):
            raise ValueError("That gameplay video isn't there any more. Pick another.")
        if name != new.get("bg"):
            new.pop("bg_at", None)               # a part chosen in another video means nothing in this one
        new["bg"] = name
    if changes.get("bg_at") is not None:
        try:
            at = float(changes["bg_at"])
        except (TypeError, ValueError):
            raise ValueError("That part of the gameplay video isn't valid.")
        if not (math.isfinite(at) and at >= 0) or not new.get("bg"):
            raise ValueError("That part of the gameplay video isn't valid.")
        new["bg_at"] = round(at, 2)
    if "bg_speed" in changes:                    # new: how fast the gameplay video below plays
        try:
            sp = float(changes["bg_speed"] if changes["bg_speed"] is not None else 1)
        except (TypeError, ValueError):
            raise ValueError("That gameplay speed isn't valid.")
        if not (math.isfinite(sp) and gameplay.SPEEDS[0] <= sp <= gameplay.SPEEDS[1]):
            raise ValueError(f"The gameplay speed can be {gameplay.SPEEDS[0]:g}x to {gameplay.SPEEDS[1]:g}x.")
        sp = round(sp * 20) / 20
        if sp == 1:
            new.pop("bg_speed", None)
        else:
            new["bg_speed"] = sp
    if "cold_box" in changes:
        box = changes["cold_box"]
        if not box:
            new.pop("cold_hand", None)           # back to the one PeakCut picks
        else:
            try:
                a, b = (float(v) for v in box)
            except (TypeError, ValueError):
                raise ValueError("That cold open isn't valid.")
            if not (math.isfinite(a) and math.isfinite(b)) or b - a < polish.HAND_TEASER[0]:
                raise ValueError("A cold open has to be at least half a second long.")
            if b - a > polish.HAND_TEASER[1]:
                raise ValueError(f"A cold open can be at most {polish.HAND_TEASER[1]:g} seconds long.")
            if a < new["start"] - 0.05 or b > new["end"] + 0.05:
                raise ValueError("The cold open has to be a part of the clip.")
            new["cold_hand"] = [round(max(a, new["start"]), 2), round(min(b, new["end"]), 2)]
    hand = new.get("cold_hand")
    if hand and (hand[0] < new["start"] - 0.05 or hand[1] > new["end"] + 0.05):
        new.pop("cold_hand")                     # trimmed away: PeakCut picks one again
    if "follow" in changes:                      # new: the frame follows the person
        new["follow"] = changes["follow"] is True
    if "blurs" in changes:                       # new: boxes to blur, drawn on the clip's frame
        new["blurs"] = _blurs(clip, changes["blurs"])
    for k in ("hook_pos", "cap_pos"):            # new: the heading and captions dragged into place
        if k in changes:
            v = changes[k]
            if v is None:
                new.pop(k, None)
            else:
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    raise ValueError("That position isn't valid.")
                if not (math.isfinite(v) and 0 <= v <= 1):
                    raise ValueError("That position isn't valid.")
                new[k] = round(max(0.04, min(0.96, v)), 4)
    if "sound_marks" in changes:                 # new: sound effects put on the clip in the Sound effects window
        new["sound_marks"] = _sound_marks(job, changes["sound_marks"])
    if "skip" in changes:
        new["skip"] = _skips(changes["skip"])
    if new.get("skip"):
        new["skip"] = _fit_skips(new["skip"], new["start"], new["end"])
    return new


def request_render(jid, cid, changes: dict):
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    new = _changed(job, clip, changes)
    if changes.get("facecam_box") is not None:
        job["facecam"] = new["facecam"]          # the same webcam for every clip of this video from now on
        job["facecam_looked"] = True
    clip.update(new, status="queued")
    save(job)
    _q.put(("clip", jid, cid))


PREVIEWS = threading.BoundedSemaphore(2)      # drafts made at once on this server


def preview_name(cid) -> str:
    return f"{cid}-preview"


def preview(jid, cid, changes: dict) -> str:
    """A quick, small draft of the clip with these changes (trim, cut parts, captions, layout, extras), to look at
    before re-making it. The clip itself is not touched. Returns the draft's file name."""
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    new = _changed(job, clip, changes)
    if not (new.get("src") and Path(new["src"]).is_file()) and not (job.get("source_path") and Path(job["source_path"]).is_file()):
        raise FileNotFoundError("The original video is no longer here, so there is nothing to make a preview from.")
    words = []
    f = Path(job["dir"]) / "words.json"
    if (new.get("captions", True) or new.get("cut_silence")) and f.is_file():
        words = json.loads(f.read_text(encoding="utf-8"))
    if not PREVIEWS.acquire(timeout=120):
        raise RuntimeError("Other previews are being made. Try again in a moment.")
    try:
        _make(job, new, words, preview_name(cid), draft=True)
    finally:
        PREVIEWS.release()
    for k in ("cold", "labels", "sticker_ai", "spk"):   # worked out for the preview: kept, so the re-make doesn't do it again
        if new.get(k) and new.get(k) != clip.get(k):
            clip[k] = new[k]
    save(job)
    return preview_name(cid) + ".mp4"


def _ask_for_edit(job, clip, words):
    """The teaser line and the on-screen labels, asked of the AI once for each stretch of the clip and kept with it
    (so a re-make or a preview doesn't ask again). Times are kept as seconds into the clip. Without an AI, nothing
    is kept and the clip picks them by loudness instead."""
    span = [round(clip["start"], 2), round(clip["end"], 2)]
    if not (clip.get("cold_open") or clip.get("callouts") or clip.get("stickers")):
        return
    said = [dict(w, s=round(w["s"] - clip["start"], 2), e=round(w["e"] - clip["start"], 2))
            for w in _with_edits(clip, words) if clip["start"] <= w["s"] < clip["end"]]
    if len(said) < 6:
        return
    usage.set_context(job.get("creator"), job.get("title") or "")
    if clip.get("cold_open") and not clip.get("cold_hand") and (clip.get("cold") or {}).get("for") != span:
        at = brain.cold_open(said, job.get("title") or "")
        if at:
            clip["cold"] = {"for": span, "at": [at[0] + clip["start"], at[1] + clip["start"]]}
    if clip.get("callouts") and (clip.get("labels") or {}).get("for") != span:
        items = brain.callouts(said, job.get("title") or "", clip["end"] - clip["start"])
        if items is not None:
            clip["labels"] = {"for": span, "items": items}
    if clip.get("stickers") and (clip.get("sticker_ai") or {}).get("for") != span:
        items = brain.stickers(said, job.get("title") or "", clip["end"] - clip["start"], tuple(polish.STICKERS))
        if items is not None:
            clip["sticker_ai"] = {"for": span, "items": items}


def _make(job, clip, words, name, draft=False) -> dict:
    """Make the clip's video from its source, with everything asked of it, into the clips folder as <name>."""
    d = Path(job["dir"])
    off = clip.get("src_offset", 0.0)
    src = Path(clip["src"]) if clip.get("src") else Path(job["source_path"])
    _face_for(job, clip, src)
    if not clip.get("src"):
        clip["end"] = min(clip["end"], job["duration"])
    _ask_for_edit(job, clip, words)
    local = dict(clip, start=clip["start"] - off, end=clip["end"] - off, hook=roman.to_roman(clip.get("hook") or ""),
                 skip=[[a - off, b - off] for a, b in clip.get("skip") or []],
                 handle=clip.get("handle") or job.get("uploader") or "")
    span = [round(clip["start"], 2), round(clip["end"], 2)]
    if clip.get("cold_open") and (clip.get("cold") or {}).get("for") == span and clip["cold"].get("at"):
        a, b = clip["cold"]["at"]
        local["cold_at"] = [a - clip["start"], b - clip["start"]]
    if clip.get("cold_hand"):
        a, b = clip["cold_hand"]
        local["cold_hand"] = [a - clip["start"], b - clip["start"]]
    if clip.get("stickers") and (clip.get("sticker_ai") or {}).get("for") == span:
        local["sticker_list"] = clip["sticker_ai"]["items"]
    if clip.get("blurs"):
        local["blurs"] = [dict(b, at=b["at"] - clip["start"]) for b in clip["blurs"]]
    if clip.get("frame_at") is not None:
        local["follow_at"] = clip["frame_at"] - clip["start"]
    if clip.get("sound_marks"):                  # new: each hand-put sound effect with its file (gone ones left out)
        local["sound_files"] = [dict(m, file=str(f)) for m in clip["sound_marks"]
                                if (f := sfx.file_for(job["user"], m["k"])) is not None]
    if clip.get("callouts") and (clip.get("labels") or {}).get("for") == span and clip["labels"].get("items") is not None:
        local["callout_list"] = [dict(x, t=x["t"]) for x in clip["labels"]["items"]]
    near = _caption_words(job, clip, words, off) if clip.get("captions", True) else []
    if clip.get("speakers") and near:            # new: each person's words in their own colour
        near = _with_speakers(job, clip, src, off, near)
    speech = None
    if clip.get("cut_silence") and not near:      # captions off: dead air is still found from what was said
        speech = [dict(w, s=w["s"] - off, e=w["e"] - off) for w in _with_edits(clip, words)
                  if clip["start"] - 1 <= w["s"] <= clip["end"] + 1]
    background = None
    if clip.get("layout") == "split":
        game = gameplay.pick(job["user"], clip.get("bg") or "", clip["id"])
        if game:
            # the part the person chose (only for the video they picked), or else one picked for the clip
            chosen = clip.get("bg_at") if clip.get("bg") == game.name else None
            speed = gameplay.speed_of(clip)          # faster gameplay goes through more of the video
            background = (game, gameplay.start_at(game, (clip["end"] - clip["start"]) * speed, clip["id"], chosen), speed)
    out = render.render_clip(src, d / "clips", name, local, near, job["width"], job["height"], speech=speech, draft=draft,
                             background=background)
    used = out.pop("teaser", None)               # the cold open it opens on, kept so it can be shown and moved
    out["cold_used"] = [round(t + off, 2) for t in used] if used else None
    if background and out.get("layout") == "split":
        out["bg_used"], out["bg_at_used"] = background[0].name, background[1]
    return out


# ---------------------------------------------------------------- new: earlier versions of a clip
VERSIONS_KEEP = 3          # earlier versions kept of each clip; older ones are deleted
VERSION_FILES = ("mp4", "jpg", "look.jpg", "base.m4a")
_NOT_SETTINGS = {"id", "versions", "status", "error", "file", "cover", "version", "made_at", "strip", "wave", "remake_error"}


def _settings(clip) -> dict:
    return json.loads(json.dumps({k: v for k, v in clip.items() if k not in _NOT_SETTINGS}))


def _keep_version(job, clip):
    """Before a re-make: the clip as it is now is kept as an earlier version (its files moved aside, its settings
    copied), so it can be gone back to. Returns the entry, or None if there was nothing made to keep."""
    d = Path(job["dir"]) / "clips"
    main = d / f"{clip['id']}.mp4"
    if not clip.get("version") or not main.is_file():
        return None
    v = clip["version"]
    entry = {"v": v, "at": time.time(), "file": f"{clip['id']}.v{v}.mp4", "cover": f"{clip['id']}.v{v}.jpg",
             "settings": _settings(clip)}
    for ext in VERSION_FILES:
        f = d / f"{clip['id']}.{ext}"
        if f.is_file():
            os.replace(f, d / f"{clip['id']}.v{v}.{ext}")
    vs = [x for x in clip.get("versions") or [] if x.get("v") != v]
    clip["versions"] = [entry] + vs
    for old in clip["versions"][VERSIONS_KEEP:]:
        for ext in VERSION_FILES:
            (d / f"{clip['id']}.v{old['v']}.{ext}").unlink(missing_ok=True)
    clip["versions"] = clip["versions"][:VERSIONS_KEEP]
    return entry


def _unkeep(job, clip, entry):
    """The re-make failed: the version moved aside goes back to being the clip."""
    d = Path(job["dir"]) / "clips"
    for ext in VERSION_FILES:
        f = d / f"{clip['id']}.v{entry['v']}.{ext}"
        if f.is_file():
            os.replace(f, d / f"{clip['id']}.{ext}")
    clip["versions"] = [x for x in clip.get("versions") or [] if x is not entry]


def restore_version(jid, cid, v):
    """Go back to an earlier version: it becomes the clip again, settings and all, and the clip as it was becomes
    an earlier version itself (so going back can be undone too)."""
    job = _jobs[jid]
    clip = next(c for c in job["clips"] if c["id"] == cid)
    if clip.get("status") in ("queued", "rendering"):
        raise ValueError("This clip is being made. Try again when it has finished.")
    entry = next((x for x in clip.get("versions") or [] if x.get("v") == v), None)
    d = Path(job["dir"]) / "clips"
    if not entry or not (d / entry["file"]).is_file():
        raise FileNotFoundError("That version isn't kept any more.")
    clip["versions"] = [x for x in clip["versions"] if x is not entry]
    now = _keep_version(job, clip)
    for ext in VERSION_FILES:
        f = d / f"{cid}.v{v}.{ext}"
        if f.is_file():
            os.replace(f, d / f"{cid}.{ext}")
    keep = {k: clip[k] for k in ("id", "versions", "made_at") if k in clip}
    clip.clear()
    clip.update(entry["settings"], **keep, status="done", error=None, file=f"{cid}.mp4", cover=f"{cid}.jpg",
                version=max([x["v"] for x in clip.get("versions") or []] + [v, now["v"] if now else 0]) + 1)
    save(job)
    return clip


def versions_public(clip) -> list:
    return [{"v": x["v"], "at": x["at"], "file": x["file"], "cover": x["cover"]} for x in clip.get("versions") or []]


# ---------------------------------------------------------------- new: the sound as a picture, for trimming
def wave_for(job, clip) -> Path:
    """How loud the sound is across the trim strip, drawn as a wave the same width as the strip's pictures."""
    _pic, lo, hi = strip_for(job, clip)
    out = Path(job["dir"]) / "clips" / f"{clip['id']}.wave.png"
    if out.is_file() and clip.get("wave") == [lo, hi]:
        return out
    if clip.get("src") and Path(clip["src"]).is_file():
        src, off = Path(clip["src"]), clip.get("src_offset", 0.0)
    else:
        src, off = Path(job["source_path"]), 0.0
    media.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, lo - off):.2f}", "-t", f"{hi - lo:.2f}", "-i", str(src),
               "-filter_complex", "[0:a:0]aformat=channel_layouts=mono,showwavespic=s=1600x72:scale=cbrt:draw=full:colors=0xFFFFFF",
               "-frames:v", "1", str(out)], timeout=90)
    clip["wave"] = [lo, hi]
    save(job)
    return out


# ---------------------------------------------------------------- new: heading ideas and a cover picture
def headings(job, clip) -> list:
    """Three headings written by the AI for this clip, to pick from."""
    f = Path(job["dir"]) / "words.json"
    words = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else []
    said = [dict(w, s=round(w["s"] - clip["start"], 2), e=round(w["e"] - clip["start"], 2))
            for w in _with_edits(clip, words) if clip["start"] <= w["s"] < clip["end"]]
    usage.set_context(job.get("creator"), job.get("title") or "")
    return brain.hook_options(said, job.get("title") or "", clip.get("hook") or "")


def cover_picture(job, clip, text=None) -> Path:
    """A cover for the clip (a Shorts or TikTok cover): its picture with the heading big across the top."""
    from PIL import Image, ImageDraw, ImageFont
    d = Path(job["dir"]) / "clips"
    base = d / f"{clip['id']}.look.jpg"
    if not base.is_file():
        base = d / str(clip.get("cover") or "")
    if not base.is_file():
        raise FileNotFoundError("This clip hasn't been made yet.")
    text = " ".join(t for emo, t in render.split_emoji(str(text if text is not None else clip.get("hook") or "")) if not emo)
    text = re.sub(r"\s+", " ", text).strip().upper()[:80]
    im = Image.open(base).convert("RGB").resize((render.W, render.H))
    shade = Image.new("L", (1, render.H))
    for y in range(render.H):                    # darker at the top, so the words stand out on any picture
        shade.putpixel((0, y), int(150 * max(0.0, 1 - y / (render.H * 0.55))))
    im = Image.composite(Image.new("RGB", im.size, (0, 0, 0)), im, shade.resize(im.size))
    if text:
        font_file = Path(render.__file__).resolve().parent / "fonts" / render.FONT_FILES["Archivo Black"]
        size, lines = 150, [text]
        while size >= 70:
            f = ImageFont.truetype(str(font_file), size)
            lines, cur = [], ""
            for w in text.split():
                t = (cur + " " + w).strip()
                if f.getlength(t) <= 960 or not cur:
                    cur = t
                else:
                    lines.append(cur)
                    cur = w
            lines.append(cur)
            if len(lines) <= 4 and all(f.getlength(l) <= 960 for l in lines):
                break
            size -= 10
        draw = ImageDraw.Draw(im)
        y = int(render.H * 0.2) - len(lines) * size * 0.55
        for l in lines:
            draw.text((render.W // 2, y), l, font=f, fill="white", anchor="mt", stroke_width=max(6, size // 14),
                      stroke_fill="black")
            y += size * 1.1
    out = d / f"{clip['id']}.cover-picture.jpg"
    im.save(out, quality=90)
    return out


# ---------------------------------------------------------------- new: the Sound effects window's timeline
TL_FRAMES, TL_W, TL_H = 40, 72, 128       # pictures across the finished clip, and the size of each


def _finished(job, clip) -> Path:
    f = Path(job["dir"]) / "clips" / f"{clip['id']}.mp4"
    if not f.is_file():
        raise FileNotFoundError("This clip hasn't been made yet.")
    return f


def _length(f: Path) -> float:
    out = media.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(f)],
                    timeout=60)
    try:
        return float(str(out).strip().splitlines()[-1])
    except (ValueError, IndexError):
        return 0.0


def timeline_for(job, clip) -> tuple:
    """(picture, seconds): pictures across the finished clip side by side, for the Sound effects window."""
    mp4 = _finished(job, clip)
    out = mp4.with_name(f"{clip['id']}.tl.jpg")
    dur = float(clip.get("length") or 0) or _length(mp4)
    if dur <= 0:
        raise FileNotFoundError("This clip can't be read.")
    if out.is_file() and out.stat().st_mtime >= mp4.stat().st_mtime:
        return out, dur
    cmd = ["ffmpeg", "-y", "-v", "error"]
    parts = []
    for i in range(TL_FRAMES):
        cmd += ["-ss", f"{dur * (i + 0.5) / TL_FRAMES:.2f}", "-i", str(mp4)]
        parts.append(f"[{i}:v]scale={TL_W}:{TL_H}:force_original_aspect_ratio=increase,crop={TL_W}:{TL_H},setsar=1[p{i}]")
    fc = ";".join(parts) + ";" + "".join(f"[p{i}]" for i in range(TL_FRAMES)) + f"hstack=inputs={TL_FRAMES}[s]"
    media.run(cmd + ["-filter_complex", fc, "-map", "[s]", "-frames:v", "1", "-q:v", "5", str(out)], timeout=120)
    return out, dur


def clip_wave_for(job, clip) -> Path:
    """The finished clip's sound as a wave (without the sound effects put on by hand, when it has some)."""
    mp4 = _finished(job, clip)
    base = mp4.with_name(f"{clip['id']}.base.m4a")
    src = base if clip.get("sounds_baked") and base.is_file() else mp4
    out = mp4.with_name(f"{clip['id']}.cwave.png")
    if out.is_file() and out.stat().st_mtime >= src.stat().st_mtime:
        return out
    media.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-filter_complex",
               "[0:a:0]aformat=channel_layouts=mono,showwavespic=s=3000x140:scale=cbrt:draw=full:colors=0xFFFFFF",
               "-frames:v", "1", str(out)], timeout=90)
    return out


# ---------------------------------------------------------------- new: thumbnail text ideas
def thumb_ideas(job, clip) -> list:
    f = Path(job["dir"]) / "words.json"
    words = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else []
    said = [dict(w, s=round(w["s"] - clip["start"], 2), e=round(w["e"] - clip["start"], 2))
            for w in _with_edits(clip, words) if clip["start"] <= w["s"] < clip["end"]]
    usage.set_context(job.get("creator"), job.get("title") or "")
    return brain.thumb_words(said, job.get("title") or "", clip.get("hook") or "")


def render_one(job, clip, words):
    d = Path(job["dir"])
    clip["status"] = "rendering"
    save(job)
    kept = None
    try:
        if not clip.get("src") and not job.get("source_path"):
            _piece_again(job, clip)
        kept = _keep_version(job, clip)
        out = _make(job, clip, words, clip["id"])
        kept = None
        asked = clip.get("layout")
        if asked in render.FACECAM_LAYOUTS and not clip.get("facecam"):
            # The webcam wasn't found, so the clip was made without it. The layout that was asked for is kept,
            # and the clip says so: the person can mark the webcam by hand and make it again.
            out.pop("layout", None)
            clip["no_cam"] = True
        else:
            clip.pop("no_cam", None)
        if asked == "split" and out.get("layout") != "split":
            # No gameplay video to put below yet: made with the whole picture, and the clip says so.
            out.pop("layout", None)
            clip["no_bg"] = True
        else:
            clip.pop("no_bg", None)
        clip.pop("remake_error", None)
        clip.update(out, status="done", version=clip.get("version", 0) + 1, error=None)
        post = {k: clip[k] for k in ("title", "description", "hashtags", "hook", "start", "end", "score")}
        (d / "clips" / f"{clip['id']}.json").write_text(json.dumps(post, indent=1), encoding="utf-8")
        if clip["version"] == 1:
            clip.setdefault("made_at", time.time())
            creators.log(job["creator"], f"Clip ready (score {clip['score']}): {clip['title'] or clip['hook']}")
            save(job)
            for fn in on_clip_ready:
                try:
                    fn(job, clip)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
    except Exception as e:  # noqa: BLE001
        if kept:
            _unkeep(job, clip, kept)             # the clip as it was stays the clip, and says the re-make failed
            clip.update(status="done", error=None, remake_error=safe.friendly(e, 300))
            creators.log(job["creator"], f"Re-make failed, the clip is as it was: {safe.friendly(e, 200)}")
        else:
            clip.update(status="error", error=safe.friendly(e, 400))
            creators.log(job["creator"], f"Clip failed: {safe.friendly(e, 200)}")
    save(job)


def _with_speakers(job, clip, src, off, near):
    """New: the caption words, each marked with who said it. Who speaks when is found once for each stretch of the
    clip and kept with it, so a re-make doesn't work it out again. If it can't be found, the words stay as they were."""
    span = [round(clip["start"], 2), round(clip["end"], 2)]
    got = clip.get("spk") or {}
    if got.get("for") != span:
        try:
            segs = speakers.find(src, clip["start"] - off, clip["end"] - off)
        except Exception as e:  # noqa: BLE001 - the clip is still made, in the usual colours
            print(f"  speaker colours left out for {clip.get('id')}: {e}", flush=True)
            return near
        got = {"for": span, "segs": [[round(a + off, 2), round(b + off, 2), k] for a, b, k in segs]}
        clip["spk"] = got
    return speakers.tag(near, [(a - off, b - off, k) for a, b, k in got["segs"]])


def _caption_words(job, clip, words, off):
    span = [round(clip["start"], 2), round(clip["end"], 2), "en2"]      # "en2": captions made always-English
    if clip.get("fixed_for") == span and clip.get("fixed_words") and not any(
            roman.needs_roman(w.get("w", "")) for w in clip["fixed_words"]):
        raw = clip["fixed_words"]          # already tidied for this exact span: no second AI call
    else:
        raw = [w for w in words if clip["start"] - 1 <= w["s"] <= clip["end"] + 1]
        try:
            usage.set_context(job.get("creator"), job.get("title") or "")
            raw = brain.english_captions(raw, job.get("lang") or "", job.get("title") or "",
                                         youtube_english=lambda: _english_part(job, clip))
            clip.update(fixed_words=raw, fixed_for=span)
        except Exception:  # noqa: BLE001 - captions still render with the words as heard
            pass
    # the last word on it: whatever was said, nothing is drawn in Hindi or Urdu script; then what was typed in
    return [dict(w, s=w["s"] - off, e=w["e"] - off) for w in _with_edits(clip, roman.words(raw))]


CLIP_MINUTES = float(config.env("PEAKCUT_CLIP_MINUTES", "15"))     # the longest one clip may take to make


def _wait_for_clips(job, futures, began, workers):
    """Wait for a video's clips, but not for ever. A clip that hangs (a download that stalls, an encoder that
    freezes) used to keep the whole video "in progress", and no other clip could be re-made. Now it is marked as
    failed after CLIP_MINUTES and the video finishes with the clips that did work."""
    left, given_up = list(futures), 0
    late = "This clip took too long and was stopped. Open it and press Save and re-make to try again."
    while left:
        still = []
        for f, clip in left:
            if f.done():
                f.result()
                continue
            t = began.get(clip["id"])
            if (t and time.time() - t > CLIP_MINUTES * 60) or (not t and given_up >= workers):
                given_up += 1
                clip.update(status="error", error=late)
                creators.log(job["creator"], f"Clip stopped after {CLIP_MINUTES:g} minutes: {clip.get('title') or clip.get('hook') or clip['id']}")
                save(job)
                continue
            still.append((f, clip))
        left = still
        if left:
            time.sleep(1)


def _english_part(job, clip):
    """YouTube's English captions for just this clip, for a video in another language. Fetched once per video."""
    if (job.get("source") or {}).get("type") != "url":
        return None
    f = Path(job["dir"]) / "words_en.json"
    if f.is_file():
        en = json.loads(f.read_text(encoding="utf-8"))
    else:
        try:
            en = media.youtube_english_words(job["source"]["url"]) or []
        except Exception:  # noqa: BLE001 - YouTube often refuses its translations: the AI translates instead
            en = []
        f.write_text(json.dumps(en), encoding="utf-8")       # asked once per video, refused or not
    return [w for w in en if clip["start"] - 0.5 <= w["s"] <= clip["end"] + 0.5]


LONG_VIDEO = 40 * 60   # above this, fetch only the pieces that become clips
PAD = 8                # seconds kept either side of a fetched piece, so clips can be re-trimmed


def _piece_again(job, clip):
    """Remaking a clip whose own piece of the video was never fetched (its first try failed) and whose whole video
    is not here: fetch the piece now, cut exactly at the asked time, so no sound matching is needed."""
    src = job.get("source") or {}
    if src.get("type") != "url" or not src.get("url"):
        raise RuntimeError("The original video is no longer here, so this clip can't be made again. Add the video again.")
    d = Path(job["dir"])
    want = max(0.0, clip["start"] - PAD)
    until = clip["end"] + PAD if not job.get("duration") else min(job["duration"], clip["end"] + PAD)
    try:
        piece = media.download_section(src["url"], d / "clips", f"{clip['id']}.src", want, until,
                                       *_dl_quality(job["options"]), exact=True)
        meta = media.probe(piece)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"Could not fetch this part of the video: {safe.friendly(e, 250)}") from e
    clip.update(src=str(piece), src_offset=round(want, 2), src_end=round(want + meta["duration"], 2))
    clip["end"] = min(clip["end"], clip["src_end"])
    job.setdefault("width", meta["width"])
    job.setdefault("height", meta["height"])


def _fetch_piece(job, clip, full_audio):
    """Long videos: download just this clip's stretch and pin down exactly where it starts."""
    d = Path(job["dir"])
    o = job["options"]
    try:
        want = max(0.0, clip["start"] - PAD)
        piece = media.download_section(job["source"]["url"], d / "clips", f"{clip['id']}.src", want,
                                       min(job["duration"], clip["end"] + PAD), *_dl_quality(o))
        wav = d / "clips" / f"{clip['id']}.wav"
        media.extract_audio(piece, wav)
        part = media.load_audio(wav)
        wav.unlink(missing_ok=True)
        meta = media.probe(piece)
        off = media.find_offset(full_audio, part, want)
        clip.update(src=str(piece), src_offset=round(off, 2), src_end=round(off + meta["duration"], 2))
        clip["start"], clip["end"] = max(clip["start"], clip["src_offset"]), min(clip["end"], clip["src_end"])
        job.setdefault("width", meta["width"])
        job.setdefault("height", meta["height"])
    except Exception as e:  # noqa: BLE001
        clip.update(status="error", error=f"Could not fetch this part of the video: {safe.friendly(e, 250)}")


BLOCK = 10 * 60         # long videos are transcribed and clipped one block at a time
PROGRESSIVE_FROM = 20 * 60


def _covers(words: list, start: float, end: float) -> bool:
    """Is a borrowed transcript good enough to find clips with? It has to reach the end of the part being clipped
    and have a normal amount of talking in it; otherwise our own model writes the transcript."""
    inside = [w for w in words if start <= w["s"] <= end]
    minutes = max(0.5, (end - start) / 60)
    return len(inside) >= 25 * minutes and inside[-1]["s"] >= start + 0.85 * (end - start)


def _facecam(job, path=None) -> list | None:
    """Where the webcam is in the source: once for the whole video, for every clip of it.

    Only a sure answer is used. A box that is a scoreboard drawn over the game would
    put a picture of a scoreboard in the corner of the clip. One frame is also shown to
    the AI, which tells a person from a game character better than any measurement can;
    what it says is measured again on the picture, so it cannot do any harm."""
    path = path or job.get("source_path")
    if not path or not Path(path).is_file():
        return None
    job["facecam_looked"] = True          # looked once, found or not: not looked for again on every re-make
    try:
        box = facecam.detect(path, ask=brain.look_for_facecam)
    except Exception:  # noqa: BLE001 - a missing facecam is not a failure
        return None
    if not box or box.get("conf") != "high":
        return None
    job["facecam"] = [box["x"], box["y"], box["w"], box["h"]]
    return job["facecam"]


def _face_for(job, clip, src):
    """A clip being made in a layout with a facecam, when its webcam is not known yet (it was made in another
    layout first, then changed): the video's webcam, looked for now if it never was."""
    if clip.get("layout") not in render.FACECAM_LAYOUTS or clip.get("facecam"):
        return
    if job.get("facecam"):
        clip["facecam"] = job["facecam"]
    elif job.get("kind") != "live" and not job.get("facecam_looked"):
        face = _facecam(job, src)
        if face:
            clip["facecam"] = face


def _game_of(job) -> str:
    """Which game this is: what the creator set, or what the title says. It decides the extra rules the AI
    reads and the tags every post carries."""
    game = job.get("game") or ""
    if not game and job.get("creator"):
        try:
            game = (creators.get(job["creator"]) or {}).get("game") or ""
        except Exception:  # noqa: BLE001
            game = ""
    if not game:
        game = games.detect(job["title"], job["source"].get("name"))[0] or ""
    if game and job.get("game") != game:
        job["game"] = game
    return game


# ---------------------------------------------------------------- one short from a clip, or just the download
SHORT_MAX = 180          # the longest video that is made into one short whole: a short is never longer


def _short_span(o, duration) -> tuple:
    """The part of the video that becomes the short: all of it, or the part chosen under Options."""
    start = float(o.get("range_start") or 0)
    end = min(duration, float(o["range_end"])) if o.get("range_end") else duration
    if end - start < 3:
        raise RuntimeError("That video is too short to make a short from (under 3 seconds).")
    if end - start > SHORT_MAX:
        m, s = divmod(int(end - start), 60)
        raise RuntimeError(f"\"One short\" is for clips up to 3 minutes, and this one is {m}:{s:02d}. Choose a part of it "
                           "under Options (From and To), or choose \"Find the best moments\" instead.")
    return start, end


def _keep_original(job, path: Path) -> Path:
    """The video exactly as it came, saved as clips/original.mp4, ready to download. The picture and sound are
    copied, never encoded again, so nothing is lost."""
    out = Path(job["dir"]) / "clips" / "original.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        media.run(["ffmpeg", "-y", "-v", "error", "-i", str(path), "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
                   "-movflags", "+faststart", str(out)])
    except Exception:  # noqa: BLE001
        out.unlink(missing_ok=True)
        if path.suffix.lower() != ".mp4":
            raise RuntimeError("This video couldn't be saved as an mp4 file.")
        shutil.copyfile(path, out)                   # already an mp4: kept byte for byte
    return out


def _hook_from_title(title: str) -> str:
    """A heading from the clip's own title, for when the AI wrote none. Twitch clip titles are usually short and
    to the point ("GTA 6 robbery"), which is just what a heading is."""
    words = brain._text(title or "", 60).split()
    return roman.to_roman(" ".join(words[:6])).upper()


def _run_short(job):
    """A video that already is a clip, such as a Twitch clip: nothing is picked out of it. With "download" it is
    fetched and kept as it is. With "short" it is also made into one vertical short from start to end, with the
    layout and captions chosen, and the untouched clip is kept beside it."""
    d = Path(job["dir"])
    o = job["options"]
    src = job["source"]
    just = o.get("mode") == "download"
    t0 = time.time()
    job.pop("resume", None)               # cut short by a restart: a clip is quick, so it is simply made again
    _set(job, status="running", stage="Getting the video", progress=0.03, error=None, clips=[], ai={})
    usage.set_context(job["creator"], job["title"] or src.get("name"))
    if src["type"] == "url":
        meta = media.info(src["url"])
        if meta["kind"] != "video":
            raise RuntimeError("That link is a channel or playlist, not a single video. Paste the link of one clip.")
        if meta["is_live"]:
            raise RuntimeError("This link is a live stream, so it would never finish downloading. Open the creator, "
                               "put this link under Setup, and press Start recording instead.")
        _set(job, title=meta["title"], uploader=meta["uploader"], duration=meta["duration"], replays=meta.get("replays") or None)
        if not just and meta["duration"] > 0:
            _short_span(o, meta["duration"])              # too long: said now, before anything is downloaded
        if not job.get("thumb") and media.save_thumb(d, url=src["url"]):
            _set(job, thumb=True)
        usage.set_context(job["creator"], meta["title"])
        _set(job, stage="Downloading the clip", progress=0.08)
        # The best the clip has: kept as it is, and a sharp facecam once it is blown up to the full width.
        got = media.download(src["url"], d, 2160 if just or o.get("hq") else max(1080, int(o["quality"])),
                             best=bool(o.get("hq")))
        path = _keep_original(job, got)
        if got != path:
            got.unlink(missing_ok=True)
    else:
        path = Path(src["path"])
        if just:                                          # an uploaded file kept as it is: saved as mp4 to download
            kept = _keep_original(job, path)
            if kept != path:
                path.unlink(missing_ok=True)
            path = kept
    info = media.probe(path)
    _set(job, source_path=str(path), width=info["width"], height=info["height"], duration=info["duration"],
         original=path.name == "original.mp4", progress=0.2)
    if not job.get("thumb") and media.save_thumb(d, video=path):
        _set(job, thumb=True)
    if just:
        return _short_done(job, t0, [])
    start, end = _short_span(o, info["duration"])
    if not transcribe.model_ready() and not transcribe.REMOTE:
        from . import fetch_model
        _set(job, stage="Getting the speech model (one time, about 480 MB)")
        fetch_model.ensure()
    # The words are written even with captions off: they are what the heading and title are written from.
    _set(job, stage="Writing the captions", progress=0.25)
    wav = d / "audio.wav"
    media.extract_audio(path, wav)
    audio = media.load_audio(wav)
    wav.unlink(missing_ok=True)
    a0, b0 = int(start * 16000), min(len(audio), int(end * 16000))

    def heard_so_far(p):
        if 0.25 + 0.35 * p - job["progress"] > 0.04:
            _set(job, progress=0.25 + 0.35 * p)
    heard = transcribe.transcribe(audio[a0:b0], heard_so_far)
    words = [dict(w, s=round(w["s"] + start, 2), e=round(w["e"] + start, 2)) for w in heard]
    del audio
    (d / "words.json").write_text(json.dumps(words), encoding="utf-8")
    _set(job, stage="Writing the heading and title", progress=0.62, word_count=len(words))
    game = _game_of(job)
    c = brain.describe(" ".join(w["w"] for w in words), job["title"], job["uploader"], game=game)
    if not c.get("hook") and src["type"] == "url":
        c["hook"] = _hook_from_title(job["title"])
    c["hashtags"] = brain.finish_tags(c, game, job.get("uploader") or "", src.get("url") or "")
    clip = dict(c, id="clip01", start=round(start, 2), end=round(end, 2), title=c.get("title") or job["title"],
                reason="The whole clip, made into a short.", style=o["style"], layout=o["layout"],
                captions=o.get("captions", True), status="queued", version=0, **effects_of(o))
    if o["layout"] in render.FACECAM_LAYOUTS:
        _set(job, stage="Finding the facecam", progress=0.7)
        face = _facecam(job)
        if face:
            clip["facecam"] = face
    job["clips"] = [clip]
    _set(job, stage="Making the short", progress=0.8)
    render_one(job, clip, words)
    _short_done(job, t0, job["clips"])


def _short_done(job, t0, clips):
    just = not clips
    _set(job, status="done", stage="Downloaded" if just else "Done", progress=1.0, took=round(time.time() - t0))
    name = job.get("title") or job["source"].get("name") or "your clip"
    try:
        from . import notices
        notices.add(job.get("user"), "clips", "Your clip is downloaded" if just else "Your short is ready", name,
                    f"/app/creators/{job['creator']}" if job.get("creator") else "/app/videos")
    except Exception:  # noqa: BLE001
        pass
    creators.log(job["creator"], f"{'Clip downloaded' if just else 'Short made'} in {round(time.time() - t0)}s: {name}")


def _run_job(job):
    import math
    from concurrent.futures import ThreadPoolExecutor
    if job["options"].get("mode") in ("short", "download"):
        return _run_short(job)
    d = Path(job["dir"])
    o = job["options"]
    src = job["source"]
    game = _game_of(job)
    t0 = time.time()
    notes = []
    face = False       # where the webcam is in the source, found once; False means not looked for yet
    usage.set_context(job["creator"], job["title"] or src.get("name"))
    resuming = bool(job.pop("resume", False)) and (d / "words.json").is_file()
    if resuming:   # after a restart: keep the transcript parts, clips and AI answers already made, and carry on
        _set(job, status="running", stage="Picking up where it stopped", error=None)
    else:
        _set(job, status="running", stage="Getting the audio", progress=0.03, error=None, clips=[], ai={}, done_blocks=0)
    if not transcribe.model_ready() and not transcribe.REMOTE:
        from . import fetch_model
        _set(job, stage="Getting the speech model (one time, about 480 MB)")
        fetch_model.ensure()
        _set(job, stage="Getting the audio")
    fetch = ThreadPoolExecutor(1)
    video = None
    if src["type"] == "url":
        meta = media.info(src["url"])
        if meta["kind"] != "video":
            raise RuntimeError("That link is a channel or playlist, not a single video. Paste the link of one video.")
        if ((o["range_end"] or meta["duration"]) - (o["range_start"] or 0)) > config.MAX_VIDEO_HOURS * 3600:
            raise RuntimeError(f"That is longer than {config.MAX_VIDEO_HOURS:g} hours. Choose a shorter part of it under Options.")
        if meta["is_live"]:
            raise RuntimeError("This link is a live stream, so it would never finish downloading. Open the creator, "
                               "put this link under Setup, and press Start recording instead.")
        # new: YouTube's "Most replayed" graph, where the video has one, to help find the best moments
        _set(job, title=meta["title"], uploader=meta["uploader"], duration=meta["duration"], replays=meta.get("replays") or None)
        if not job.get("thumb") and media.save_thumb(d, url=src["url"]):
            _set(job, thumb=True)
        usage.set_context(job["creator"], meta["title"])
        span = (o["range_end"] or meta["duration"]) - (o["range_start"] or 0)
        pieces = span > LONG_VIDEO or meta["duration"] <= 0
        if not pieces:  # shorter video: fetch all of it in the background while the audio is worked on
            video = fetch.submit(media.download, src["url"], d, *_dl_quality(o))
        audio_file = media.download_audio(src["url"], d, lambda p: _set(job, progress=0.03 + 0.1 * p))
    else:
        pieces, audio_file = False, Path(src["path"])
        info = media.probe(audio_file)
        if info["duration"] > config.MAX_VIDEO_HOURS * 3600:
            raise RuntimeError(f"That video is longer than {config.MAX_VIDEO_HOURS:g} hours, which is the limit.")
        _set(job, source_path=str(audio_file), width=info["width"], height=info["height"], duration=info["duration"])
        if not job.get("thumb") and media.save_thumb(d, video=audio_file):
            _set(job, thumb=True)
    wav = d / "audio.wav"
    media.extract_audio(audio_file, wav)
    audio = media.load_audio(wav)
    wav.unlink(missing_ok=True)
    if src["type"] == "url":
        audio_file.unlink(missing_ok=True)
    if not job["duration"]:
        job["duration"] = len(audio) / 16000
    lo = int((o["range_start"] or 0) * 16000)
    hi = min(len(audio), int(o["range_end"] * 16000)) if o["range_end"] else len(audio)
    span = (hi - lo) / 16000
    db = media.loudness_per_second(audio[lo:hi])

    vlock, vstate = threading.Lock(), {}

    def whole_video():
        """Wait for the background download once; retry it, or give up and use pieces."""
        with vlock:
            if "path" not in vstate:
                path = None
                try:
                    path = video.result()
                except Exception as e:  # noqa: BLE001 - sites sometimes refuse a download
                    notes.append(f"Video download refused once ({str(e)[-80:]}), retrying")
                    try:
                        path = media.download(src["url"], d, *_dl_quality(o))
                    except Exception as e2:  # noqa: BLE001
                        notes.append(f"Whole-video download failed ({str(e2)[-80:]}), fetching clip parts instead")
                if path:
                    info = media.probe(path)
                    job.update(source_path=str(path), width=info["width"], height=info["height"])
                vstate["path"] = path
            return vstate["path"]

    exact = {}      # clip id -> (from, to, words): our own model's words for just that clip

    began = {}      # clip id -> when work on it started

    def make(clip, words_now):
        began[clip["id"]] = time.time()
        if src["type"] == "url" and (pieces or not whole_video()):
            _fetch_piece(job, clip, audio)
        if clip["status"] != "error" and clip.get("captions", True) and yt and yt[1].lower().startswith("en"):
            # The clip was found with YouTube's transcript. What is shown on screen comes from our own model,
            # run on just this clip: full punctuation, nothing blanked out, timings to the word.
            a0, b0 = max(lo, int((clip["start"] - 1.5) * 16000)), min(hi, int((clip["end"] + 1.5) * 16000))
            try:
                tw = [dict(w, s=round(w["s"] + a0 / 16000, 2), e=round(w["e"] + a0 / 16000, 2)) for w in transcribe.transcribe(audio[a0:b0])]
            except Exception:  # noqa: BLE001 - the clip is still made, with YouTube's words
                tw = []
            if len(tw) >= 3:
                exact[clip["id"]] = (a0 / 16000, b0 / 16000, tw)
                words_now = tw
        if clip["status"] != "error":
            render_one(job, clip, words_now)

    cpus = os.cpu_count() or 4
    renders = ThreadPoolExecutor(2 if cpus < 8 else min(6, cpus // 6))  # more clips made at once on a bigger machine
    futures = []
    step = BLOCK * 16000 if span > PROGRESSIVE_FROM else hi - lo
    blocks = [(x, min(hi, x + step)) for x in range(lo, hi, step)] or [(lo, hi)]
    words, tokens, model = [], 0, None
    done_blocks = 0
    yt = None
    if src["type"] == "url" and config.YT_TRANSCRIPT and media.is_youtube(src["url"]):
        try:
            yt = media.youtube_words(src["url"])
        except Exception:  # noqa: BLE001 - no transcript to borrow: ours is written as usual
            yt = None
        if yt and not _covers(yt[0], lo / 16000, hi / 16000):
            yt = None
        job["transcript_from"] = "youtube" if yt else "own"
        job["lang"] = yt[1] if yt else ""          # the language spoken, when YouTube says (decides the captions)
    if resuming:
        try:
            words = json.loads((d / "words.json").read_text(encoding="utf-8"))
        except ValueError:
            words = []
        done_blocks = min(int(job.get("done_blocks", 0)), len(blocks)) if words else 0
        tokens, model = int((job.get("ai") or {}).get("tokens", 0)), (job.get("ai") or {}).get("model")
        if done_blocks < len(blocks):     # words past the last finished part are transcribed again
            cut = blocks[done_blocks][0] / 16000
            words = [w for w in words if w["s"] < cut]
        for c in job["clips"]:            # clips found before the restart that were not finished yet
            if c.get("status") not in ("done", "error"):
                c["status"] = "queued"
                futures.append((renders.submit(ctx.bind(make), c, list(words)), c))
        save(job)
    # The transcript of the next part is written while the AI is still reading this one (the AI is a wait on the
    # network, the transcript is work on this machine), so neither waits for the other.
    ahead = ThreadPoolExecutor(2, thread_name_prefix="ahead")
    heard, now_on = {}, [done_blocks]

    def hear(i):
        if i < len(blocks) and i >= done_blocks and i not in heard:
            a_, b_ = blocks[i]
            last = [0.0]

            def tp(p, i=i, a_=a_, b_=b_):
                if now_on[0] == i and p - last[0] > 0.05:      # only the part being shown moves the bar
                    last[0] = p
                    _set(job, progress=max(job["progress"], 0.14 + 0.78 * ((a_ - lo) + p * (b_ - a_)) / max(1, hi - lo)))
            heard[i] = ahead.submit(ctx.bind(transcribe.transcribe), audio[a_:b_], tp)

    # The ad breaks and static screens of the whole video, found once. It reads the video end to end,
    # so it is done here rather than for each clip, and only when asked for.
    statics = quality.static_ranges(job.get("source_path") or "") if config.SKIP_STATIC else []
    for bi, (a, b) in enumerate(blocks):
        if bi < done_blocks:
            continue                      # transcribed and checked by the AI before the restart
        shift = a / 16000
        where = f" (minute {round((a - lo) / 16000 / 60)} of {round(span / 60)})" if len(blocks) > 1 else ""
        if yt:
            _set(job, stage="Reading the transcript" + where)
            bw = [dict(w, s=round(w["s"] - shift, 2), e=round(w["e"] - shift, 2)) for w in yt[0] if a / 16000 <= w["s"] < b / 16000]
        else:
            _set(job, stage="Writing the transcript" + where)
            now_on[0] = bi
            hear(bi)
            hear(bi + 1)
            bw = heard.pop(bi).result()
        _set(job, progress=max(job["progress"], 0.14 + 0.78 * (b - lo) / max(1, hi - lo)))
        words += [dict(w, s=round(w["s"] + shift, 2), e=round(w["e"] + shift, 2)) for w in bw]
        (d / "words.json").write_text(json.dumps(words), encoding="utf-8")
        _set(job, stage="Finding the best moments" + where, word_count=len(words))
        left = int(o["max_clips"]) - len(job["clips"])
        if left <= 0 or len(bw) < 8:
            job["done_blocks"] = bi + 1
            save(job)
            continue
        quota = max(1, math.ceil(left / (len(blocks) - bi)))
        s0 = int((a - lo) / 16000)
        here = [[x - shift, y - shift, v] for x, y, v in job.get("replays") or () if y > shift and x < b / 16000]
        found, ai = brain.find_clips(bw, db[s0: s0 + int((b - a) / 16000) + 1], (b - a) / 16000, job["title"],
                                     job["uploader"], quota, int(o["min_len"]), int(o["max_len"]), notes.append, game=game,
                                     replays=here)
        tokens += ai.get("tokens", 0)
        model = ai.get("model") or model
        if ai.get("note"):
            notes.append(ai["note"])
        if found and statics:
            # A commercial or a "be right back" slate is not a clip. Any clip that sits mostly inside one
            # is dropped.
            keep = []
            for c in found:
                a_s, b_s = c["start"] + shift, c["end"] + shift
                inside = quality.static_overlap(a_s, b_s, statics)
                if inside > 0.5 * max(1.0, b_s - a_s):
                    notes.append(f"A clip from {round(a_s)}s was left out: it sat in an ad break or a static screen.")
                else:
                    keep.append(c)
            found = keep
        for c in found:
            c.update(id=f"clip{len(job['clips']) + 1:02d}", start=round(c["start"] + shift, 2),
                     end=round(c["end"] + shift, 2), style=o["style"], layout=o["layout"],
                     captions=o.get("captions", True), status="queued", version=0, **effects_of(o))
            c["hashtags"] = brain.finish_tags(c, game, job.get("uploader") or "", src.get("url") or "")
            # Only the layouts with a facecam use a webcam, so it is only looked for then, and only once: a
            # stream with no webcam is not looked for again on every clip of it.
            if o["layout"] in render.FACECAM_LAYOUTS and face is False:
                face = _facecam(job)
            if face:
                c["facecam"] = face
            job["clips"].append(c)
            futures.append((renders.submit(ctx.bind(make), c, list(words)), c))
        job["ai"] = {"model": model, "tokens": tokens, "note": "", "log": notes[-5:]}
        job["done_blocks"] = bi + 1       # a restart from here on carries on with the next part
        save(job)
    if futures:
        _set(job, stage="Finishing the clips", progress=max(job["progress"], 0.92))
    _wait_for_clips(job, futures, began, renders._max_workers)
    if exact:           # keep our own words for the clips in the saved transcript, so editing a clip later uses them
        for a_s, b_s, tw in exact.values():
            words = [w for w in words if not a_s <= w["s"] < b_s] + tw
        words.sort(key=lambda w: w["s"])
        (d / "words.json").write_text(json.dumps(words), encoding="utf-8")
    renders.shutdown(wait=False)
    ahead.shutdown(wait=False)
    fetch.shutdown(wait=False)
    del audio
    clips = job["clips"]
    job["ai"] = {"model": model, "tokens": tokens, "log": notes[-5:],
                 "note": "The AI was unavailable, so clips were picked by loudness only." if clips and not model else ""}
    stage = "Done" if clips else "Done, but nothing clip-worthy was found"
    _set(job, status="done", stage=stage, progress=1.0, took=round(time.time() - t0))
    try:
        from . import notices
        name = job.get("title") or job["source"].get("name") or "your video"
        notices.add(job.get("user"), "clips", f"{len(clips)} clip{'s' if len(clips) != 1 else ''} ready" if clips else "Nothing clip-worthy found",
                    name, f"/app/creators/{job['creator']}" if job.get("creator") else "/app/videos")
    except Exception:  # noqa: BLE001
        pass
    creators.log(job["creator"], f"Video finished with {len(clips)} clips in {round(time.time() - t0)}s: {job['title']}")


def _worker(quick_only=False):
    while True:
        kind, a, cid = _q.get(quick_only)
        if kind == "fn":
            try:
                a()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            continue
        job = _jobs.get(a)
        if not job:
            if kind == "job":
                _q.done()
            continue
        token = ctx._uid.set(job["user"])  # everything this job does runs as its owner
        try:
            if kind == "job":
                _run_job(job)
            else:
                clip = next(c for c in job["clips"] if c["id"] == cid)
                words = []
                if clip.get("captions", True) or clip.get("cut_silence"):
                    words = json.loads((Path(job["dir"]) / "words.json").read_text(encoding="utf-8"))
                render_one(job, clip, words)
        except Exception as e:  # noqa: BLE001
            (Path(job["dir"]) / "error.log").write_text(traceback.format_exc(), encoding="utf-8")
            if kind == "job":
                for c in job["clips"]:
                    if c.get("status") in ("queued", "rendering"):
                        c.update(status="error", error="The video stopped before this clip was made.")
                _set(job, status="error", error=safe.friendly(e), stage="Stopped")
                creators.log(job["creator"], f"Video failed: {safe.friendly(e)[:200]}")
        finally:
            ctx._uid.reset(token)
            if kind == "job":
                _q.done()


def _pick_up_after_restart():
    """Videos and single clips that were being made when the server stopped: queued again, oldest first."""
    waiting = sorted((j for j in all_jobs() if j.get("status") == "queued" and j.get("resume")), key=lambda j: j["created"])
    for j in waiting:
        _q.put(("job", j["id"], None), user=j["user"])
    for j in all_jobs():
        for cid in j.pop("remake", []):
            _q.put(("clip", j["id"], cid))
        if j.get("status") == "done":
            save(j)


def start():
    load.start()
    load_all()
    _pick_up_after_restart()
    for _ in range(max(1, config.JOB_WORKERS)):
        threading.Thread(target=_worker, daemon=True).start()
    threading.Thread(target=_worker, args=(True,), daemon=True).start()   # re-making a single clip never waits behind whole videos
    threading.Thread(target=_live_worker, daemon=True).start()
