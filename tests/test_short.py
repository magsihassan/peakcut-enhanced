"""A Twitch clip (or any short video) made into one short, or just downloaded as it is.

A clip is already a clip: nothing is picked out of it. "One short" makes all of it vertical, with the facecam
on top, the game below and captions; "Just download" keeps it exactly as it came.

Runs against the code directly, with its own empty data folder. Nothing is downloaded and no AI is asked:
the link, the speech model and the AI are stood in for."""
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path
from unittest.mock import patch
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-short-"); os.environ["DATABASE_URL"] = ""
os.environ.update(PEAKCUT_AI_KEY="", PEAKCUT_AI_MODELS="")
sys.path.insert(0, ".")
from studio import brain, config, jobs, media, render, transcribe
fails = []
def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)

work = tempfile.mkdtemp(prefix="pc-short-work-")


def clip_file(name, seconds=6):
    """A gaming clip: a moving game (noise), a still webcam box in the top-left, and sound."""
    path = os.path.join(work, name)
    subprocess.run(["ffmpeg", "-y", "-v", "error",
                    "-f", "lavfi", "-i", "nullsrc=s=1280x720:r=25,noise=alls=24:allf=t",
                    "-f", "lavfi", "-i", "color=c=0xC08050:size=300x170:rate=25",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                    "-filter_complex", "[0:v][1:v]overlay=0:0[v]", "-map", "[v]", "-map", "2:a",
                    "-t", str(seconds), "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", path], check=True)
    return path


