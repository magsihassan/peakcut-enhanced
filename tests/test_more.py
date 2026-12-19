"""New: YouTube's "Most replayed" graph for finding clips, four more caption styles (karaoke, pop-in, typewriter,
keywords only), and speaker colours.

Runs against the code directly, with its own empty data folder. Nothing is downloaded and no AI is asked. The real
speaker models are only tried if they are already on this computer (PEAKCUT_MODELS pointing at a folder that has
them) and Windows can speak in two voices; otherwise that one part says SKIP."""
import os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-more-"); os.environ["DATABASE_URL"] = ""
os.environ.update(PEAKCUT_AI_KEY="", PEAKCUT_AI_MODELS="")
sys.path.insert(0, ".")
import numpy as np
from PIL import Image
from studio import brain, jobs, media, render, speakers
fails = []
def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)

work = Path(tempfile.mkdtemp(prefix="pc-more-work-"))


def frame_at(path, t):
    png = work / "f.png"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1", str(png)], check=True)
    return Image.open(png).convert("L")


def lit(path, t):
    """How much caption is showing: bright pixels in the band where captions sit, on a black video."""
    im = frame_at(path, t)
    band = np.asarray(im.crop((0, int(im.height * 0.62), im.width, int(im.height * 0.82))), dtype=float)
    return float((band > 128).mean())


