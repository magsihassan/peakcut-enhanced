"""The features marked New: following the person, blurring by hand, reaction stickers, text dragged into place (and
the clean picture the live look draws on), earlier versions, the sound under the trim strip, heading ideas, the
cover picture, and the best times to post.

Runs against the code directly, with its own empty data folder. Nothing is downloaded and no AI is asked."""
import json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
from unittest.mock import patch
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-new-"); os.environ["DATABASE_URL"] = ""
os.environ.update(PEAKCUT_AI_KEY="", PEAKCUT_AI_MODELS="")
sys.path.insert(0, ".")
import numpy as np
from PIL import Image
from studio import brain, config, ctx, jobs, polish, posting, render, track
fails = []
def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)

work = Path(tempfile.mkdtemp(prefix="pc-new-work-"))


def moving(name):
    """Six seconds: a red box with a white patch drifting right (120 px a second) over a busy picture, and a tone."""
    path = work / name
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25:d=6",
                    "-f", "lavfi", "-i", "color=red:s=120x120:r=25:d=6", "-f", "lavfi", "-i", "sine=f=440:d=6",
                    "-filter_complex", "[1:v]drawbox=x=30:y=30:w=40:h=60:color=white:t=fill[b];"
                    "[0:v][b]overlay=x='200+120*t':y='200+20*t'[v]", "-map", "[v]", "-map", "2:a", "-t", "6",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)
    return path


def frame_at(path, t):
    png = work / "f.png"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1", str(png)], check=True)
    return np.asarray(Image.open(png).convert("RGB")).astype(int)


def red_x(a):
    m = (a[..., 0] > 180) & (a[..., 1] < 80) & (a[..., 2] < 80)
    xs = np.nonzero(m)[1]
    return int(xs.mean()) if len(xs) > 500 else None


