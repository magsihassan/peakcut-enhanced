"""Big files sent in pieces: they arrive whole, and nobody can misuse the pieces address.
Usage: test_upload_parts.py <base url of a running test server>"""
import hashlib
import os
PW = "pw-" + os.urandom(6).hex()          # a made-up password, new on every run
import sys
from pathlib import Path

import httpx

B = sys.argv[1]
fails = []


def check(name, ok, extra=""):
    print(("PASS " if ok else "FAIL ") + name + (f"   {extra}" if extra else ""))
    if not ok:
        fails.append(name)


def user(email):
    c = httpx.Client(base_url=B, headers={"Origin": B}, timeout=120)
    c.post("/api/auth/signup", json={"email": email, "password": PW, "name": "U"})
    return c


a, b = user("pieces-a@example.com"), user("pieces-b@example.com")
# uploading needs a confirmed email; the test server sends no email, so the two accounts are confirmed in its database
sys.path.insert(0, os.getcwd())
import time                                    # noqa: E402

import sqlalchemy as sa                        # noqa: E402

from studio import db                          # noqa: E402

db.init()
with db.engine.begin() as cn:
    for (uid,) in cn.execute(sa.select(db.users.c.id).where(db.users.c.email.like("pieces-%"))).all():
        cn.execute(db.email_ok.insert().values(user_id=uid, verified_at=time.time()))
st = a.get("/api/status").json()
part_mb = st["upload_part_mb"]
data = os.urandom(int(part_mb * 1024 * 1024 * 2.4))            # two full pieces and a shorter last one
H = {"Content-Type": "application/octet-stream"}

s = a.post("/api/upload/start", json={"name": "big video.mp4", "size": len(data), "options": {"max_clips": 2}, "creator": ""}).json()
check("a big file is split into pieces", s.get("parts") == 3, str(s))
part = s["part"]
piece = lambda i: data[i * part:(i + 1) * part]                # noqa: E731
check("someone else cannot add to my upload", b.put(f"/api/upload/{s['id']}/0", content=piece(0), headers=H).status_code == 404)
check("a piece of the wrong size is refused", a.put(f"/api/upload/{s['id']}/0", content=piece(0)[:-5], headers=H).status_code == 400)
check("a piece number that does not exist is refused", a.put(f"/api/upload/{s['id']}/9", content=b"x", headers=H).status_code == 400)
for i in (2, 0):
    check(f"piece {i + 1} is accepted", a.put(f"/api/upload/{s['id']}/{i}", content=piece(i), headers=H).status_code == 200)
r = a.post(f"/api/upload/{s['id']}/finish", json={})
check("joining before every piece has arrived is refused", r.status_code == 409)
a.put(f"/api/upload/{s['id']}/1", content=piece(1), headers=H)
a.put(f"/api/upload/{s['id']}/1", content=piece(1), headers=H)   # sent again after a retry: still one piece
check("someone else cannot finish my upload", b.post(f"/api/upload/{s['id']}/finish", json={}).status_code == 404)
r = a.post(f"/api/upload/{s['id']}/finish", json={})
job = r.json()
check("the pieces are joined into a video", r.status_code == 200 and bool(job.get("id")), r.text[:120])
check("finishing twice does not make a second video", a.post(f"/api/upload/{s['id']}/finish", json={}).status_code == 404)
data_dir = os.environ.get("PEAKCUT_DATA")
if data_dir and job.get("id"):
    src = list(Path(data_dir).glob(f"users/*/jobs/{job['id']}/source.mp4"))
    check("the file arrived byte for byte", bool(src) and hashlib.sha256(src[0].read_bytes()).hexdigest() == hashlib.sha256(data).hexdigest())
    check("no pieces are left behind", not list(Path(data_dir).glob("tmp/uploads/up-*")))
check("someone else does not see my video", all(j["id"] != job.get("id") for j in b.get("/api/jobs").json()))
limit = st["max_upload_mb"] * 1024 * 1024
check("a file over the limit is refused before anything is sent", a.post("/api/upload/start", json={"name": "x.mp4", "size": limit + 1}).status_code == 413)
check("a file that is not a video is refused", a.post("/api/upload/start", json={"name": "x.exe", "size": 5000}).status_code == 400)
check("a made-up size is refused", a.post("/api/upload/start", json={"name": "x.mp4", "size": -4}).status_code == 400)
check("without signing in nothing can be started", httpx.post(B + "/api/upload/start", json={"name": "x.mp4", "size": 10}, headers={"Origin": B}).status_code == 401)
big = a.put(f"/api/upload/{'0' * 24}/0", content=b"x" * ((part_mb + 9) * 1024 * 1024), headers=H)
check("an oversized request to the pieces address is cut off", big.status_code == 413, str(big.status_code))
c = a.post("/api/upload/start", json={"name": "y.mp4", "size": 1000}).json()
check("an upload can be cancelled", a.delete(f"/api/upload/{c['id']}").status_code == 200 and a.put(f"/api/upload/{c['id']}/0", content=b"x" * 1000, headers=H).status_code == 404)

# ---- gameplay videos (to play under clips): sent the same way, kept in the person's own gameplay list
import subprocess, tempfile                    # noqa: E401,E402
tmp = Path(tempfile.mkdtemp(prefix="pc-game-"))
clip_file = tmp / "parkour.mp4"
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=6", "-c:v", "libx264",
                "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(clip_file)], check=True)
