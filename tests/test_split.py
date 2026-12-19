"""IRL on top, gameplay below: a gameplay video plays under the clip, and the clip on top can be framed by hand
(moved, zoomed in, zoomed out).

Runs against the code directly, with its own empty data folder. Nothing is downloaded and no AI is asked."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-split-"); os.environ["DATABASE_URL"] = ""
os.environ.update(PEAKCUT_AI_KEY="", PEAKCUT_AI_MODELS="")
sys.path.insert(0, ".")
from PIL import Image
from studio import gameplay, jobs, render
fails = []
def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)

work = Path(tempfile.mkdtemp(prefix="pc-split-work-"))
UID = "u_splittest"


def video(name, src, seconds, size="1280x720", tone=440):
    path = work / name
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"{src}=s={size}:r=25:d={seconds}",
                    "-f", "lavfi", "-i", f"sine=f={tone}:d={seconds}", "-t", str(seconds), "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)
    return path


def length_of(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout.strip()
    return float(out or 0)


def frame_at(path, t):
    png = work / "f.png"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1", str(png)], check=True)
    return Image.open(png).convert("RGB")


try:
    # ---- the frame on top
    check("the layout can be picked", "split" in render.LAYOUTS)
    k = 1920 * render.SPLIT_TOP / (render.W * 1080)
    f = render.split_frame(None, 1920, 1080)
    check("with no frame given, it fills the band from the middle", f, [round((1 - 1 / k) / 2, 4), 0.0, round(1 / k, 4), 1.0])
    check("a frame always has the band's shape", round(f[3] / f[2], 3), round(k, 3))
    check("zoomed in, it stays inside the picture", render.split_frame([0.95, 0.95, 0.2, 0], 1920, 1080)[:2],
          lambda xy: xy[0] <= 0.8 and xy[1] <= 1 - 0.2 * k + 1e-4)
    check("it can't zoom in closer than the closest zoom", render.split_frame([0, 0, 0.01, 0], 1920, 1080)[2], render.SPLIT_ZOOM_MIN)
    out = render.split_frame([0.3, 0.2, 5, 0], 1920, 1080)
    check("zoomed all the way out, the whole picture is in it", (out[0], out[2], out[1] <= 0, out[1] + out[3] >= 1), (0.0, 1.0, True, True))
    tall = render.split_frame(None, 1080, 1920)
    check("a vertical video fills the band across its width", (tall[0], tall[2]), (0.0, 1.0))
    check("...and can zoom out to show all of it", render.split_frame([0, 0, 9, 0], 1080, 1920)[3], lambda h: h >= 1)
    check("a vertical video keeps this layout (it isn't turned into a plain crop)", render.geometry(1080, 1920, "split")[0], "split")
    g = render._layout_filter("split", 1920, frame=f)
    check("the gameplay video fills the bottom", "[1:v]" in g and "vstack" in g and f"crop={render.W}:{render.H - render.SPLIT_TOP}" in g)
    check("framed inside the picture: a plain crop, no blur", "boxblur" not in g)
    check("zoomed out: the empty edges are filled with blur", "boxblur" in render._layout_filter("split", 1920, frame=out))
    check("a punch-in on a big moment zooms the clip on top, not the gameplay",
          "zoompan" in render._filter("split", 1920, zoom=[2.0], frame=f).split("[cam]")[0])

    # ---- the gameplay videos
    game = video("Subway run.mp4", "smptehdbars", 5.5, tone=900)
    junk = work / "notes.mp4"
    junk.write_bytes(b"not a video at all")
    try:
        gameplay.add(UID, junk, "notes.mp4"); said = ""
    except ValueError as e:
        said = str(e)
    check("a file that isn't a video is refused", "no video" in said)
    try:
        gameplay.add(UID, junk, "notes.txt"); said = ""
    except ValueError as e:
        said = str(e)
    check("...and so is a file of another kind", "video file" in said)
    copy = work / "copy.mp4"
    shutil.copyfile(game, copy)
    name1 = gameplay.add(UID, copy, "Subway run.mp4")
    shutil.copyfile(game, copy)
    name2 = gameplay.add(UID, copy, "Subway run.mp4")
    check("a gameplay video is kept under its own name", name1, "Subway run.mp4")
    check("...a second one with the same name gets a new name", name2, "Subway run 2.mp4")
    check("...and both are listed", [v["name"] for v in gameplay.videos(UID)], ["Subway run 2.mp4", "Subway run.mp4"])
    check("a name reaching outside the folder is refused", gameplay.file(UID, "../Subway run.mp4"), None)
    check("the one picked for a clip is used", gameplay.pick(UID, name2, "clip01").name, name2)
    picked = gameplay.pick(UID, "", "clip01")
    check("with none picked, the clip chooses one, and always the same one",
          [gameplay.pick(UID, "", "clip01") for _ in range(3)], [picked] * 3)
    check("a picked video that was removed falls back to choosing one", gameplay.pick(UID, "gone.mp4", "clip01"), picked)
    check("where in it a clip starts is always the same", gameplay.start_at(picked, 2, "c"), gameplay.start_at(picked, 2, "c"))
    check("...and a gameplay video shorter than the clip plays from the top", gameplay.start_at(picked, 10, "c"), 0.0)
    check("someone else has none of these", gameplay.videos("u_someoneelse"), [])

    # ---- a real clip: the IRL video on top, the gameplay below, only the clip's own sound
    irl = video("irl.mp4", "testsrc2", 8, tone=440)
    words = [{"w": "watch", "s": 0.4, "e": 0.9}, {"w": "this", "s": 0.9, "e": 1.4}, {"w": "funny", "s": 1.4, "e": 2.0}]
    clip = {"start": 0, "end": 7, "hook": "No way \U0001F602", "layout": "split", "frame": [0.6, 0.1, 0.25, 0],
            "emoji": True, "impact": True, "sfx": True}
    o = render.render_clip(irl, work / "out", "s1", clip, words, 1280, 720, background=(gameplay.file(UID, name1), 0.5))
    made = work / "out" / "s1.mp4"
    check("the clip is made in this layout", o["layout"], "split")
    check("...its full length, though the gameplay video is shorter (it starts again)", round(length_of(made)), 7)
    import numpy as np
    band = (0, render.SPLIT_TOP + 150, render.W, render.SPLIT_TOP + 400)          # clear of the heading and captions
    got = np.asarray(frame_at(made, 3).crop(band), dtype=float)
    # the gameplay picture as it should sit there: filling the bottom half, cut to fit from the middle
    gh = render.H - render.SPLIT_TOP
    want = frame_at(gameplay.file(UID, name1), 1).resize((round(1280 * gh / 720), gh), Image.BICUBIC)
    left = (want.width - render.W) // 2
    want = np.asarray(want.crop((left, band[1] - render.SPLIT_TOP, left + render.W, band[3] - render.SPLIT_TOP)), dtype=float)
    check("the gameplay fills the bottom half", float(np.abs(got - want).mean()), lambda d: d < 12)
    streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(made)],
                             capture_output=True, text=True).stdout.split()
    check("one picture and one sound: the gameplay's sound isn't in it", sorted(streams), ["audio", "video"])
    tone = subprocess.run(["ffmpeg", "-v", "error", "-i", str(made), "-t", "3", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                          capture_output=True).stdout
    a = np.frombuffer(tone, dtype=np.int16).astype(float)
    spec = np.abs(np.fft.rfft(a[: 8000 * 2]))
    hz = np.fft.rfftfreq(len(a[: 8000 * 2]), 1 / 8000)
    check("...the sound is the clip's own", hz[int(np.argmax(spec[hz > 100])) + int((hz <= 100).sum())], lambda f: abs(f - 440) < 15)
    o2 = render.render_clip(irl, work / "out", "s2", dict(clip, frame=[0, 0, 9, 0], emoji=False, impact=False, sfx=False),
                            words, 1280, 720, background=(gameplay.file(UID, name1), 0.0), draft=True)
    check("zoomed all the way out, a quick preview of it is made", (work / "out" / "s2.mp4").is_file() and o2["layout"] == "split")
    # zoomed out (blurred edges) with a part cut out of the middle: the two steps used to share a name and fail
    o4 = render.render_clip(irl, work / "out", "s4", dict(clip, frame=[0.1159, -0.1132, 0.735, 1.1615], skip=[[2.0, 4.0]],
                            emoji=False, impact=False, sfx=False, loop=True), words, 1280, 720,
                            background=(gameplay.file(UID, name1), 0.0))
    check("zoomed out with a part cut out, the clip is made, that much shorter", (o4["layout"], round(length_of(work / "out" / "s4.mp4"))),
          ("split", 5))
    o3 = render.render_clip(irl, work / "out", "s3", dict(clip, emoji=False, impact=False, sfx=False), words, 1280, 720)
    check("with no gameplay video, the clip is made with the whole picture", o3["layout"], "blur")

    # ---- the editor: the frame and the gameplay video are saved with the clip
    job = {"id": "j1", "user": UID, "width": 1280, "height": 720, "clips": [], "source": {}}
    base = {"id": "clip01", "start": 0, "end": 6, "layout": "split"}
    new = jobs._changed(job, base, {"frame_box": [0.2, 0.1, 0.3, 0.3], "bg": name2})
    check("a frame set by hand is kept, in the band's shape", new["frame"], render.split_frame([0.2, 0.1, 0.3], 1280, 720))
    check("...and so is the gameplay video picked", new["bg"], name2)
    check("'any of mine' is kept as no choice", jobs._changed(job, base, {"bg": ""})["bg"], "")
    for bad, why in (({"bg": "missing.mp4"}, "isn't there"), ({"frame_box": [0, 0, "x", 1]}, "isn't valid"),
                     ({"frame_box": [0, 0, float("nan"), 1]}, "isn't valid"), ({"frame_box": [0, 0]}, "isn't valid")):
        try:
            jobs._changed(job, base, bad); said = ""
        except ValueError as e:
            said = str(e)
        check(f"refused: {bad}", why in said)

    # ---- which part of the gameplay video plays: chosen on a strip of its pictures, as long as the clip
    pic, secs = gameplay.strip(UID, name2)
    check("a strip of pictures is made across the gameplay video, with its length",
          (Image.open(pic).size, round(secs, 1)), ((gameplay.STRIP_W * gameplay.STRIP_N, gameplay.STRIP_H), 5.5))
    check("...made once, then kept", gameplay.strip(UID, name2)[0].stat().st_mtime_ns, pic.stat().st_mtime_ns)
    check("...and the list says how long each video is", [round(v["seconds"], 1) for v in gameplay.videos(UID)], [5.5, 5.5])
    g2 = gameplay.file(UID, name2)
    check("the part chosen is where it starts", gameplay.start_at(g2, 3.0, "c", 1.2), 1.2)
    check("...never so late that the clip would run past its end", gameplay.start_at(g2, 3.0, "c", 9.0), round(secs - 3.0, 2))
    check("...nor before the start", gameplay.start_at(g2, 3.0, "c", -4), 0.0)
    chosen = jobs._changed(job, dict(base, bg=name2), {"bg": name2, "bg_at": 1.5})
    check("the part chosen is saved with the clip", chosen["bg_at"], 1.5)
    check("...and forgotten when another gameplay video is picked", "bg_at" in jobs._changed(job, chosen, {"bg": name1}), False)
    try:
        jobs._changed(job, base, {"bg": "", "bg_at": 2}); said = ""
    except ValueError as e:
        said = str(e)
    check("a part can only be chosen in a picked video", "isn't valid" in said)
    jdir = work / "job"
    (jdir / "clips").mkdir(parents=True)
    job_full = dict(job, dir=str(jdir), source_path=str(irl), duration=8.0, uploader="", title="")
    made_clip = {"id": "clip09", "start": 0.0, "end": 3.0, "hook": "x", "layout": "split", "bg": name2, "bg_at": 1.2, "captions": False}
    out = jobs._make(job_full, made_clip, [], "clip09")
    check("a clip is made from the part chosen, and says so", (out["layout"], out["bg_used"], out["bg_at_used"]), ("split", name2, 1.2))
    check("...the clip says how long it plays", out["length"], 3.0)

    # ---- new: the gameplay below plays faster or slower (0.5x to 2x)
    sp = jobs._changed(job, base, {"bg_speed": 2})
    check("a gameplay speed is saved with the clip", sp["bg_speed"], 2.0)
    check("...back to normal, nothing is kept", "bg_speed" in jobs._changed(job, sp, {"bg_speed": 1}), False)
    check("...a speed in between is rounded to a twentieth", jobs._changed(job, base, {"bg_speed": 0.73})["bg_speed"], 0.75)
    for bad in (3, 0.25, "fast", float("nan")):
        try:
            jobs._changed(job, base, {"bg_speed": bad}); said = ""
        except ValueError as e:
            said = str(e)
        check(f"refused gameplay speed: {bad!r}", "speed" in said)
    check("a speed saved by hand outside the range is held inside it", (gameplay.speed_of({"bg_speed": 9}),
          gameplay.speed_of({"bg_speed": "x"}), gameplay.speed_of({})), (2.0, 1.0, 1.0))
    check("the picture filter plays the gameplay at that speed", "setpts=(PTS-STARTPTS)/1.5," in
          render._layout_filter("split", 1920, frame=f, game_speed=1.5))
    check("...and at normal speed it is left alone", "setpts" not in render._layout_filter("split", 1920, frame=f))
    fast = jobs._make(job_full, dict(made_clip, id="clip10", bg_speed=1.5), [], "clip10")
    check("played faster, it starts early enough for the gameplay not to run out", fast["bg_at_used"], round(secs - 4.5, 2))
    check("...the clip itself is as long as before", fast["length"], 3.0)
    ramp = work / "ramp.mp4"            # a gameplay video that gets brighter as it plays, to see how fast it goes
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=640x360:r=25:d=8",
                    "-vf", "geq=lum='16+T*25':cb=128:cr=128", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", str(ramp)], check=True)
    rname = gameplay.add(UID, ramp, "ramp.mp4")
    plain = dict(clip, end=3, emoji=False, impact=False, sfx=False, hook="")
    shade = {}
    for s_ in (0.5, 1.0, 2.0):
        render.render_clip(irl, work / "out", f"sp{s_}", plain, [], 1280, 720, background=(gameplay.file(UID, rname), 0.0, s_))
        mid = (0, render.SPLIT_TOP + 300, render.W, render.SPLIT_TOP + 500)
        shade[s_] = [float(np.asarray(frame_at(work / "out" / f"sp{s_}.mp4", t).crop(mid), dtype=float).mean()) for t in (0.5, 2.5)]
    gain = {s_: b - a for s_, (a, b) in shade.items()}
    check("at 2x the gameplay moves twice as fast", gain[2.0] / gain[1.0], lambda r: 1.7 < r < 2.3)
    check("at 0.5x it moves half as fast", gain[0.5] / gain[1.0], lambda r: 0.35 < r < 0.65)
    check("removing a gameplay video also removes its pictures",
          (gameplay.remove(UID, name2), gameplay.remove(UID, name2), pic.exists()), (True, False, False))
finally:
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
