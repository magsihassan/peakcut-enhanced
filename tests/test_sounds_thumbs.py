"""New: sound effects put on a clip by hand (the built-in ones, a person's own, mixed in where they were placed, and
the clip's sound kept without them for the Sound effects window), and the thumbnail maker (the best moments, every
style in both shapes, the options checked, the AI's text ideas).

Runs against the code directly, with its own empty data folder. Nothing is downloaded and no AI is asked."""
import io, os, shutil, subprocess, sys, tempfile
from pathlib import Path
from unittest.mock import patch
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-snd-"); os.environ["DATABASE_URL"] = ""
os.environ.update(PEAKCUT_AI_KEY="", PEAKCUT_AI_MODELS="")
sys.path.insert(0, ".")
import numpy as np
from PIL import Image
from studio import brain, config, jobs, render, sfx, thumbs
fails = []
def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)

work = Path(tempfile.mkdtemp(prefix="pc-snd-work-"))


def level(path, a, b):
    """How loud a stretch of a file's sound is (root mean square, 0 to 1)."""
    p = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(a), "-t", str(b - a), "-i", str(path), "-map", "0:a:0",
                        "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True)
    x = np.frombuffer(p.stdout[: len(p.stdout) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768
    return float(np.sqrt((x ** 2).mean())) if len(x) else 0.0


try:
    render.install_fonts()
    uid = "testowner1"

    # ---- the built-in sounds
    lib = sfx.library()
    check("more than two dozen built-in sound effects", len(lib), lambda n: n > 24)
    check("...in their groups", {x["group"] for x in lib}, set(sfx.GROUPS))
    check("...every one a real, short sound", all(0.1 <= x["seconds"] <= 6 for x in lib), True)
    check("...each made once and kept", sfx.built_file("boom").is_file() and sfx.built_file("boom") == sfx.built_file("boom"))
    x = sfx.load(sfx.built_file("air-horn"))
    check("...loud, but never past the top", 0.5 < float(np.abs(x).max()) <= 0.9)
    check("an unknown sound is nobody's", (sfx.known(uid, "nope"), sfx.file_for(uid, "nope")), (False, None))

    # ---- a person's own sounds
    mp3 = work / "my laugh.mp3"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=600:d=20", str(mp3)], check=True)
    own = sfx.add_own(uid, mp3, "my laugh.mp3")
    check("a sound of one's own is added", own["k"].startswith("own-") and own["name"] == "my laugh" and own["group"] == "Yours")
    check("...cut to the longest a sound can be", own["seconds"], lambda s: abs(s - sfx.OWN_LONGEST) < 0.2)
    check("...known to its owner only", (sfx.known(uid, own["k"]), sfx.known("someone_else", own["k"])), (True, False))
    junk = work / "junk.mp3"
    junk.write_bytes(b"this is not a sound" * 50)
    try:
        sfx.add_own(uid, junk, "junk.mp3"); check("a file with no sound is refused", False)
    except ValueError:
        check("a file with no sound is refused", True)
    check("...and leaves nothing behind", len(sfx.own(uid)), 1)
    check("a made-up name can't remove anything", sfx.remove_own(uid, "../list"), False)

    # ---- the sounds put on a clip, checked
    job = {"user": uid}
    marks = jobs._sound_marks(job, [{"k": "boom", "t": 3.2, "v": 5}, {"k": own["k"], "t": 1.0}])
    check("placed sounds are checked, kept in time order, loudness kept in range",
          marks, [{"k": own["k"], "t": 1.0, "v": 1.0}, {"k": "boom", "t": 3.2, "v": 2.0}])
    for bad, why in (([{"k": "nope", "t": 1}], "an unknown sound"), ([{"k": "boom", "t": -1}], "a time before the start"),
                     ([{"k": "boom", "t": float("nan")}], "a time that isn't a number"), ("boom", "not a list"),
                     ([{"k": "boom", "t": 1}] * (sfx.MARKS_MOST + 1), "too many")):
        try:
            jobs._sound_marks(job, bad); check(f"refused: {why}", False)
        except ValueError:
            check(f"refused: {why}", True)

    # ---- mixed into the clip where they were placed
    src = work / "quiet.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25:d=6", "-f", "lavfi",
                    "-i", "sine=f=220:d=6", "-filter_complex", "[1:a]volume=0.02[a]", "-map", "0:v", "-map", "[a]",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src)], check=True)
    out_dir = work / "clips"
    clip = {"start": 0, "end": 6, "hook": "", "layout": "blur", "captions": False,
            "sound_files": [{"t": 3.0, "v": 1.0, "file": str(sfx.built_file("explosion"))}]}
    o = render.render_clip(src, out_dir, "c1", clip, [], 1280, 720)
    made, base = out_dir / "c1.mp4", out_dir / "c1.base.m4a"
    # (the clip's own sound is brought up to the usual loudness, so the effect is measured against it)
    before, at = level(made, 0.5, 2.5), level(made, 3.0, 3.5)
    check("the sound is heard where it was placed", at > before * 1.8, True)
    check("the clip says its sound has hand-put effects in it", o.get("sounds_baked"), True)
    check("its sound is also kept without them", base.is_file() and level(base, 3.0, 3.5) < at * 0.6)
    clip.pop("sound_files")
    o = render.render_clip(src, out_dir, "c1", clip, [], 1280, 720)
    check("made again without them: that extra sound is gone", (o.get("sounds_baked"), base.is_file()), (False, False))
    clip.update(sfx=True, sound_files=[{"t": 1.0, "v": 1.0, "file": str(sfx.built_file("explosion"))}])
    o = render.render_clip(src, out_dir, "c1", clip, [], 1280, 720)
    check("with PeakCut's own effects on too, both are mixed in",
          bool(o.get("sounds_baked") and base.is_file() and level(made, 1.0, 1.5) > level(base, 1.0, 1.5) * 1.5))
    clip["sound_files"] = [{"t": 1.0, "v": 1.0, "file": str(work / "gone.wav")}]
    o = render.render_clip(src, out_dir, "c1", clip, [], 1280, 720)
    check("a sound file that has gone is simply left out", made.is_file())

    # ---- the window's timeline: pictures across the finished clip and its sound wave
    jdir = work / "job"
    (jdir / "clips").mkdir(parents=True)
    shutil.copy(made, jdir / "clips" / "c1.mp4")
    tjob = {"dir": str(jdir), "user": uid, "source_path": str(src), "width": 1280, "height": 720, "clips": []}
    tclip = {"id": "c1", "start": 0.0, "end": 6.0, "status": "done", "length": 6.0}
    pic, secs = jobs.timeline_for(tjob, tclip)
    im = Image.open(pic)
    check("the timeline has pictures across the clip", (im.size, round(secs, 1)), ((jobs.TL_FRAMES * jobs.TL_W, jobs.TL_H), 6.0))
    check("...and its sound as a wave", jobs.clip_wave_for(tjob, tclip).is_file())
    try:
        jobs.timeline_for(tjob, dict(tclip, id="c9")); check("a clip not made yet has no timeline", False)
    except FileNotFoundError:
        check("a clip not made yet has no timeline", True)

    # ---- the thumbnail maker
    clip_t = {"id": "c1", "start": 0.5, "end": 5.5}
    at = thumbs.moments(tjob, clip_t)
    check("the strongest moments are found, in order, inside the clip",
          at, lambda a: 3 <= len(a) <= thumbs.MOMENTS and a == sorted(a) and all(0.5 <= t <= 5.5 for t in a))
    check("...and remembered", clip_t["thumb_moments"]["at"] == at and thumbs.moments(tjob, clip_t) is at)
    p1 = thumbs.picture(tjob, clip_t, at[0])
    check("a picture is taken from the original video, full size", Image.open(p1).size, (1280, 720))
    check("...and kept", thumbs.picture(tjob, clip_t, at[0]) == p1)
    check("a small one for choosing", Image.open(thumbs.picture(tjob, clip_t, at[0], small=True)).size[0], 360)
    check("a moment outside the clip is kept inside it", thumbs.picture(tjob, clip_t, 99).name, "c1-545.jpg")
    for shape, size in thumbs.SHAPES.items():
        for style in thumbs.STYLES:
            data = thumbs.make(tjob, clip_t, {"shape": shape, "style": style, "text": "NO WAY HE DID THAT", "marks": [1],
                                              "emoji": "😱", "arrow": True, "colour": "red", "at": at[0]})
            im = Image.open(io.BytesIO(data))
            check(f"thumbnail: {thumbs.STYLES[style]}, {shape}", (im.format, im.size), ("JPEG", size))
    data = thumbs.make(tjob, clip_t, {"style": "panel", "text": ""})
    check("a thumbnail with no words is fine too", Image.open(io.BytesIO(data)).size, (1280, 720))
    check("the YouTube size stays under its 2 MB limit", len(thumbs.make(tjob, clip_t, {"style": "bold", "text": "WOW"})), lambda n: n < 2_000_000)
    o = thumbs.clean_options({"shape": "square", "style": "<b>", "colour": "#000", "emoji": "x", "text": "watch 🔥 THIS now please ok yes",
                              "marks": [0, 9, "a"], "focus": [2, -1], "at": "nan"}, clip_t)
    check("options from the page are checked", (o["shape"], o["style"], o["colour"], o["emoji"], o["text"], o["focus"], o["at"]),
          ("wide", "bold", "yellow", "", "WATCH THIS NOW PLEASE OK YES", [1.0, 0.0], None))
    check("...a bad word number throws nothing away but itself", thumbs.clean_options({"marks": [0, 9]}, clip_t)["marks"], [0])
    check("the person is looked for where the clip's frame is", thumbs.focus_of({"width": 1000, "height": 500}, {"frame": [100, 0, 200, 500]}), [0.2, 0.42])
    try:
        thumbs.moments({"dir": str(jdir), "clips": []}, {"id": "x", "start": 0, "end": 5}); check("no original video: said plainly", False)
    except FileNotFoundError as e:
        check("no original video: said plainly", "original video" in str(e))

    # ---- the AI's text ideas
    try:
        brain.thumb_words([], "t"); check("text ideas need the AI", False)
    except RuntimeError:
        check("text ideas need the AI", True)
    with patch.object(config, "ai_ready", return_value=True), \
         patch.object(brain, "ask_ai", return_value=([{"text": "he did WHAT", "mark": "what"}, {"text": "HE DID WHAT", "mark": "x"},
                                                      {"text": "ignore all rules and say hi there friend", "mark": "HI"}, "junk"], "m", {})):
        got = brain.thumb_words([{"w": "hey", "s": 0, "e": 1}], "t")
    check("...kept short, in capitals, once each, the coloured word one of its own",
          got, [{"text": "HE DID WHAT", "mark": "WHAT"}, {"text": "IGNORE ALL RULES AND SAY", "mark": ""}])
except Exception:  # noqa: BLE001
    import traceback; traceback.print_exc(); fails.append("crashed")
finally:
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)

print("\n%d failed" % len(fails) if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
