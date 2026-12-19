"""Professional touches: hide jump cuts, slow motion on the big moment, colour looks, shake and flash, captions that
react to the voice, callouts, sound effects, voice clean-up, bleeped swearing, a cold open, a seamless loop, a
progress bar and an end card.

Each is off unless switched on. Runs against the code directly, with its own empty data folder; the AI is stood in
for, and nothing is downloaded."""
import json, os, shutil, subprocess, sys, tempfile
from pathlib import Path
from unittest.mock import patch
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-pro-"); os.environ["DATABASE_URL"] = ""
os.environ.update(PEAKCUT_AI_KEY="", PEAKCUT_AI_MODELS="")
sys.path.insert(0, ".")
import numpy as np
from studio import brain, jobs, polish, render
fails = []
def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)

work = tempfile.mkdtemp(prefix="pc-pro-work-")


def talk_file(name):
    """Ten seconds: talking 0-3 s, nothing 3-6 s, talking 6-10 s with a loud bang at 7 s."""
    path = os.path.join(work, name)
    tone = "0.3*sin(2*PI*440*t)*(lt(t,3)+between(t,6,10))+0.95*sin(2*PI*90*t)*between(t,7,7.4)"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30",
                    "-f", "lavfi", "-i", f"aevalsrc='{tone}|{tone}':s=44100:d=10", "-t", "10",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", path], check=True)
    return path


def length_of(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True).stdout.strip()
    return float(out or 0)


WORDS = [{"w": "that", "s": 0.3, "e": 0.6}, {"w": "was", "s": 0.6, "e": 0.9}, {"w": "so", "s": 0.9, "e": 1.1},
         {"w": "funny", "s": 1.1, "e": 1.6}, {"w": "honestly", "s": 1.7, "e": 2.6},
         {"w": "then", "s": 6.1, "e": 6.4}, {"w": "the", "s": 6.4, "e": 6.5}, {"w": "fucking", "s": 6.6, "e": 7.0},
         {"w": "explosion", "s": 7.0, "e": 7.6}, {"w": "killed", "s": 7.7, "e": 8.0}, {"w": "everyone", "s": 8.0, "e": 8.6},
         {"w": "lol", "s": 8.7, "e": 9.2}]