vid = clip_file.read_bytes()


def send_game(who, name, body):
    s = who.post("/api/upload/start", json={"name": name, "size": len(body), "for": "gameplay"}).json()
    for i in range(s["parts"]):
        who.put(f"/api/upload/{s['id']}/{i}", content=body[i * s["part"]:(i + 1) * s["part"]], headers=H)
    return who.post(f"/api/upload/{s['id']}/finish", json={})


jobs_before = len(a.get("/api/jobs").json())
r = send_game(a, "Fortnite parkour.mp4", vid)
check("a gameplay video is added", r.status_code == 200 and r.json().get("name") == "Fortnite parkour.mp4", r.text[:200])
check("...it is listed", [v["name"] for v in a.get("/api/gameplay").json()["videos"]] == ["Fortnite parkour.mp4"])
check("...and no video is made to clip from it", len(a.get("/api/jobs").json()) == jobs_before)
check("someone else does not see my gameplay videos", b.get("/api/gameplay").json()["videos"] == [])
r = send_game(a, "fake.mp4", os.urandom(20000))
check("a file that isn't a video is refused as gameplay", r.status_code == 400 and "no video" in r.text, r.text[:200])
check("...and nothing is left of it", len(a.get("/api/gameplay").json()["videos"]) == 1 and not list(Path(os.environ.get("PEAKCUT_DATA", tmp)).glob("tmp/uploads/up-*")))
st_r = a.get("/api/gameplay/Fortnite parkour.mp4/strip")
check("pictures of my gameplay video come with its length", st_r.status_code == 200 and st_r.headers.get("content-type") == "image/jpeg"
      and abs(float(st_r.headers.get("x-length", 0)) - 6.0) < 0.2, f"{st_r.status_code} {dict(st_r.headers)}")
check("someone else cannot see pictures of my gameplay video", b.get("/api/gameplay/Fortnite parkour.mp4/strip").status_code == 404)
check("someone else cannot remove my gameplay video", b.delete("/api/gameplay/Fortnite parkour.mp4").status_code == 404)
check("a name reaching outside the folder is refused", a.delete("/api/gameplay/..%2Fjob.json").status_code == 404)
check("I can remove it", a.delete("/api/gameplay/Fortnite parkour.mp4").status_code == 200 and a.get("/api/gameplay").json()["videos"] == [])
import shutil                                  # noqa: E402
shutil.rmtree(tmp, ignore_errors=True)

# ---- new: the caption fonts for the live look, and the best times to post
f = a.get("/api/fonts/Anton-Regular.ttf")
check("the caption fonts are sent to the live look", f.status_code == 200 and len(f.content) > 10000)
check("...and nothing else from that folder", a.get("/api/fonts/OFL-anton.txt").status_code == 404)
bt = a.get("/api/best-times")
check("the best times start from my own posted clips (none yet)", bt.status_code == 200 and bt.json() == {"posts": []}, bt.text[:100])
check("...and need signing in", httpx.get(B + "/api/best-times").status_code == 401)

# ---- new: sound effects, built in and of one's own
import subprocess                              # noqa: E402
import tempfile                                # noqa: E402
sd = Path(tempfile.mkdtemp(prefix="pc-snd-"))
sl = a.get("/api/sounds")
lib = sl.json().get("sounds", []) if sl.status_code == 200 else []
check("there are more than two dozen built-in sound effects", len([x for x in lib if x["group"] != "Yours"]) > 24, str(len(lib)))
w = a.get("/api/sounds/boom.wav")
check("a sound effect can be listened to", w.status_code == 200 and w.content[:4] == b"RIFF")
check("...and a made-up one can't", a.get("/api/sounds/nope.wav").status_code == 404)
mp3 = sd / "my laugh.mp3"
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=600:d=2", str(mp3)], check=True)
up = a.post("/api/sounds", files={"file": ("my laugh.mp3", mp3.read_bytes(), "audio/mpeg")})
k = up.json()["sound"]["k"] if up.status_code == 200 else ""
check("I can add a sound of my own", up.status_code == 200 and k.startswith("own-") and up.json()["sound"]["name"] == "my laugh", up.text[:200])
check("...it is in my list", any(x["k"] == k for x in a.get("/api/sounds").json()["sounds"]))
check("...someone else can't hear it", b.get(f"/api/sounds/{k}.wav").status_code == 404)
check("...nor see it in their list", not any(x["k"] == k for x in b.get("/api/sounds").json()["sounds"]))
check("a file that isn't a sound is refused", a.post("/api/sounds", files={"file": ("x.txt", b"hello", "text/plain")}).status_code == 400)
check("...and so is one with no sound in it",
      a.post("/api/sounds", files={"file": ("not.mp3", b"not really a sound" * 20, "audio/mpeg")}).status_code == 400)
check("someone else can't remove it", b.delete(f"/api/sounds/{k}").status_code == 404)
check("I can remove it", a.delete(f"/api/sounds/{k}").status_code == 200 and a.get(f"/api/sounds/{k}.wav").status_code == 404)
shutil.rmtree(sd, ignore_errors=True)

print("\n%d failed" % len(fails) if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