try:
    # ---- 1. YouTube's "Most replayed" graph
    got = media.replays_of({"heatmap": [{"start_time": 0, "end_time": 1, "value": 0.2},
                                        {"start_time": 1, "end_time": 2, "value": "x"},
                                        {"start_time": 2, "end_time": 1, "value": 0.5},
                                        {"start_time": 3, "end_time": 4, "value": 1.7}]})
    check("the graph is read, and broken points are left out", got, [[0.0, 1.0, 0.2], [3.0, 4.0, 1.0]])
    check("a video without the graph has none", media.replays_of({"heatmap": None}), [])
    graph = [[t, t + 2, 1.0 if 120 <= t < 130 else 0.8 if 118 <= t < 120 else 0.2] for t in range(0, 200, 2)]
    peaks = brain.replay_peaks(graph)
    check("the most replayed stretch is found, its parts joined", peaks, [(118, 130)])
    check("a flat graph has no peak worth following", brain.replay_peaks([[t, t + 2, 0.3] for t in range(0, 40, 2)]), [])
    # Real graphs start at the top (everyone sees the first seconds) and slope down as viewers leave.
    slope = [[t, t + 2, round(1.0 if t == 0 else 0.7 - t / 400, 3)] for t in range(0, 200, 2)]
    check("the start of a video, and the slope of viewers leaving, are not taken for a replayed part",
          brain.replay_peaks(slope), [])
    bump = [[s, e, round(v + (0.2 if 140 <= s < 146 else 0), 3)] for s, e, v in slope]
    check("...but a bump on that slope is", brain.replay_peaks(bump), [(140, 146)])
    words = [{"w": f"word{i}" + ("." if i % 8 == 7 else ""), "s": i * 0.5, "e": i * 0.5 + 0.4} for i in range(400)]
    lines = brain.make_lines(words, None, peaks=peaks)
    flagged = [l for l in lines if l["replayed"]]
    check("the lines inside the most replayed stretch are marked, and only those",
          (bool(flagged), all(l["s"] < 130 and l["e"] > 118 for l in flagged),
           all(l["replayed"] for l in lines if l["s"] < 130 and l["e"] > 118)), (True, True, True))
    check("...and the AI is told which they are", brain._fmt(lines).count("(REPLAYED)"), len(flagged))
    check("...and what that means", "(REPLAYED)" in brain.HEAD and "Most replayed" in brain.HEAD, True)
    db = np.full(200, -30.0)
    db[40] = -4.0                                    # one loud moment, far from the replayed part
    found, ai = brain.find_clips(words, db, 200, max_clips=1, min_len=15, max_len=30, log=lambda m: None, replays=graph)
    check("with no AI, the most replayed stretch is clipped first", (len(found), found[0]["start"] < 124 < found[0]["end"]),
          (1, True))
    check("...the clip says so", (found[0].get("replayed"), found[0]["title"]), (True, "Most replayed"))
    check("...and so does the note", "Most replayed" in ai["note"], True)
    plain, _ai = brain.find_clips(words, db, 200, max_clips=1, min_len=15, max_len=30, log=lambda m: None)
    check("without the graph, it is the loudest moment, as before", (plain[0]["start"] < 40 < plain[0]["end"],
          "replayed" in plain[0]), (True, False))

    # ---- 2. four more caption styles
    new = ("karaoke", "pop", "typewriter", "keywords")
    check("the new caption styles are there", all(k in render.STYLES for k in new), True)
    check("...and can be chosen", [jobs.clean_options({"style": k})["style"] for k in new], list(new))
    check("...the editor's live look knows how each moves", render.live_look_specs()["caps"]["keywords"]["anim"], "keywords")
    cw = [{"w": "this", "s": 0.5, "e": 0.8}, {"w": "is", "s": 0.8, "e": 1.0}, {"w": "absolutely", "s": 1.0, "e": 1.8},
          {"w": "insane", "s": 1.8, "e": 2.6}, {"w": "look", "s": 3.0, "e": 3.4}, {"w": "at", "s": 3.4, "e": 3.5},
          {"w": "that", "s": 3.5, "e": 4.2}]
    ass = {k: render.build_ass(cw, 0, 5, "", k, ["insane"], 300, 1380) for k in new}
    caps = {k: [ln for ln in v.splitlines() if ",Cap," in ln] for k, v in ass.items()}
    check("karaoke: each word fills with colour as it is said", "\\kf" in ass["karaoke"] and "\\2c&H" in ass["karaoke"], True)
    check("pop-in: nothing shows before the first word is said",
          min(render._ts(0.5) <= ln.split(",")[1] for ln in caps["pop"]), True)
    check("...then each word pops in", "\\fscx30" in ass["pop"], True)
    check("typewriter: letters appear one at a time", ("\\2a&HFF&" in ass["typewriter"],
          len(re.findall(r"\{\\ko\d+\}", ass["typewriter"])) == sum(len(w["w"]) for w in cw)), (True, True))
    shown = {re.sub(r"\{[^}]*\}", "", ln.split(",,0,0,0,,", 1)[1]) for ln in caps["keywords"]}
    check("keywords only: one word from each line, the one that matters", ("INSANE" in shown, "IS" in shown,
          "ABSOLUTELY" in shown), (True, False, True))
    check("...a word the AI marked wins over a longer one", render._keyword(
        [{"w": "unbelievable"}, {"w": "wow"}], ["UNBELIEVABLE", "WOW"], {"wow"}), 1)
    black = work / "black.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=1280x720:r=30:d=5", "-f", "lavfi",
                    "-i", "sine=f=300:d=5", "-t", "5", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(black)], check=True)
    render.install_fonts()
    seen = {}
    for k in new:
        render.render_clip(black, work, k, {"start": 0, "end": 5, "hook": "", "layout": "crop", "style": k,
                                            "highlight_words": ["insane"]}, cw, 1280, 720, draft=True)
        seen[k] = {t: lit(work / f"{k}.mp4", t) for t in (0.3, 0.6, 0.7, 1.1, 1.15, 1.7)}
    check("made: karaoke shows the whole line from its first word (pop-in only that word)",
          seen["karaoke"][0.7] > seen["pop"][0.7] * 2, True)
    check("made: pop-in shows nothing until the first word, then the word", (seen["pop"][0.3] < 0.001, seen["pop"][0.7] > 0.003),
          (True, True))
    check("made: typewriter has typed more of the word as it goes", seen["typewriter"][1.1] < seen["typewriter"][1.7] * 0.85, True)
    check("made: keywords only waits for the key word", (seen["keywords"][0.7] < 0.001, seen["keywords"][1.15] > 0.01), (True, True))

    # ---- 3. speaker colours
    check("speaker colours are off unless switched on", jobs.DEFAULTS["speakers"], False)
    tw = [{"w": "a", "s": 0.0, "e": 0.4}, {"w": "b", "s": 0.5, "e": 0.9}, {"w": "c", "s": 2.0, "e": 2.4},
          {"w": "d", "s": 3.05, "e": 3.3}, {"w": "e", "s": 5.0, "e": 5.4}]
    segs = [(0.0, 1.0, 3), (1.9, 3.0, 7), (4.8, 6.0, 3)]
    tagged = speakers.tag(tw, segs)
    check("each word gets who said it, the first voice heard as person 0", [w["spk"] for w in tagged], [0, 0, 1, 1, 0])
    check("one voice only: the words stay as they were", speakers.tag(tw, [(0, 9, 5)]), tw)
    check("more people than colours: they share", max(w["spk"] for w in speakers.tag(
        [{"w": str(i), "s": i, "e": i + 0.5} for i in range(6)], [(i, i + 0.9, i) for i in range(6)])), speakers.MOST - 1)
    sw = [dict(w, spk=i % 2) for i, w in enumerate(cw)]
    sa = render.build_ass(sw, 0, 5, "", "bounce", [], 300, 1380)
    check("the second person's words are drawn in their own colour",
          (bool(re.search(r"\\c&HFFC94D&[^}]*\}IS\b", sa)), bool(re.search(r"\\c&HFFC94D&[^}]*\}THIS\b", sa))), (True, False))
    calls = []

    def fake(src, a, b):
        calls.append((a, b))
        return [(a, a + 2.0, 0), (a + 2.5, b, 1)]
    real_find, speakers.find = speakers.find, fake
    try:
        job = {"id": "j1", "user": "u_more", "duration": 30.0}
        clip = {"id": "c1", "start": 10.0, "end": 16.0}
        near = [{"w": "x", "s": 0.5, "e": 0.9}, {"w": "y", "s": 4.0, "e": 4.4}]      # in the video's own time, minus 10
        out = jobs._with_speakers(job, clip, "src.mp4", 10.0, near)
        check("who speaks when is worked out for the clip and kept with it",
              (clip["spk"]["for"], clip["spk"]["segs"][1][2], [w.get("spk") for w in out]), ([10.0, 16.0], 1, [0, 1]))
        jobs._with_speakers(job, clip, "src.mp4", 10.0, near)
        check("...so a re-make doesn't work it out again", len(calls), 1)
        clip2 = {"id": "c2", "start": 0.0, "end": 6.0}

        def broken(*_a):
            raise RuntimeError("no internet")
        speakers.find = broken
        check("if it can't be worked out, the clip is still made, in the usual colours",
              (jobs._with_speakers(job, clip2, "src.mp4", 0.0, near), "spk" in clip2), (near, False))
    finally:
        speakers.find = real_find
    if speakers.ready() and os.name == "nt":
        talk = work / "talk.wav"
        ps = ("Add-Type -AssemblyName System.Speech; $v=@('Microsoft David Desktop','Microsoft Zira Desktop'); "
              "$t=@('Did you see that play? I could not believe he jumped off the roof like that.',"
              "'Honestly that was the craziest thing I have seen all week, no way he survived.',"
              "'He landed right on the car and just kept running away from the police.',"
              "'I am clipping that right now, everyone needs to see this moment.'); "
              f"for($i=0;$i -lt 4;$i++){{$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;$s.SelectVoice($v[$i%2]);"
              f"$s.SetOutputToWaveFile('{work}\\p'+$i+'.wav');$s.Speak($t[$i]);$s.Dispose()}}")
        made = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
        if made.returncode == 0 and all((work / f"p{i}.wav").is_file() for i in range(4)):
            subprocess.run(["ffmpeg", "-y", "-v", "error"] + sum((["-i", str(work / f"p{i}.wav")] for i in range(4)), []) +
                           ["-filter_complex", "".join(f"[{i}:a]aresample=16000,apad=pad_dur=0.4[a{i}];" for i in range(4)) +
                            "[a0][a1][a2][a3]concat=n=4:v=0:a=1", "-ac", "1", "-ar", "16000", str(talk)], check=True)
            import soundfile as sf
            audio, _sr = sf.read(str(talk), dtype="float32")
            found = speakers.find_in(audio)
            by_turn = []
            for a, b, k in found:
                if not by_turn or by_turn[-1] != k:
                    by_turn.append(k)
            check("real voices: two people told apart, taking turns", by_turn, [0, 1, 0, 1])
        else:
            print("SKIP real voices: Windows couldn't speak in two voices here")
    else:
        print("SKIP real voices: the speaker models aren't on this computer (they download the first time they're used)")
finally:
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(os.environ["PEAKCUT_DATA"], ignore_errors=True)

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