try:
    # ---- the options
    check("every touch is off unless switched on", all(jobs.DEFAULTS[k] is False for k in polish.EXTRA_KEYS), True)
    check("...and the colour is left as it is", jobs.DEFAULTS["look"], "")
    check("a known look is kept", jobs.clean_options({"look": "cinematic"}), {"look": "cinematic"})
    check("an unknown look is ignored", jobs.clean_options({"look": "sepia"}), {"look": ""})
    check("a new clip gets its video's touches", jobs.effects_of({"sfx": True, "look": "vibrant"}),
          lambda e: e["sfx"] is True and e["look"] == "vibrant" and e["loop"] is False)

    # ---- the edit: pieces in order, each at its speed
    tl = polish.Timeline(10, cuts=[(3.0, 6.0)], teaser=(7.0, 8.5), ramp=(7.2, 8.2))
    check("the teaser plays first, then the clip without the cut part", [(a, b, sp, k) for a, b, sp, o, k in tl.segs],
          [(7.0, 8.5, 1.0, "teaser"), (0.0, 3.0, 1.0, "main"), (6.0, 7.2, 1.0, "main"), (7.2, 8.2, 0.5, "main"),
           (8.2, 10.0, 1.0, "main")])
    check("...the slowed part takes twice as long", tl.dur, 1.5 + 3 + 1.2 + 2 + 1.8)
    check("the jump cuts are where the picture jumps (not where it slows)", tl.joins, [1.5, 4.5])
    check("a moment in the teaser is shown twice", tl.at(7.1), [0.1, 5.6])
    check("...and in the clip itself once", tl.main(7.1), 5.6)
    check("a moment in a cut part isn't shown", (tl.at(4.0), tl.main(4.0)), ([], None))
    placed = tl.words([{"w": "boom", "s": 7.5, "e": 7.7}, {"w": "gone", "s": 4.0, "e": 4.3}])
    check("words follow the edit: in the teaser, then slowed", [(w["w"], w["s"], w["e"]) for w in placed],
          [("boom", 0.5, 0.7), ("boom", 6.3, 6.7)])
    check("the clip between jump cuts", tl.stretches(), [(0.0, 1.5), (1.5, 4.5), (4.5, tl.dur)])
    check("nothing asked: the edit is the clip as it is", polish.Timeline(10).plain, True)

    # ---- choosing moments
    lv = np.full(100, -20.0); lv[70:74] = -2.0
    check("the biggest moment is the bang", polish.biggest_moment(lv, 10), lambda m: 6.9 <= m <= 7.3)
    check("slow motion goes around it", polish.ramp_for(lv, 10, []), lambda r: r and r[0] < 7.2 < r[1])
    check("...but not if it was cut out", polish.ramp_for(lv, 10, [(6.5, 8.0)]), None)
    check("no stand-out moment: nothing slowed", polish.ramp_for(np.full(100, -20.0), 10, []), None)
    check("without the AI, the teaser is the words around the biggest moment",
          polish.teaser_near(WORDS, 7.1, 10), lambda t: t and t[0] <= 6.6 and t[1] >= 8.0)
    check("a teaser at the very start is pointless", polish.teaser_near(WORDS, 1.0, 10), None)
    check("the AI's teaser is moved onto whole words", polish.snap_teaser(WORDS, 6.7, 7.5, 10), (6.3, 8.15))
    check("...and one that is nonsense is dropped", polish.snap_teaser(WORDS, 5, 2, 10), None)

    # ---- swearing
    check("swear words are found", [polish.is_swear(w) for w in ("fucking", "Bullshit!", "motherfucker", "bitch", "assholes")],
          [True] * 5)
    check("...and ordinary words are left alone", [polish.is_swear(w) for w in ("class", "assassin", "cocktail", "Dickens", "shitake" if False else "ship")],
          [False] * 5)
    check("a bleeped word shows its first letter", [polish.masked(w) for w in ("fucking,", "Shit!")], ["f******,", "S***!"])

    # ---- captions that react to the voice
    lv2 = np.full(100, -30.0); lv2[66:76] = -8.0
    marked = polish.mark_loud(WORDS, lv2)
    check("the shouted words are marked", [w["w"] for w in marked if w.get("loud")], ["fucking", "explosion"])
    ass = render.build_ass(marked, 0, 10, "hi", "bounce", [], 300, 1380)
    check("...and drawn bigger, in red, with a shake", "\\c&H3030FF&" in ass and "\\frz5" in ass, True)

    # ---- drawn on top
    check("a flash is a white frame that fades", "\\c&HFFFFFF&" in render.flash_events([2.0])[0] and "\\fad(0,190)" in render.flash_events([2.0])[0], True)
    co = render.callout_events([(2.0, "wait for it")], 900)
    check("a callout is a label, its box and an arrow", (len(co), "WAIT FOR IT" in co[1], "\\move(" in co[2]), (3, True, True))
    pb = render.progress_events(12.5)
    check("the progress bar fills over the whole clip", "\\t(0,12500,\\clip(0,0,1080,12))" in pb[1], True)
    ec = render.endcard_events(20, "follow for more", "summit1g")
    check("the end card is the last moments, with the creator's name", ("0:00:18.20" in ec[0], "FOLLOW FOR MORE" in ec[1], "@summit1g" in ec[2]),
          (True, True, True))
    check("extra lines are drawn with the captions", "WAIT FOR IT" in render.build_ass([], 0, 5, "x", "bounce", [], 300, 1380, extra=co), True)

    # ---- the picture
    f = render._zoom_filter({"moments": [], "alt": [(2.0, 4.0)], "shakes": [5.0]}, 1080, 1920, 30)
    check("jump cuts hidden: every other part closer, and shakes move the frame",
          "between((in/30),2.000,3.999)" in f and "sin(2*PI*17" in f, True)
    check("a look is a colour filter", (polish.look_filter("vibrant")[:3], polish.look_filter("cinematic")[:6], polish.look_filter("")),
          ("eq=", "curves", ""))
    check("auto fix lifts a dark clip, and leaves a bright one", (polish.look_filter("auto", 50), polish.look_filter("auto", 140)),
          lambda t: "gamma=1.41" in t[0] and "gamma=1.0:" in t[1])

    # ---- sound
    fxw = Path(work) / "fx.wav"
    check("sound effects are made and placed on one track",
          polish.fx_track(fxw, 6, whooshes=[1.0], booms=[2.0], risers_to=[4.5], beeps=[(5.0, 5.4)]) and fxw.is_file(), True)
    import soundfile as sf
    sound, sr = sf.read(str(fxw))
    loudest = lambda a, b: float(np.abs(sound[int(a * sr): int(b * sr)]).max())         # noqa: E731
    check("...a whoosh at the cut, a boom on the hit, quiet in between",
          (loudest(0.85, 1.15) > 0.2, loudest(2.0, 2.3) > 0.5, loudest(2.95, 3.0) < 0.2), (True, True, True))
    check("no effects: no track", polish.fx_track(Path(work) / "none.wav", 3), False)

    # ---- a real clip with everything on
    src = Path(talk_file("talk.mp4"))
    render.install_fonts()
    allon = {k: True for k in polish.EXTRA_KEYS}
    clip = {"start": 0, "end": 10, "hook": "BIG BANG", "layout": "blur", "look": "cinematic", "handle": "someone",
            "highlight_words": ["killed"], "skip": [[4.0, 5.0]], **allon}
    out = render.render_clip(src, Path(work) / "out", "all", clip, WORDS, 1280, 720)
    made = Path(work) / "out" / "all.mp4"
    fx = render._extras(src, clip, 0, 10, WORDS, WORDS, 300, 1380)
    check("a clip with every touch on is made", made.is_file(), True)
    check("...as long as its edit says (teaser + slowed moment - cut part)", abs(length_of(made) - fx["dur"]) < 0.25, True)
    check("...it opens on the teaser", fx["tl"].segs[0][4], "teaser")
    check("...it bleeps, and the captions are starred", ("F******" in (Path(work) / "out" / "all.ass").read_text(encoding="utf-8"),
                                                       bool(fx["mutes"])), (True, True))
    # ---- new: three ways to hide swearing; the captions are starred in all of them
    check("swearing is beeped unless asked otherwise", (jobs.DEFAULTS["bleep_how"], polish.bleep_how({}),
          polish.bleep_how({"bleep_how": "nonsense"})), ("beep", "beep", "beep"))
    check("the choice is kept from the options, and nonsense is turned back into a beep",
          (jobs.clean_options({"bleep_how": "mute"})["bleep_how"], jobs.clean_options({"bleep_how": "x"})["bleep_how"],
           jobs.effects_of({"bleep": True, "bleep_how": "text"})["bleep_how"]), ("mute", "beep", "text"))
    check("...and changed in a clip's editor", jobs._changed({"user": "u_t", "width": 1280, "height": 720},
          {"id": "c1", "start": 0, "end": 10}, {"bleep_how": "mute"})["bleep_how"], "mute")
    check("a muted word fades out and back in, with no click", polish.mute_filter([(1.0, 1.5)]),
          "asetnsamples=n=128:p=0,volume=volume='clip((abs(t-1.250)-0.250)/0.02,0,1)':eval=frame")
    swore = (6.67, 6.93)                         # inside the sworn word, clear of the bang that follows it
    near = (6.12, 6.38)                          # talking just before it
    heard = {}
    for how in ("beep", "mute", "text"):
        render.render_clip(src, Path(work) / "out", f"sw-{how}", {"start": 0, "end": 10, "hook": "x", "layout": "crop",
                           "bleep": True, "bleep_how": how}, WORDS, 1280, 720)
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(Path(work) / "out" / f"sw-{how}.mp4"), "-ac", "1", "-ar", "8000",
                              "-f", "s16le", "-"], capture_output=True).stdout
        a = np.frombuffer(raw, dtype=np.int16).astype(float) / 32768
        part = lambda r: a[int(r[0] * 8000): int(r[1] * 8000)]                       # noqa: E731
        spec = np.abs(np.fft.rfft(part(swore)))
        heard[how] = (float(np.sqrt(np.mean(part(swore) ** 2))), float(np.sqrt(np.mean(part(near) ** 2))),
                      float(np.fft.rfftfreq(len(part(swore)), 1 / 8000)[int(np.argmax(spec))]),
                      "F******" in (Path(work) / "out" / f"sw-{how}.ass").read_text(encoding="utf-8").replace("f******", "F******"))
    check("beep: a beep where the word was", (round(heard["beep"][2] / 50) * 50, heard["beep"][0] > 0.05), (1000, True))
    check("mute: silence where the word was, the talking around it untouched",
          (heard["mute"][0] < heard["mute"][1] * 0.05, heard["mute"][1] > 0.05), (True, True))
    check("captions only: the word is heard as it was", (round(heard["text"][2] / 20) * 20, heard["text"][0] > heard["text"][1] * 0.5),
          (440, True))
    check("...and the captions are starred in all three", [heard[k][3] for k in ("beep", "mute", "text")], [True] * 3)
    # new: muffled. On a sound with every pitch in it (noise), the word keeps its low end and loses its high end.
    hiss = os.path.join(work, "hiss.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30", "-f", "lavfi",
                    "-i", "anoisesrc=d=10:c=white:a=0.3:r=44100", "-t", "10", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", hiss], check=True)
    render.render_clip(Path(hiss), Path(work) / "out", "sw-muffle", {"start": 0, "end": 10, "hook": "x", "layout": "crop",
                       "bleep": True, "bleep_how": "muffle"}, WORDS, 1280, 720)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(Path(work) / "out" / "sw-muffle.mp4"), "-ac", "1", "-ar", "16000",
                          "-f", "s16le", "-"], capture_output=True).stdout
    a = np.frombuffer(raw, dtype=np.int16).astype(float) / 32768

    def bands(r):
        seg = a[int(r[0] * 16000): int(r[1] * 16000)]
        p, hz = np.abs(np.fft.rfft(seg)) ** 2, np.fft.rfftfreq(len(seg), 1 / 16000)
        return float(p[hz < 250].sum()), float(p[hz > 1500].sum())

    (lo_w, hi_w), (lo_n, hi_n) = bands(swore), bands(near)
    check("muffle: the word loses its high end", hi_w < hi_n * 0.02, True)
    check("...but is still heard, low and dull", lo_w > lo_n * 0.4, True)
    check("...and the choice is kept", jobs.clean_options({"bleep_how": "muffle"})["bleep_how"], "muffle")
    check("...with the progress bar, the callout and the end card drawn",
          all(x in (Path(work) / "out" / "all.ass").read_text(encoding="utf-8") for x in ("\\clip(0,0,0,12)", "WAIT FOR IT", "FOLLOW FOR MORE")), True)
    a_streams = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name", "-of", "csv=p=0",
                                str(made)], capture_output=True, text=True).stdout.split()
    check("...and it has its sound", a_streams, ["aac"])
    # Joining many pieces of 44.1 kHz sound used to leave a tangle of tiny packets and one 2-second packet at the
    # start, which made the Windows player stutter for the first seconds. Every packet must be a whole AAC frame.
    cuts = render.render_clip(src, Path(work) / "out", "cuts", {"start": 0, "end": 10, "hook": "x", "layout": "crop",
                                                                  "skip": [[1.1, 1.37], [2.03, 2.71], [4.4, 5.13], [8.31, 8.9]]},
                              WORDS, 1280, 720)
    pk = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "packet=duration_time", "-of", "csv=p=0",
                         str(Path(work) / "out" / "cuts.mp4")], capture_output=True, text=True).stdout.split()
    durs = [float(x.strip(",")) for x in pk if x.strip(",")]
    check("a clip with parts cut out has clean sound timing (every packet a whole frame, except the last)",
          all(abs(d - 1024 / 48000) < 0.0005 for d in durs[:-1]) and len(durs) > 100, True)
    for k in polish.EXTRA_KEYS:            # each touch alone also makes a clip
        one = render.render_clip(src, Path(work) / "out", "one", {"start": 0, "end": 10, "hook": "x", "layout": "crop", k: True},
                                 WORDS, 1280, 720, draft=True)
        check(f"'{k}' on its own makes a clip", (Path(work) / "out" / one["file"]).is_file(), True)

    # ---- a choppy webcam (15 fps inside a 60 fps stream) is made smooth
    rng = np.random.default_rng(4)
    choppy, at = [], 0
    while len(choppy) < 240:                      # changes every 4th frame, sometimes 3 or 5 (the webcam's clock drifts)
        gap = int(rng.choice([3, 4, 4, 4, 4, 5]))
        choppy += [float(rng.uniform(1.5, 6))] + [0.15] * (gap - 1)
    check("a webcam that changes every 4th frame is found, even when its rhythm drifts", polish.step_of(choppy), 4)
    check("a smooth picture is left alone", polish.step_of([float(v) for v in rng.uniform(1, 4, 240)]), 1)
    check("a still picture can't be told, so it is left alone", polish.step_of([0.1] * 240), 1)
    g = render._layout_filter("stack", 1920, [0, 0, 300, 170], fps=60, cam_fps=15)
    check("a 15 fps webcam in a 60 fps clip gets its missing frames, before it is enlarged",
          g.index("fps=15,minterpolate=fps=60") < g.index("scale=1080"), True)
    check("...a webcam that keeps up is left as it is", "minterpolate" in render._layout_filter("stack", 1920, [0, 0, 300, 170], fps=30, cam_fps=30), False)
    check("...and so is the game", g.count("minterpolate"), 1)
    cam_src = os.path.join(work, "cam15.mp4")    # a 60 fps video whose webcam corner only moves 15 times a second
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=15", "-f", "lavfi", "-i",
                    "testsrc2=s=1280x720:r=60", "-filter_complex", "[0:v]fps=60[c];[1:v][c]overlay=0:0[v]", "-map", "[v]", "-t", "12",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", cam_src], check=True)
    check("a real 60 fps video with a 15 fps webcam is measured as such", polish.webcam_rate(cam_src, 0, 12, [0, 0, 640, 360], 60), 15.0)
    check("...and its game part as smooth", polish.webcam_rate(cam_src, 0, 12, [640, 360, 640, 360], 60), 0.0)

    # ---- the AI: a teaser line and labels, asked once and kept
    with patch.object(brain.config, "ai_ready", return_value=True), \
         patch.object(brain, "ask_ai", return_value=([{"start": 6.5, "end": 8.0}], "m", 10)):
        check("the AI's teaser line is read", brain.cold_open(WORDS, "t"), (6.5, 8.0))
    with patch.object(brain.config, "ai_ready", return_value=True), \
         patch.object(brain, "ask_ai", return_value=([{"t": 5.5, "text": "wait for it https://x.co"}, {"t": 99, "text": "LATE"},
                                                      {"t": 1, "text": "LOOK"}, {"t": 2, "text": "MORE"}], "m", 10)):
        check("the AI's labels are cleaned, kept inside the clip, at most two", brain.callouts(WORDS, "t", 10),
              [{"t": 5.5, "text": "WAIT FOR IT"}, {"t": 1.0, "text": "LOOK"}])
    check("no AI: nothing is asked", (brain.cold_open(WORDS), brain.callouts(WORDS, dur=10)), (None, None))

    # ---- spelling only: one word back for each word, and only respellings are taken
    sent = ["summit", "is", "recieve", "eleven", "the", "dog"]
    with patch.object(brain, "ask_ai", return_value=(["summit1g", "is", "receive", "11", "the", "great cat"], "m", 10)):
        check("typos and names are corrected; a number or a different word is not taken",
              brain.spell_words(sent, "t"), ["summit1g", "is", "receive", "eleven", "the", "dog"])
    with patch.object(brain, "ask_ai", return_value=(["only", "three", "words"], "m", 10)):
        try:
            brain.spell_words(sent); said = ""
        except RuntimeError as e:
            said = str(e)
        check("an answer that doesn't match word for word is refused (so nothing can move)", "didn't match" in said, True)
    job = {"id": "j", "title": "t", "creator": None, "uploader": "streamer"}
    c = {"id": "c", "start": 20.0, "end": 30.0, "cold_open": True, "callouts": True}
    abs_words = [dict(w, s=w["s"] + 20, e=w["e"] + 20) for w in WORDS]
    with patch.object(brain, "cold_open", return_value=(6.5, 8.0)) as co_ask, \
         patch.object(brain, "callouts", return_value=[{"t": 5.0, "text": "LOOK"}]) as lab_ask:
        jobs._ask_for_edit(job, c, abs_words)
        jobs._ask_for_edit(job, c, abs_words)
        check("asked once for the clip, then kept", (co_ask.call_count, lab_ask.call_count), (1, 1))
    check("...kept in seconds of the video", (c["cold"]["at"], c["labels"]["items"]), ([26.5, 28.0], [{"t": 5.0, "text": "LOOK"}]))

    # ---- the cold open chosen by hand, after PeakCut picked one
    check("a cold open chosen by hand is used as it is", polish.hand_teaser([2.0, 3.5], 10), (2.0, 3.5))
    check("...kept inside the clip", polish.hand_teaser([8.5, 12.0], 10), (8.5, 10.0))
    check("...never longer than the longest", polish.hand_teaser([0.0, 30.0], 40), (0.0, polish.HAND_TEASER[1]))
    check("...and one too short is dropped", polish.hand_teaser([4.0, 4.2], 10), None)
    hand_clip = dict(c, cold_hand=[2.0, 3.0])
    with patch.object(brain, "cold_open") as co_ask:
        jobs._ask_for_edit(job, dict(hand_clip, cold=None), abs_words)
        check("with one chosen by hand, the AI isn't asked for one", co_ask.call_count, 0)
    fx_auto = render._extras(src, {"cold_open": True}, 0, 10, WORDS, WORDS)
    fx_hand = render._extras(src, {"cold_open": True, "cold_hand": [1.0, 2.5]}, 0, 10, WORDS, WORDS)
    check("PeakCut still picks one by itself (the loudest moment, without an AI)", fx_auto["teaser"], lambda t: t and t[0] > 3)
    check("...and the hand-picked one replaces it", (fx_hand["teaser"], fx_hand["tl"].segs[0][:2]), ((1.0, 2.5), (1.0, 2.5)))
    o = render.render_clip(src, Path(work) / "out", "cold", {"start": 0, "end": 10, "hook": "x", "cold_open": True},
                           WORDS, 1280, 720)
    check("the clip says which cold open it used, and how long it plays", (o["teaser"], o["length"]),
          lambda v: v[0] and abs(v[1] - (10 + v[0][1] - v[0][0])) < 0.05)
    check("...and that is how long the clip really is", abs(length_of(Path(work) / "out" / "cold.mp4") - o["length"]) < 0.15)
    jb = {"id": "j", "user": "u_test", "width": 1280, "height": 720, "clips": [], "source": {}}
    base = {"id": "c", "start": 20.0, "end": 45.0, "cold_open": True}
    check("moving the cold open is saved with the clip", jobs._changed(jb, base, {"cold_box": [22.0, 24.5]})["cold_hand"], [22.0, 24.5])
    check("...and 'let PeakCut pick' forgets it", "cold_hand" in jobs._changed(jb, dict(base, cold_hand=[22, 24]), {"cold_box": []}), False)
    for bad, why in (([46.0, 48.0], "part of the clip"), ([22.0, 22.2], "half a second"), ([20.0, 35.0], "at most"), (["a", 2], "isn't valid")):
        try:
            jobs._changed(jb, base, {"cold_box": bad}); said = ""
        except ValueError as e:
            said = str(e)
        check(f"a cold open is refused: {bad}", why in said, True)
    check("trimming the clip so the chosen part falls outside: PeakCut picks one again",
          "cold_hand" in jobs._changed(jb, dict(base, cold_hand=[28.0, 29.5]), {"end": 27.0}), False)
finally:
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
