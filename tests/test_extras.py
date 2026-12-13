"""The extras a clip can have, and editing a clip by hand.

- Emoji on key words, a quick zoom on big moments, and dead air cut out. Each is off unless switched on, and a
  clip without them is made exactly as before.
- Caption words corrected by hand, which stay through later re-makes and can be undone.
- A strip of pictures to trim a clip on.

Runs against the code directly, with its own empty data folder. Nothing is downloaded and no AI is asked."""
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path
from unittest.mock import patch
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-extras-"); os.environ["DATABASE_URL"] = ""
os.environ.update(PEAKCUT_AI_KEY="", PEAKCUT_AI_MODELS="")
sys.path.insert(0, ".")
import numpy as np
from studio import brain, jobs, render
fails = []
def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)

work = tempfile.mkdtemp(prefix="pc-extras-work-")


def talk_file(name):
    """Ten seconds: talking (a tone) for 0-3 s, a dead pause 3-6 s, talking 6-8 s with a loud bang at 7 s, 8-10 s."""
    path = os.path.join(work, name)
    tone = "0.3*sin(2*PI*440*t)*(lt(t,3)+between(t,6,10))+0.95*sin(2*PI*90*t)*between(t,7,7.4)"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25",
                    "-f", "lavfi", "-i", f"aevalsrc='{tone}':s=44100:d=10", "-t", "10",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", path], check=True)
    return path