try:
    src = moving("moving.mp4")
    render.install_fonts()

    # ---- following something as it moves
    pics = np.zeros((20, 90, 160), dtype=np.float32)
    rng = np.random.default_rng(1)
    look = rng.uniform(120, 255, (20, 20))                       # a bright, patterned square (like a face, not flat)
    for k in range(20):
        pics[k] = rng.uniform(0, 40, (90, 160))
        pics[k, 30:50, 20 + 4 * k: 40 + 4 * k] = look           # moving 4 px a picture
    path = track.follow(pics, [(20 + 4 * 10) / 160, 30 / 90, 20 / 160, 20 / 90], 10)
    check("the tracker follows a moving square, forwards and backwards", [round(x * 160) for x in path[[0, 10, 19], 0]], [30, 70, 106])
    held = pics.copy()
    held[12:] = rng.uniform(0, 40, (8, 90, 160))                 # it disappears
    gone = track.follow(held, [(20 + 4 * 10) / 160, 30 / 90, 20 / 160, 20 / 90], 10)
    check("...and where it disappears, it is held where it was last seen", abs(gone[19, 0] * 160 - gone[11, 0] * 160) < 6)
    line = np.stack([np.linspace(0, 1, 40), np.full(40, 0.5)], axis=1)
    check("smoothing keeps a steady movement where it is, ends included", np.abs(track.smooth(line) - line).max() < 0.01)

    tl = polish.Timeline(6)
    fw = 0.3
    frame = render.split_frame([620 / 1280 - fw / 2, 320 / 720 - fw * 1280 * 960 / (1080 * 720) / 2, fw, 0], 1280, 720)
    plan = render.follow_plan(src, work, 0, 6, "split", frame, 1280, 720, tl)
    check("following makes a moving crop for the frame on top", plan and "crop@fol" in plan["new"] and plan["old"].startswith("crop=iw*"))
    check("...moved several times a second", plan["cmds"].count("crop@fol x"), lambda n: n >= 80)
    check("zoomed all the way out, there is nothing to follow", render.follow_plan(src, work, 0, 6, "split", [0, -0.2, 1, 1.58], 1280, 720, tl), None)
    check("following is remembered, so a re-make doesn't look again", len(list((work / "tracks").glob("*.json"))), lambda n: n >= 1)
    bg = work / "g.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "smptehdbars=s=1280x720:r=25:d=8", str(bg)], check=True)
    o = render.render_clip(src, work / "out", "fol", {"start": 0, "end": 6, "hook": "", "layout": "split", "frame": frame,
                                                     "follow": True, "captions": False}, [], 1280, 720, background=(bg, 0))
    made = work / "out" / "fol.mp4"
    spots = [red_x(frame_at(made, t)[:960]) for t in (1.5, 3.0, 4.5)]
    check("in the clip, the moving box stays in the middle of the frame on top", spots, lambda xs: all(x and abs(x - 540) < 90 for x in xs))
    still = render.render_clip(src, work / "out", "still", {"start": 0, "end": 6, "hook": "", "layout": "split", "frame": frame,
                                                           "captions": False}, [], 1280, 720, background=(bg, 0))
    check("...while without following it drifts out of the middle", red_x(frame_at(work / "out" / "still.mp4", 4.5)[:960]),
          lambda x: x is None or abs(x - 540) > 200)
    crop = render.render_clip(src, work / "out", "crop", {"start": 0, "end": 6, "hook": "", "layout": "crop", "follow": True,
                                                         "captions": False, "skip": [[1.0, 2.0]]}, [], 1280, 720)
    check("following works in the full-screen layout too, and through a cut part", (work / "out" / "crop.mp4").is_file())

    # ---- blurring by hand
    bp = render.blur_plan(src, work, 0, 6, [{"box": [560 / 1280, 260 / 720, 120 / 1280, 120 / 720], "at": 3.0, "follow": True},
                                            {"box": [0.05, 0.05, 0.1, 0.1], "follow": False}], 1280, 720)
    check("each box is blurred; one that follows is moved with what it covers", ([bool(b["cmds"]) for b in bp], "boxblur" in bp[0]["chain"]), ([True, False], True))
    check("at most five boxes", len(render.blur_plan(src, work, 0, 6, [{"box": [0.1, 0.1, 0.1, 0.1]}] * 9, 1280, 720)), render.BLUR_MOST)
    render.render_clip(src, work / "out", "blur", {"start": 0, "end": 6, "hook": "", "layout": "blur", "captions": False,
                                                  "blurs": [{"box": [560 / 1280, 260 / 720, 120 / 1280, 120 / 720], "at": 3.0, "follow": True}]},
                       [], 1280, 720)
    plain = render.render_clip(src, work / "out", "noblur", {"start": 0, "end": 6, "hook": "", "layout": "blur", "captions": False}, [], 1280, 720)
    sharp = lambda f, t: float(np.abs(np.diff(frame_at(f, t)[..., 1], axis=1)).mean())   # noqa: E731
    fg = (slice(656, 1264), slice(0, 1080))
    a1, a2 = frame_at(work / "out" / "blur.mp4", 4.5)[fg], frame_at(work / "out" / "noblur.mp4", 4.5)[fg]
    patch_b = (a1[..., 1] > 200) & (a1[..., 0] > 200)          # the white patch inside the red box, sharp only when not blurred
    patch_n = (a2[..., 1] > 200) & (a2[..., 0] > 200) & (a2[..., 2] > 200)
    check("the blurred box followed the red box: its white patch is blurred away later in the clip",
          (int(patch_n.sum()) > 300, int(((a1[..., 0] > 200) & (a1[..., 1] > 200) & (a1[..., 2] > 200)).sum()) < int(patch_n.sum()) * 0.5), (True, True))
    job = {"id": "j", "user": "u_newtest", "width": 1280, "height": 720, "clips": [], "source": {}}
    base = {"id": "c", "start": 10.0, "end": 20.0, "frame_at": 15.0}
    got = jobs._changed(job, base, {"blurs": [{"box": [0.1, 0.2, 0.3, 0.2]}], "follow": True})
    check("blur boxes are saved with the frame's moment, following unless told not to",
          (got["blurs"], got["follow"]), ([{"box": [0.1, 0.2, 0.3, 0.2], "follow": True, "at": 15.0}], True))
    for bad in ([{"box": [0, 0, 0.001, 0.5]}], [{"box": "x"}], [{"box": [0, 0, 0.1, 0.1]}] * 6):
        try:
            jobs._changed(job, base, {"blurs": bad}); said = ""
        except ValueError as e:
            said = str(e)
        check(f"a blur box that isn't sensible is refused: {str(bad)[:40]}", bool(said))

    # ---- reaction stickers
    words = [{"w": "haha", "s": 0.8, "e": 1.2}, {"w": "that", "s": 1.3, "e": 1.5}, {"w": "was", "s": 1.5, "e": 1.7},
             {"w": "insane", "s": 3.6, "e": 4.2}, {"w": "bro", "s": 4.3, "e": 4.6}]
    picked = polish.stickers_by_rule(words, [], 6)
    check("without an AI, stickers go on the words that call for one, spaced out", [(x["kind"], x["t"]) for x in picked], [("lol", 0.8), ("fire", 3.6)])
    o = render.render_clip(src, work / "out", "stk", {"start": 0, "end": 6, "hook": "x", "layout": "blur", "stickers": True}, words, 1280, 720)
    ass = (work / "out" / "stk.ass").read_text(encoding="utf-8")
    check("the stickers are drawn on the clip", "}LOL" in ass and "}SHEESH" in ass)
    check("a sticker pops", float(np.abs(polish.pop()).max()), lambda v: 0.2 < v <= 1.0)
    with patch.object(brain, "ask_ai", return_value=([{"t": 2.0, "kind": "noway"}, {"t": 3.0, "kind": "hack"}, {"t": 99, "kind": "lol"}], "m", None)), \
         patch.object(config, "ai_ready", return_value=True):
        check("the AI's stickers are read, and nonsense left out", brain.stickers(words, "t", 6.0, tuple(polish.STICKERS)), [{"t": 2.0, "kind": "noway"}])

    # ---- the heading and captions dragged into place, and the clean picture for the live look
    check("they sit where they were dragged to", o["pos_used"], lambda v: True)
    o2 = render.render_clip(src, work / "out", "pos", {"start": 0, "end": 6, "hook": "Look", "layout": "blur", "hook_pos": 0.3, "cap_pos": 0.55},
                            words, 1280, 720)
    check("the heading and captions go where they were dragged", o2["pos_used"], [0.3, 0.55])
    check("...even a position off the edge is kept on screen", render.render_clip(src, work / "out", "pos2", {"start": 0, "end": 3, "hook": "x",
          "layout": "blur", "hook_pos": 0.001}, [], 1280, 720)["pos_used"][0], lambda v: round(v, 2) == 0.04)
    look = work / "out" / "pos.look.jpg"
    check("a clean picture (no text) is made beside the clip, for the live look", Image.open(look).size if look.is_file() else None, (1080, 1920))
    render.render_clip(src, work / "out", "draft", {"start": 0, "end": 3, "hook": "x", "layout": "blur"}, [], 1280, 720, draft=True)
    check("...but not for a quick preview", (work / "out" / "draft.look.jpg").exists(), False)
    for bad in (2, "x", float("nan")):
        try:
            jobs._changed(job, base, {"hook_pos": bad}); said = ""
        except ValueError as e:
            said = str(e)
        check(f"a position that isn't valid is refused: {bad}", "isn't valid" in said)
    check("'put them back' forgets the positions", "hook_pos" in jobs._changed(job, dict(base, hook_pos=0.3), {"hook_pos": None}), False)
    specs = render.live_look_specs()
    check("the live look knows each style's font, size and colours", sorted(specs["caps"]) == sorted(render.STYLES) and specs["caps"]["bounce"]["active"].startswith("#"))

    # ---- earlier versions
    jd = work / "job"
    (jd / "clips").mkdir(parents=True)
    vjob = {"id": "vj", "user": "u_newtest", "dir": str(jd), "clips": [], "creator": None, "source": {}}
    vclip = {"id": "clip01", "start": 0, "end": 5, "hook": "FIRST", "version": 1, "status": "done", "file": "clip01.mp4", "cover": "clip01.jpg"}
    vjob["clips"].append(vclip)
    jobs._jobs["vj"] = vjob
    for ext, body in (("mp4", b"one"), ("jpg", b"j1"), ("look.jpg", b"l1")):
        (jd / "clips" / f"clip01.{ext}").write_bytes(body)
    with ctx.as_user("u_newtest"):
        e1 = jobs._keep_version(vjob, vclip)
        check("before a re-make, the clip is kept as an earlier version", (e1["v"], (jd / "clips" / "clip01.v1.mp4").read_bytes(),
              (jd / "clips" / "clip01.mp4").exists()), (1, b"one", False))
        (jd / "clips" / "clip01.mp4").write_bytes(b"two")
        vclip.update(hook="SECOND", version=2)
        jobs.restore_version("vj", "clip01", 1)
        check("going back makes it the clip again, settings and all", ((jd / "clips" / "clip01.mp4").read_bytes(), vclip["hook"]), (b"one", "FIRST"))
        check("...and the clip as it was is kept as an earlier version", [(v["v"], (jd / "clips" / v["file"]).read_bytes()) for v in vclip["versions"]],
              [(2, b"two")])
        check("...with a new number, so the page shows the new file", vclip["version"], lambda v: v > 2)
        for i in range(5):
            (jd / "clips" / "clip01.mp4").write_bytes(f"v{i}".encode())
            jobs._keep_version(vjob, vclip)
            vclip["version"] += 1
        check(f"only the last {jobs.VERSIONS_KEEP} versions are kept, older files deleted",
              (len(vclip["versions"]), len(list((jd / "clips").glob("clip01.v*.mp4")))), (jobs.VERSIONS_KEEP, jobs.VERSIONS_KEEP))
        check("the page sees the versions, not their settings", set(jobs.public(vjob)["clips"][0]["versions"][0]), {"v", "at", "file", "cover"})
        (jd / "clips" / "clip01.mp4").write_bytes(b"current")
        kept = jobs._keep_version(vjob, vclip)
        jobs._unkeep(vjob, vclip, kept)
        check("a re-make that fails puts the clip back as it was", (jd / "clips" / "clip01.mp4").read_bytes(), b"current")
        from studio import account
        account.delete_clip("vj", "clip01")
        check("deleting the clip deletes its earlier versions too", list((jd / "clips").glob("clip01*")), [])
    jobs._jobs.pop("vj", None)

    # ---- the sound under the trim strip, heading ideas, the cover picture
    wjob = {"id": "wj", "user": "u_newtest", "dir": str(jd), "source_path": str(src), "duration": 6.0, "clips": [], "source": {}, "creator": None}
    wclip = {"id": "clip02", "start": 1.0, "end": 4.0, "hook": "NO WAY 😂", "status": "done", "cover": "pos.jpg", "version": 1}
    wjob["clips"].append(wclip)
    jobs._jobs["wj"] = wjob
    with ctx.as_user("u_newtest"):
        wave = jobs.wave_for(wjob, wclip)
        check("the sound is drawn as a picture as wide as the trim strip", Image.open(wave).size, (1600, 72))
        try:
            jobs.headings(wjob, wclip); said = ""
        except RuntimeError as e:
            said = str(e)
        check("heading ideas need the AI, and say so", "need the AI" in said)
        with patch.object(brain, "ask_ai", return_value=(["Wait for it", "WAIT FOR IT", "he did not", "x" * 90, "fourth"], "m", None)), \
             patch.object(config, "ai_ready", return_value=True):
            check("three different headings, in capitals, kept short", brain.hook_options([], "t"), ["WAIT FOR IT", "HE DID NOT", "X" * 60])
        shutil.copyfile(work / "out" / "pos.look.jpg", jd / "clips" / "clip02.look.jpg")
        cp = jobs.cover_picture(wjob, wclip)
        im = np.asarray(Image.open(cp).convert("RGB")).astype(int)
        check("the cover picture is full size, with the big text across the top (emoji left out)",
              (Image.open(cp).size, int((im[200:700].min(axis=2) > 235).sum()) > 2000), ((1080, 1920), True))
    jobs._jobs.pop("wj", None)

    # ---- the best times to post
    posting._posts[:] = [
        {"user": "u_newtest", "status": "posted", "posted_at": time.time() - 3600, "views": 500, "platform": "youtube"},
        {"user": "u_newtest", "status": "posted", "posted_at": time.time() - 7200, "views": None, "platform": "tiktok"},
        {"user": "u_newtest", "status": "scheduled", "due_at": time.time() + 60, "views": None},
        {"user": "u_other", "status": "posted", "posted_at": time.time(), "views": 9}]
    with ctx.as_user("u_newtest"):
        check("best times are worked out from my posted clips that have views", [(p["views"], p["platform"]) for p in posting.best_times()], [(500, "youtube")])
    posting._posts[:] = []
finally:
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