def size_of(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.strip()
    return tuple(int(x) for x in out.split(",")) if out else None


def new_job(source, **opts):
    d = Path(work) / "jobs" / os.urandom(4).hex()
    d.mkdir(parents=True)
    return {"id": d.name, "user": "test", "kind": "video", "creator": None, "dir": str(d), "created": 0,
            "source": source, "options": {**jobs.DEFAULTS, **jobs.clean_options(opts)}, "status": "queued",
            "stage": "", "progress": 0.0, "title": source.get("name", ""), "uploader": "", "duration": 0,
            "clips": [], "error": None, "ai": {}}


WORDS = [{"w": "no", "s": 0.4, "e": 0.7}, {"w": "way", "s": 0.7, "e": 1.0}, {"w": "he", "s": 1.2, "e": 1.4},
         {"w": "actually", "s": 1.4, "e": 1.9}, {"w": "did", "s": 1.9, "e": 2.1}, {"w": "it", "s": 2.1, "e": 2.4}]
DESCRIBED = {"score": 72, "category": "shock", "hook": "HE ACTUALLY DID IT", "title": "He actually did it",
             "description": "", "hashtags": ["gaming"], "highlight_words": ["did"], "reason": ""}
stand_ins = [patch.object(transcribe, "model_ready", return_value=True),
             patch.object(transcribe, "transcribe", side_effect=lambda audio, cb=None: [dict(w) for w in WORDS]),
             patch.object(brain, "describe", return_value=dict(DESCRIBED)),
             patch.object(brain, "english_captions", side_effect=lambda words, *a, **k: words),
             patch.object(brain, "look_for_facecam", return_value={"looked": False, "box": None})]
for s in stand_ins:
    s.start()

try:
    # ---- the options
    check("'what to make' is a known option, finding moments by default", jobs.DEFAULTS["mode"], "clips")
    check("'one short' is accepted", jobs.clean_options({"mode": "short"}), {"mode": "short"})
    check("'just download' is accepted", jobs.clean_options({"mode": "download"}), {"mode": "download"})
    try:
        jobs.clean_options({"mode": "everything"}); said = ""
    except ValueError as e:
        said = str(e)
    check("anything else is refused in plain words", "Choose what to make" in said, True)
    check("the stacked layout is offered", "stack" in render.LAYOUTS and "stack" in render.FACECAM_LAYOUTS, True)

    # ---- the stacked layout
    f = render._filter("stack", 1920, [0, 0, 300, 170])
    cam_h = render.stack_split([0, 0, 300, 170])
    check("the facecam band is between a third and half of the frame", 640 <= cam_h <= 860, True)
    check("the webcam is cut out of the source", "crop=300:170:0:0" in f, True)
    check("the webcam fills the top band, edge to edge", f"crop=1080:{cam_h}" in f, True)
    check("the game fills everything under it", f"crop=1080:{1920 - cam_h}" in f, True)
    check("the two are stacked, webcam on top", "[cam][game]vstack" in f, True)
    check("an upright webcam is not allowed to take over the frame", render.stack_split([0, 0, 200, 400]), 860)
    ass = render.build_ass(WORDS, 0, 3, "gta 6 robbery", "bounce", [], cam_h, 1400, "outline")
    check("the heading is big outlined letters, not a box", "StackHook" in ass and "GTA 6 ROBBERY" in ass and "\\p1" not in ass, True)
    check("the other layouts keep the boxed heading", "\\p1" in render.build_ass(WORDS, 0, 3, "hi", "bounce", [], 300, 1380), True)

    cam = clip_file("cam.mp4")

    # ---- a Twitch clip link, made into one short
    job = new_job({"type": "url", "url": "https://clips.twitch.tv/SomeClipName", "name": "link"}, mode="short", layout="stack")
    fetched = {}

    def fake_download(url, d, height=720, best=False):
        fetched["height"], fetched["best"] = height, best
        out = Path(d) / "source.mp4"
        shutil.copyfile(cam, out)
        return out
    with patch.object(media, "info", return_value={"title": "GTA 6 robbery", "uploader": "streamer", "duration": 6.0,
                                                    "is_live": False, "thumbnail": "", "kind": "video"}), \
         patch.object(media, "download", side_effect=fake_download), patch.object(media, "save_thumb", return_value=False):
        jobs._run_short(job)
    d = Path(job["dir"])
    c = (job["clips"] or [{}])[0]
    check("the job finishes", job["status"], "done")
    check("there is exactly one clip, the whole video", (len(job["clips"]), c.get("start"), c.get("end")), (1, 0.0, 6.0))
    check("the clip is fetched sharp enough for the facecam to be blown up", fetched.get("height", 0) >= 1080, True)
    check("the clip as it came is kept to download", (job.get("original"), (d / "clips" / "original.mp4").is_file()), (True, True))
    check("the download is not kept twice", (d / "source.mp4").exists(), False)
    check("the short is made", c.get("status"), "done")
    check("the short is vertical, 1080x1920", size_of(d / "clips" / "clip01.mp4"), (1080, 1920))
    check("the webcam was found and the stacked layout used", (c.get("layout"), bool(c.get("facecam"))), ("stack", True))
    check("the heading and title come from the AI", (c.get("hook"), c.get("title")), ("HE ACTUALLY DID IT", "He actually did it"))
    check("the words are kept, so the short can be re-made with captions",
          len(json.loads((d / "words.json").read_text(encoding="utf-8"))), len(WORDS))
    check("the captions are in the short", ",Cap,," in (d / "clips" / "clip01.ass").read_text(encoding="utf-8"), True)
    # a look at one frame: the webcam band on top is the still, warm box; the game below is grey noise
    frame = d / "frame.png"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "4", "-i", str(d / "clips" / "clip01.mp4"), "-frames:v", "1",
                    "-vf", "scale=108:192", "-f", "rawvideo", "-pix_fmt", "rgb24", str(frame.with_suffix(".rgb"))], check=True)
    raw = frame.with_suffix(".rgb").read_bytes()
    px = lambda x, y: raw[(y * 108 + x) * 3: (y * 108 + x) * 3 + 3]                 # noqa: E731
    top, bottom = px(10, 10), px(10, 160)
    check("the top of the short is the webcam", top[0] > top[2] + 40, True)            # warm: red well above blue
    check("the bottom of the short is the game", abs(bottom[0] - bottom[2]) < 40, True)  # grey noise

    # ---- the same clip, re-made in another layout and back: the webcam is found again for it
    c.pop("facecam", None)
    job.pop("facecam", None); job.pop("facecam_looked", None)
    jobs.render_one(job, c, WORDS)
    check("changing to the stacked layout later still finds the webcam", (c.get("status"), bool(c.get("facecam"))), ("done", True))

    # ---- just download
    job = new_job({"type": "url", "url": "https://www.twitch.tv/someone/clip/SomeClip-abc", "name": "link"}, mode="download")
    with patch.object(media, "info", return_value={"title": "Big play", "uploader": "s", "duration": 6.0,
                                                    "is_live": False, "thumbnail": "", "kind": "video"}), \
         patch.object(media, "download", side_effect=fake_download), patch.object(media, "save_thumb", return_value=False):
        jobs._run_short(job)
    d = Path(job["dir"])
    check("just download: done, and nothing is made from it", (job["status"], job["stage"], job["clips"]), ("done", "Downloaded", []))
    check("just download: the clip is there, the same size it came", size_of(d / "clips" / "original.mp4"), (1280, 720))
    check("just download: fetched at the best quality there is", fetched["height"], 2160)

    # ---- top quality: a short made from the sharpest download there is
    job = new_job({"type": "url", "url": "https://www.twitch.tv/someone/clip/SomeClip-abc", "name": "link"}, mode="short", hq=True)
    with patch.object(media, "info", return_value={"title": "Big play", "uploader": "s", "duration": 6.0,
                                                    "is_live": False, "thumbnail": "", "kind": "video"}),          patch.object(media, "download", side_effect=fake_download), patch.object(media, "save_thumb", return_value=False):
        jobs._run_short(job)
    check("top quality: the best download there is, up to 4K", (fetched["height"], fetched["best"]), (2160, True))
    check("...and the short is made in top quality", (job["clips"][0].get("status"), job["clips"][0].get("hq")), ("done", True))

    # ---- a long video is turned away before anything is downloaded
    fetched.clear()
    job = new_job({"type": "url", "url": "https://www.twitch.tv/videos/123456789", "name": "link"}, mode="short")
    with patch.object(media, "info", return_value={"title": "Whole stream", "uploader": "s", "duration": 4 * 3600.0,
                                                    "is_live": False, "thumbnail": "", "kind": "video"}), \
         patch.object(media, "download", side_effect=fake_download), patch.object(media, "save_thumb", return_value=False):
        try:
            jobs._run_short(job); said = ""
        except RuntimeError as e:
            said = str(e)
    check("a four-hour video is too long for one short, said plainly", "up to 3 minutes" in said, True)
    check("...and nothing was downloaded", fetched, {})

    # ---- an uploaded clip (a Twitch clip someone downloaded), made into one short
    up = Path(work) / "upload.mp4"
    shutil.copyfile(cam, up)
    job = new_job({"type": "file", "path": str(up), "name": "my twitch clip.mp4"}, mode="short", layout="stack", captions=False)
    jobs._run_short(job)
    d = Path(job["dir"])
    c = (job["clips"] or [{}])[0]
    check("an uploaded clip is made into one short", (job["status"], c.get("status"), c.get("layout")), ("done", "done", "stack"))
    check("...vertical", size_of(d / "clips" / "clip01.mp4"), (1080, 1920))
    check("...with captions off, as asked", ",Cap,," in (d / "clips" / "clip01.ass").read_text(encoding="utf-8"), False)
    check("...and the person's own file is not copied again", job.get("original"), False)

    # ---- a video with no webcam: the stacked layout keeps the whole picture instead
    plain = os.path.join(work, "plain.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "nullsrc=s=1280x720:r=25,noise=alls=24:allf=t",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=5", "-map", "0:v", "-map", "1:a", "-t", "5",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", plain], check=True)
    job = new_job({"type": "file", "path": plain, "name": "no cam.mp4"}, mode="short", layout="stack")
    jobs._run_short(job)
    c = (job["clips"] or [{}])[0]
    d = Path(job["dir"])
    check("no webcam: the short is still made", c.get("status"), "done")
    check("...with the whole picture (the boxed heading of the full-frame layout)",
          "\\p1" in (d / "clips" / "clip01.ass").read_text(encoding="utf-8"), True)
    check("...the layout that was asked for is kept, and the clip says the webcam wasn't found",
          (c.get("layout"), c.get("no_cam")), ("stack", True))

    # ---- marking the webcam by hand, on a frame of the video
    frame = jobs.frame_for(job, c)
    check("a frame of the video is there to mark the webcam on", (frame.is_file(), frame.suffix), (True, ".jpg"))
    jobs._jobs[job["id"]] = job
    for bad in ([0.1, 0.1], [0.1, 0.1, 0.01, 0.01], ["x", 0, 1, 1], [float("nan"), 0, 0.3, 0.3]):
        try:
            jobs.request_render(job["id"], "clip01", {"facecam_box": bad}); said = ""
        except ValueError as e:
            said = str(e)
        check(f"a box that isn't a webcam box is refused: {bad}", bool(said), True)
    jobs.request_render(job["id"], "clip01", {"facecam_box": [0.0, 0.0, 0.25, 0.25], "layout": "stack"})
    check("the box drawn is turned into pixels of the video", c.get("facecam"), [0, 0, 320, 180])
    check("...and kept for the video's other clips", job.get("facecam"), [0, 0, 320, 180])
    jobs.render_one(job, c, WORDS)
    check("re-made with the webcam marked: stacked, and no warning any more",
          (c.get("status"), c.get("layout"), c.get("no_cam")), ("done", "stack", None))
    check("...the heading is the stacked one", "StackHook" in (d / "clips" / "clip01.ass").read_text(encoding="utf-8"), True)
    jobs._jobs.pop(job["id"], None)

    # ---- hashtags: specific ones first, the game, the streamer, the kind of moment, then the niche
    tags = brain.finish_tags({"hashtags": ["GTA6Robbery", "fyp", "viral", "JewelryStore", "GTA6", "Heist"], "category": "funny"},
                             "GTA VI", "summit1g", "https://www.twitch.tv/summit1g/clip/X")
    check("the clip's own tag leads, then the game, then the streamer", tags[:3], ["GTA6Robbery", "GTA6", "summit1g"])
    check("empty tags like fyp and viral are dropped", {"fyp", "viral"} & {t.lower() for t in tags}, set())
    check("the kind of moment and the niche are added", {"FunnyMoments", "TwitchClips", "Gaming"} <= set(tags), True)
    check("a tag the AI and the game share is there once", [t.lower() for t in tags].count("gta6"), 1)
    check("a bunch, but never a pile", 8 <= len(tags) <= brain.MAX_TAGS, True)
    check("a video with no game and no stream gets no gaming tags",
          "Gaming" in brain.finish_tags({"hashtags": ["Podcast"], "category": "take"}, None, "", "https://youtu.be/x"), False)
    from studio import posting, account
    many = {"description": "Watch this.", "hashtags": [f"Tag{i}" for i in range(12)]}
    check("Instagram gets the first five", posting._caption(many, {}, "instagram").count("#"), 5)
    check("TikTok the first eight", posting._caption(many, {}, "tiktok").count("#"), 8)
    check("YouTube all twelve", posting._caption(many, {}, "youtube").count("#"), 12)
    job_t = new_job({"type": "file", "path": "", "name": "x"})
    job_t["clips"] = [{"id": "clip01", "start": 0, "end": 5, "layout": "blur", "style": "bounce", "hashtags": []}]
    jobs._jobs[job_t["id"]] = job_t
    jobs.request_render(job_t["id"], "clip01", {"hashtags": "#One, #two  three #One #b@d!"})
    check("hashtags typed in the editor are cleaned up", job_t["clips"][0]["hashtags"], ["One", "two", "three", "bd"])
    jobs._jobs.pop(job_t["id"], None)

    # ---- a downloaded clip is named after its title
    check("a clip downloads under its title", account.file_name({"title": "He actually did it!"}, "clip01"), "He actually did it")
    check("no title: its heading", account.file_name({"title": "", "hook": "NO WAY"}, "clip01"), "NO WAY")
    check("nothing at all: its number", account.file_name({}, "clip01"), "clip01")

    # ---- finding moments is untouched: a video in that mode never takes this path
    check("finding moments still goes the usual way", jobs.clean_options({}).get("mode", "clips"), "clips")
finally:
    for s in stand_ins:
        s.stop()
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