def length_of(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout.strip()
    return float(out or 0)


WORDS = [{"w": "that", "s": 0.3, "e": 0.6}, {"w": "was", "s": 0.6, "e": 0.9}, {"w": "so", "s": 0.9, "e": 1.1},
         {"w": "funny", "s": 1.1, "e": 1.6}, {"w": "honestly", "s": 1.7, "e": 2.6},
         {"w": "then", "s": 6.1, "e": 6.4}, {"w": "the", "s": 6.4, "e": 6.5}, {"w": "explosion", "s": 6.6, "e": 7.2},
         {"w": "killed", "s": 7.4, "e": 7.8}, {"w": "everyone", "s": 7.8, "e": 8.5}, {"w": "lol", "s": 8.7, "e": 9.2}]

try:
    # ---- the options
    check("the extras are off unless switched on", [jobs.DEFAULTS[k] for k in ("emoji", "zoom", "cut_silence", "hq")], [False, False, False, False])
    check("they can be switched on", jobs.clean_options({"emoji": True, "zoom": True, "cut_silence": True}),
          {"emoji": True, "zoom": True, "cut_silence": True})
    try:
        jobs.clean_options({"zoom": "yes"}); said = ""
    except ValueError as e:
        said = str(e)
    check("anything but on or off is refused", "on or off" in said, True)
    check("a new clip gets the extras of its video", {k: v for k, v in jobs.effects_of({"emoji": True}).items() if k in ("emoji", "zoom", "cut_silence", "hq")},
          {"emoji": True, "zoom": False, "cut_silence": False, "hq": False})

    # ---- emoji
    check("a word with an emoji finds it", render.emoji_for("LAUGHING"), "1f602")
    check("...and an ordinary word doesn't", render.emoji_for("the"), None)
    check("every emoji named has its picture", all((render.EMOJI_DIR / f"{c}.png").is_file() for c in render.EMOJI_WORDS), True)
    em = render.emoji_moments(WORDS, 10, ["killed"])
    check("emoji land on the words, spaced out", [round(a, 1) for a, b, c in em], [1.1, 7.4])
    check("...a word the AI highlighted comes first", ("1f480" in [c for a, b, c in em]), True)
    many = [{"w": "lol", "s": float(i), "e": i + 0.3} for i in range(60)]
    check("never more than a few on one clip", len(render.emoji_moments(many, 60)), lambda n: n <= render.EMOJI_MAX)

    # ---- emoji typed into the heading or the captions: drawn in colour, not black and white
    check("a typed emoji is found in a word", render.split_emoji("TRICKED😂"), [(False, "TRICKED"), (True, "😂")])
    check("...a heart with its 'show as emoji' mark is one emoji", render.split_emoji("so❤️"), [(False, "so"), (True, "❤️")])
    check("...a skin tone stays with its emoji", render.split_emoji("👍🏽"), [(True, "👍🏽")])
    check("...an ordinary symbol is left as text", render.split_emoji("PeakCut© 10→"), [(False, "PeakCut© 10→")])
    check("...text without emoji is one piece", render.split_emoji("plain words"), [(False, "plain words")])
    pic = Path(work) / "laugh.png"
    check("a bundled emoji picture is used when there is one", render.emoji_picture("😂", pic) and pic.is_file(), True)
    if render._colour_font():
        pic2 = Path(work) / "pad.png"
        render.emoji_picture("🎮", pic2)
        from PIL import Image
        im = Image.open(pic2).convert("RGB")
        check("...otherwise it is drawn in colour from the computer's emoji font",
              len({(r // 50, g // 50, b // 50) for r, g, b in im.getdata()}), lambda n: n >= 4)
    em_words = [{"w": "OHNE", "s": 0.2, "e": 0.6}, {"w": "TRICKED😂", "s": 0.6, "e": 1.2}]
    old = render.build_ass(em_words, 0, 3, "Wow 🔥 hi", "bounce", [], 300, 1380)
    check("without a list to fill, emoji stay in the text as before", "😂" in old and "🔥" in old, True)
    gl = []
    new = render.build_ass(em_words, 0, 3, "Wow 🔥 hi", "bounce", [], 300, 1380, glyphs=gl)
    check("with one, they are taken out of the text...", "😂" in new or "🔥" in new, False)
    check("...and listed, to be laid on in colour", sorted(g["e"] for g in gl), sorted(["😂", "🔥"]))
    check("...the heading's emoji shows the whole clip, the caption's while its line is up",
          sorted((g["e"], g["a"], g["b"]) for g in gl), sorted([("🔥", 0.0, 3.0), ("😂", 0.2, 1.45)]))
    words_only = [{"w": "no", "s": 0.2, "e": 0.6}, {"w": "emoji", "s": 0.6, "e": 1.2}]
    check("a clip with no emoji is drawn exactly as before",
          render.build_ass(words_only, 0, 3, "Hi there", "bounce", [], 300, 1380, glyphs=[]),
          render.build_ass(words_only, 0, 3, "Hi there", "bounce", [], 300, 1380))

    # ---- dead air and big moments, from how loud the clip is
    levels = np.full(100, -20.0)
    levels[30:60] = -60.0                  # 3-6 s: nothing
    levels[70:74] = -2.0                   # 7 s: a bang
    cuts = render.quiet_cuts(WORDS, levels, 10)
    check("the pause with nothing in it is cut, keeping a little either side", cuts, [(3.15, 5.85)])
    sh = render.shift_for(cuts)
    check("times after a cut move up by what was cut", round(sh(6.1), 2), round(6.1 - 2.7, 2))
    check("...and times before it stay", sh(1.0), 1.0)
    noisy = levels.copy(); noisy[40:45] = -3.0
    check("something loud in a pause is kept, with room around it",
          all(b <= 3.9 or a >= 4.6 for a, b in render.quiet_cuts(WORDS, noisy, 10)), True)
    short = levels.copy(); short[30:60] = -20.0; short[40:45] = -60.0
    check("a short quiet moment is not dead air", render.quiet_cuts(WORDS, short, 10), [])
    quiet = np.full(100, -60.0); quiet[:3] = -20
    sparse = [{"w": "a", "s": 0.0, "e": 0.2}, {"w": "b", "s": 3.0, "e": 3.2}, {"w": "c", "s": 6.0, "e": 6.2}, {"w": "d", "s": 9.0, "e": 9.2}]
    check("a clip that is mostly quiet is never cut down to nothing",
          sum(b - a for a, b in render.quiet_cuts(sparse, quiet, 10)), lambda t: t <= render.CUT_MOST * 10 + 0.01)
    check("the bang is a big moment", render.loud_moments(levels, 10), lambda m: len(m) == 1 and 6.5 <= m[0] <= 7.1)
    check("a clip with nothing standing out has none", render.loud_moments(np.full(100, -20.0), 10), [])

    # ---- the picture: zoom on the webcam in the stacked layout, on the whole frame otherwise
    f = render._filter("stack", 1920, [0, 0, 300, 170], zoom=[2.0])
    check("stacked: the punch-in is on the webcam", f.index("zoompan") < f.index("[cam]"), True)
    f = render._filter("blur", 608, None, zoom=[2.0])
    check("other layouts: on the whole frame", f.rstrip(";").endswith("[v0]") and "zoompan" in f.split("[fg]")[-1], True)
    check("no extras: the picture is made exactly as before", render._filter("blur", 608), render._layout_filter("blur", 608))
    f = render._filter("crop", 1920, None, pre="select='between(t,0,1)',setpts=N/30/TB,")
    check("dead air is taken out before anything else", f.startswith("[0:v]fps=30,select="), True)

    # ---- a real clip with everything on
    src = Path(talk_file("talk.mp4"))
    render.install_fonts()
    clip = {"start": 0, "end": 10, "hook": "BIG BANG", "layout": "blur", "emoji": True, "zoom": True, "cut_silence": True,
            "highlight_words": ["killed"]}
    out = render.render_clip(src, Path(work) / "out", "c1", clip, WORDS, 1280, 720)
    made = Path(work) / "out" / "c1.mp4"
    check("the clip is made with every extra on", made.is_file(), True)
    check("...the dead air is gone from it", length_of(made), lambda d: 6.0 < d < 8.0)
    check("...and the clip says how much was cut", out.get("cut"), lambda c: 2.5 <= c <= 3.6)
    ass = (Path(work) / "out" / "c1.ass").read_text(encoding="utf-8")
    check("...captions after the cut moved up with it", "EXPLOSION" in ass and "0:00:06.6" not in ass, True)
    em_clip = render.render_clip(src, Path(work) / "out", "c3", {"start": 0, "end": 3, "hook": "BIG 😂 BANG", "layout": "blur"},
                                 WORDS, 1280, 720)
    frame = Path(work) / "out" / "c3.png"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", str(Path(work) / "out" / "c3.mp4"), "-frames:v", "1", str(frame)], check=True)
    from PIL import Image
    _l, _f, hook_y, cap_y = render.geometry(1280, 720, "blur")
    gl = []
    render.build_ass([], 0, 3, "BIG 😂 BANG", "bounce", [], hook_y, cap_y, glyphs=gl)
    x, y, r = gl[0]["x"], gl[0]["y"], gl[0]["size"] // 2
    spot = Image.open(frame).convert("RGB").crop((x - r, y - r, x + r, y + r))
    yellow = sum(1 for cr, cg, cb in spot.getdata() if cr > 200 and 140 < cg < 230 and cb < 90)
    check("an emoji typed in the heading comes out in colour in the clip, where the gap was left for it",
          yellow / (4 * r * r), lambda share: share > 0.3)
    plain = render.render_clip(src, Path(work) / "out", "c2", {"start": 0, "end": 10, "hook": "x", "layout": "blur"}, WORDS, 1280, 720)
    check("with no extras the clip is its full length", round(length_of(Path(work) / "out" / "c2.mp4")), 10)
    check("...and nothing was cut", plain.get("cut"), 0)

    # ---- top quality
    from studio import media
    check("top quality downloads the sharpest there is, up to 4K", jobs._dl_quality({"quality": 720, "hq": True}), (2160, True))
    check("...and without it the quality chosen", jobs._dl_quality({"quality": 720}), (720, False))
    check("the best download isn't held to one kind of encoding", "avc1" in media._video_format(2160, best=True), False)
    check("the usual download still prefers the most playable one", "avc1" in media._video_format(720), True)
    fast = os.path.join(work, "sixty.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=60", "-f", "lavfi", "-i",
                    "sine=frequency=300:duration=4", "-t", "4", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", fast], check=True)
    check("a 60 fps clip stays 60 fps with top quality", render.hq_rate(Path(fast)), 60)
    check("...a 25 fps one stays 25 (no doubled frames)", render.hq_rate(src), 25)
    check("...and one whose rate can't be told gets the usual rate", render.hq_rate(Path(work) / "nothing.mp4"), 30)
    g = render._filter("stack", 1920, [0, 0, 300, 170], hq=True)
    check("a small webcam blown up to the full width is lightly sharpened", "unsharp" in g, True)
    check("...but not without top quality", "unsharp" in render._filter("stack", 1920, [0, 0, 300, 170]), False)
    top = render.render_clip(Path(fast), Path(work) / "out", "hq", {"start": 0, "end": 4, "hook": "x", "layout": "blur", "hq": True},
                             [], 1280, 720)
    std = render.render_clip(Path(fast), Path(work) / "out", "std", {"start": 0, "end": 4, "hook": "x", "layout": "blur"}, [], 1280, 720)
    def probe_v(name):
        return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=avg_frame_rate,color_space",
                               "-of", "csv=p=0", str(Path(work) / "out" / name)], capture_output=True, text=True).stdout.strip()
    check("the top-quality clip keeps 60 fps and is marked with HD colours", set(probe_v("hq.mp4").split(",")), {"60/1", "bt709"})
    check("the usual clip is made as before, at 30 fps", "30/1" in probe_v("std.mp4").split(","), True)
    big = lambda n: (Path(work) / "out" / n).stat().st_size
    check("...and top quality spends more on the picture", big("hq.mp4") > big("std.mp4"), True)

    # ---- caption words fixed by hand
    d = Path(work) / "job1"; (d / "clips").mkdir(parents=True)
    (d / "words.json").write_text(json.dumps(WORDS), encoding="utf-8")
    job = {"id": "job1", "user": "test", "creator": None, "dir": str(d), "options": dict(jobs.DEFAULTS), "duration": 10,
           "source_path": str(src), "width": 1280, "height": 720, "status": "done",
           "clips": [{"id": "clip01", "start": 0, "end": 10, "layout": "blur", "style": "bounce", "status": "done", "version": 1,
                      "title": "t", "description": "", "hashtags": [], "hook": "H", "score": 60}]}
    c = job["clips"][0]
    jobs._jobs["job1"] = job
    with patch.object(jobs._q, "put"):
        got = jobs.caption_words_for(job, c)
        check("the words of a clip can be read, to correct", [w["w"] for w in got], [w["w"] for w in WORDS])
        fixed = [dict(w) for w in got]
        fixed[3]["w"] = "hilarious"
        fixed = [w for w in fixed if w["w"] != "honestly"]
        jobs.request_render("job1", "clip01", {"caption_words": fixed})
        now = [w["w"] for w in jobs.caption_words_for(job, c)]
        check("a word typed over is used", "hilarious" in now and "funny" not in now, True)
        check("a word cleared is gone", "honestly" in now, False)
        with patch.object(brain, "english_captions", side_effect=lambda w, *a, **k: w):
            drawn = jobs._caption_words(job, c, WORDS, 0.0)
        check("...and the clip is drawn with them", [w["w"] for w in drawn][:4], ["that", "was", "so", "hilarious"])
        c["start"] = 1.0
        jobs.request_render("job1", "clip01", {"start": 1.0})
        check("the corrections stay when the clip is trimmed", "hilarious" in [w["w"] for w in jobs.caption_words_for(job, c)], True)
        for bad in ("nope", [{"w": "x", "s": "a", "e": 1}], [{"w": "x", "s": 500, "e": 501}], [{"w": "x", "s": 2, "e": 1}]):
            try:
                jobs.request_render("job1", "clip01", {"caption_words": bad}); said = ""
            except ValueError as e:
                said = str(e)
            check(f"captions that aren't valid are refused: {str(bad)[:40]}", bool(said), True)
        jobs.request_render("job1", "clip01", {"caption_words": [{"w": "{\\b1}hi\n", "s": 2.0, "e": 2.3}]})
        check("caption text can't carry drawing codes", [w["w"] for w in c["edited_words"]], ["b1hi"])
        jobs.request_render("job1", "clip01", {"caption_reset": True})
        check("undoing the corrections brings back what was heard", "funny" in [w["w"] for w in jobs.caption_words_for(job, c)], True)
        jobs.request_render("job1", "clip01", {"zoom": True, "emoji": True})
        check("the extras can be switched on for one clip", (c.get("zoom"), c.get("emoji"), c.get("cut_silence")), (True, True, None))

        # ---- parts cut out of the middle
        jobs.request_render("job1", "clip01", {"skip": [[4.0, 5.0], [4.5, 6.0], [8.0, 8.1], [8.6, 9.3], [9.7, 30]]})
        check("parts to cut out are kept, joined where they overlap, inside the clip, tiny ones dropped",
              c.get("skip"), [[4.0, 6.0], [8.6, 9.3], [9.7, 10.0]])
        for bad in ("x", [[5, 4]], [["a", 1]], [[1, 2]] * 30, [[1.0, 9.5]]):
            try:
                jobs.request_render("job1", "clip01", {"skip": bad}); said = ""
            except ValueError as e:
                said = str(e)
            check(f"cut parts that aren't valid are refused: {str(bad)[:30]}", bool(said), True)
        check("...and a refused change leaves the clip as it was", c.get("skip"), [[4.0, 6.0], [8.6, 9.3], [9.7, 10.0]])
        c.update(zoom=False, emoji=False)
        jobs.render_one(job, c, WORDS)
        check("the clip is made without the parts cut out", (c.get("status"), abs(length_of(d / "clips" / "clip01.mp4") - 6.0) < 0.15),
              ("done", True))
        cass = (d / "clips" / "clip01.ass").read_text(encoding="utf-8")
        check("...words said in a cut part are gone from the captions", ("HONESTLY" in cass, "LOL" in cass), (True, False))

        # ---- a preview: a quick draft with the changes, the clip itself untouched
        before = json.dumps(c, sort_keys=True)
        name = jobs.preview("job1", "clip01", {"skip": [], "start": 2.0, "end": 8.0, "hook": "PREVIEW ONLY"})
        pv = d / "clips" / name
        check("a preview is made", (name, pv.is_file()), ("clip01-preview.mp4", True))
        check("...with the changes in it", round(length_of(pv)), 6)
        check("...at half size, so it is quick", subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height",
              "-of", "csv=p=0", "-select_streams", "v:0", str(pv)], capture_output=True, text=True).stdout.strip(), "540,960")
        check("...and the clip itself is not changed", json.dumps(c, sort_keys=True), before)
        try:
            jobs.preview("job1", "clip01", {"start": 5, "end": 6}); said = ""
        except ValueError as e:
            said = str(e)
        check("a preview of changes that aren't valid is refused", "3 to 180" in said, True)
        from studio import account, ctx
        with ctx.as_user("test"):
            account.delete_clip("job1", "clip01")
        check("deleting the clip removes its preview too", pv.is_file(), False)
        job["clips"] = [c]

        # ---- the strip to trim on
        f, lo, hi = jobs.strip_for(job, c)
        check("a strip of pictures is made across the clip and either side", (f.is_file(), lo, hi), (True, 0.0, 10.0))
        w_h = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(f)],
                             capture_output=True, text=True).stdout.strip()
        check("...ten pictures side by side", w_h, f"{jobs.STRIP_W * jobs.STRIP_N},{jobs.STRIP_H}")
        before = f.stat().st_mtime_ns
        check("...made once, then kept", jobs.strip_for(job, c)[0].stat().st_mtime_ns, before)
        gone = dict(job, source_path=str(Path(work) / "missing.mp4"))
        try:
            jobs.strip_for(gone, c); said = ""
        except FileNotFoundError as e:
            said = str(e)
        check("no video left: it says so", "no longer here" in said, True)
    jobs._jobs.pop("job1", None)
finally:
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
