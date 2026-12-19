"""Turns a time range into a vertical clip: 9:16 layout, bouncy word captions, hook title, cover."""
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import hashlib
import json

from . import config, polish, roman, track
from .media import NO_WINDOW, frame_rate, run

W, H = config.OUT_W, config.OUT_H

# ASS colours are &HBBGGRR. `size` is the ASS font size (line height); _Font turns it into real pixels.
STYLES = {
    "bounce": {"label": "Bounce", "font": "Poppins ExtraBold", "size": 132, "base": "FFFFFF", "active": "00F0FF",
               "strong": "FFFFFF", "outline": 7, "pop": 112, "upper": True, "per": 3},
    "hype": {"label": "Hype", "font": "Anton", "size": 152, "base": "FFFFFF", "active": "3C3CFF",
             "strong": "00D7FF", "outline": 7, "pop": 114, "upper": True, "per": 2},
    "clean": {"label": "Clean", "font": "Poppins ExtraBold", "size": 100, "base": "FFFFFF", "active": "6BD7FF",
              "strong": "FFFFFF", "outline": 5, "pop": 106, "upper": False, "per": 4},
    # new: four more ways for the words to move ("anim"; the three above all "bounce")
    "karaoke": {"label": "Karaoke", "font": "Poppins ExtraBold", "size": 116, "base": "FFFFFF", "active": "00D7FF",
                "strong": "FFFFFF", "outline": 7, "pop": 100, "upper": True, "per": 4, "anim": "karaoke"},
    "pop": {"label": "Pop-in", "font": "Anton", "size": 150, "base": "FFFFFF", "active": "00F0FF",
            "strong": "00F0FF", "outline": 8, "pop": 118, "upper": True, "per": 3, "anim": "pop"},
    "typewriter": {"label": "Typewriter", "font": "Archivo Black", "size": 96, "base": "FFFFFF", "active": "FFFFFF",
                   "strong": "6BD7FF", "outline": 6, "pop": 100, "upper": False, "per": 5, "anim": "type"},
    "keywords": {"label": "Keywords only", "font": "Anton", "size": 230, "base": "FFFFFF", "active": "00D7FF",
                 "strong": "00D7FF", "outline": 10, "pop": 116, "upper": True, "per": 3, "anim": "keywords"},
}
# Words that are never the one word shown by "Keywords only".
SMALL_WORDS = set("a an and are as at be but by do for from had has have he her his i if in is it its i'm just like me "
                  "my no not of oh on or our she so that the then there they this to up us was we were what when who will "
                  "with yeah you your".split())
HOOK = {"font": "Poppins ExtraBold", "size": 96, "ink": "14100E", "box": "FFFFFF", "pad_x": 36, "pad_y": 22, "radius": 26,
        "max_w": 900}
STACK_HOOK = {"font": "Archivo Black", "size": 118, "outline": 9, "shadow": 4, "max_w": 980}
FONT_FILES = {"Poppins ExtraBold": "Poppins-ExtraBold.ttf", "Anton": "Anton-Regular.ttf", "Archivo Black": "ArchivoBlack-Regular.ttf"}
CAP_MAX_W = 960   # captions never run wider than this, whatever is said


class _Font:
    """Measures text exactly as the renderer will draw it, so every word can be placed by hand: the highlighted
    word can grow without pushing its neighbours, and the heading box fits its text."""
    _cache: dict = {}

    def __init__(self, name):
        import struct
        path = Path(__file__).resolve().parent / "fonts" / FONT_FILES.get(name, FONT_FILES["Poppins ExtraBold"])
        d = path.read_bytes()
        tables = {}
        for i in range(struct.unpack(">H", d[4:6])[0]):
            tag, _, off, _ = struct.unpack(">4sIII", d[12 + 16 * i: 28 + 16 * i])
            tables[tag] = off
        self.upm = struct.unpack(">H", d[tables[b"head"] + 18: tables[b"head"] + 20])[0]
        o = tables[b"OS/2"]
        self.asc, self.desc = struct.unpack(">HH", d[o + 74: o + 78])      # what the renderer sizes the font by
        self.cap = struct.unpack(">h", d[o + 88: o + 90])[0] or int(self.upm * 0.7)
        self.path = str(path)
        self._pil = {}

    @classmethod
    def get(cls, name):
        if name not in cls._cache:
            cls._cache[name] = cls(name)
        return cls._cache[name]

    def em(self, size):
        return size * self.upm / (self.asc + self.desc)

    def width(self, text, size):
        """Pixels wide at this ASS size."""
        try:
            from PIL import ImageFont
            if "f" not in self._pil:
                self._pil["f"] = ImageFont.truetype(self.path, 200)
            return self._pil["f"].getlength(text) * self.em(size) / 200
        except Exception:  # noqa: BLE001 - no measuring library: a fair estimate keeps clips rendering
            return len(text) * self.em(size) * 0.62

    def cap_shift(self, size):
        """How far below the anchor the middle of a capital letter sits when text is centred on a point."""
        return ((self.asc - self.desc) / 2 - self.cap / 2) * size / (self.asc + self.desc)


def _css(c):
    """An ASS colour (blue, green, red) as a web colour."""
    return f"#{c[4:6]}{c[2:4]}{c[0:2]}"


def live_look_specs() -> dict:
    """New: what the editor's live look needs to draw the heading and captions as the clip will: each style's
    font, size in pixels of the 1920-high frame, colours and outline."""
    caps = {k: {"font": FONT_FILES.get(v["font"]), "em": round(_Font.get(v["font"]).em(v["size"]), 1),
                "base": _css(v["base"]), "active": _css(v["active"]), "outline": v["outline"], "upper": v["upper"],
                "anim": v.get("anim", "bounce")}
            for k, v in STYLES.items()}
    return {"H": H, "W": W, "caps": caps,
            "box": {"font": FONT_FILES[HOOK["font"]], "em": round(_Font.get(HOOK["font"]).em(HOOK["size"]), 1),
                    "ink": _css(HOOK["ink"]), "box": _css(HOOK["box"]), "pad_x": HOOK["pad_x"], "pad_y": HOOK["pad_y"],
                    "radius": HOOK["radius"], "max_w": HOOK["max_w"]},
            "outline": {"font": FONT_FILES[STACK_HOOK["font"]], "em": round(_Font.get(STACK_HOOK["font"]).em(STACK_HOOK["size"]), 1),
                        "outline": STACK_HOOK["outline"], "max_w": STACK_HOOK["max_w"]}}


CAPTION_LEAD = 0.0  # measured: word stamps are within 0.15 s of the voice, so no shift is needed
def install_fonts():
    """Copy the bundled caption fonts next to the data, so captions look the same on every machine and server."""
    src = Path(__file__).resolve().parent / "fonts"
    for f in src.glob("*.ttf"):
        if not (config.FONTS_DIR / f.name).exists():
            shutil.copyfile(f, config.FONTS_DIR / f.name)


LAYOUTS = {"blur": "Full frame + blurred fill", "zoom": "Zoomed in + blurred fill", "crop": "Fill the screen (centre crop)",
           "gameplay": "Gameplay fills the screen, facecam in the corner",
           "stack": "Facecam on top, gameplay below",
           "split": "IRL on top, gameplay video below"}
FACECAM_LAYOUTS = ("gameplay", "stack")     # the layouts that need to know where the webcam is


# ---------------------------------------------------------------- extras: emoji, zoom on big moments, no dead air
# Each one is off unless asked for, and a clip without them is made exactly as before.
EMOJI_DIR = Path(__file__).resolve().parent / "emoji"
EMOJI_SIZE = 170          # pixels, in the 1080-wide frame
EMOJI_MAX = 5             # on one clip
EMOJI_GAP = 3.5           # seconds between two of them
EMOJI_SHOW = 1.4          # how long one stays up
# picture file (Noto Emoji, by its code point) -> the words it goes on. Matched on the start of the word, so
# "laughing" and "laughed" find "laugh".
EMOJI_WORDS = {
    "1f602": "laugh lol lmao haha hahaha funny hilarious joke joking kidding",
    "1f480": "dead died dying killed rip",
    "1f525": "fire insane crazy lit sick hot",
    "1f631": "scared scary scream screaming terrifying horror ghost",
    "1f633": "omg wtf whoa seriously",
    "1f621": "angry mad rage raging hate furious",
    "1f3c6": "win won winner winning victory champion clutch",
    "1f4b0": "money cash dollars million millions paid bank robbery heist",
    "1f6a8": "police cops cop sirens wanted arrest arrested jail",
    "1f697": "car cars driving drive",
    "1f4a5": "boom explosion exploded blew bomb crash crashed",
    "1f62d": "cry crying sad tears",
    "2764": "love heart cute",
    "1f440": "eyes watching",
    "1f92f": "unbelievable impossible mindblowing",
    "1f60e": "easy smooth chill",
    "1f64f": "please thank thanks pray praying",
    "1f451": "king queen",
    "1f3af": "aim headshot snipe sniped target",
    "26a1": "fast quick speed lightning",
    "274c": "fail failed nope wrong",
    "2705": "correct",
    "1f624": "tilted annoyed",
    "1f976": "cold ice frozen freezing",
    "1f911": "rich",
    "1f4af": "facts literally",
    "1f410": "goat",
    "1f921": "clown dumb idiot stupid",
    "1f62c": "oops awkward sorry yikes",
    "1f389": "finally party celebrate birthday",
    "1f9e0": "smart brain genius",
    "1f4aa": "strong gym muscle",
    "1f3c3": "run running escape chase",
    "1f44b": "bye goodbye hello",
    "1f914": "think thinking hmm maybe",
}
_EMOJI_KEYS = sorted(((w, code) for code, ws in EMOJI_WORDS.items() for w in ws.split()), key=lambda x: -len(x[0]))
ZOOM = 1.18               # how far a big moment punches in
ZOOM_MAX = 3
ZOOM_IN, ZOOM_HOLD, ZOOM_OUT = 0.12, 0.8, 0.35
QUIET_GAP = 0.6           # a pause longer than this, with nothing loud in it, is dead air
QUIET_KEEP = 0.15         # kept on either side of a cut, so words are never clipped
CUT_MOST = 0.4            # never more than this share of a clip is cut


def emoji_for(word: str) -> str | None:
    """Which emoji goes on a word, if any."""
    k = _key(word)
    if len(k) < 2:
        return None
    for w, code in _EMOJI_KEYS:
        if k == w or (len(w) >= 4 and k.startswith(w)):
            return code if (EMOJI_DIR / f"{code}.png").is_file() else None
    return None


def emoji_moments(words, dur, highlight=()) -> list:
    """[(from, to, code)]: a few emoji over the clip, on its key words first (the ones the AI chose to
    highlight), spaced out, never two of the same in a row."""
    strong = {_key(h) for h in highlight if _key(h)}
    cands = []
    for w in words:
        code = emoji_for(w["w"])
        if code and 0 <= w["s"] < dur - 0.4:
            cands.append((0 if _key(w["w"]) in strong else 1, w["s"], code))
    picked = []
    for _, s, code in sorted(cands):
        if len(picked) >= EMOJI_MAX:
            break
        if all(abs(s - p[0]) >= EMOJI_GAP for p in picked):
            picked.append((s, min(dur, s + EMOJI_SHOW), code))
    picked.sort()
    out = []
    for p in picked:
        if not out or out[-1][2] != p[2]:
            out.append((round(p[0], 2), round(p[1], 2), p[2]))
    return out


# ---------------------------------------------------------------- emoji typed into the heading or the captions
# The caption drawer can only draw an emoji in one colour (it came out black and white). So a typed emoji is taken
# out of the text, a gap of its size is left, and a colour picture of it is laid into the gap. Bundled pictures
# are used when there is one; otherwise it is drawn from the colour emoji font of the computer. With neither, the
# emoji stays in the text as before.
_EMO_BASE = ("🀀-🫿☀-➿⬀-⯿⌀-⏿←-⇿⤴⤵"
             "〰〽㊗㊙‼⁉™ℹ©®")
_EMO_ONE = f"[{_EMO_BASE}][︎️]?[🏻-🏿]?"
EMOJI_RX = re.compile(f"[🇦-🇿]{{2}}|{_EMO_ONE}(?:‍{_EMO_ONE})*")
EMOJI_FONTS = ("C:/Windows/Fonts/seguiemj.ttf", "/System/Library/Fonts/Apple Color Emoji.ttc",
               "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", "/usr/share/fonts/noto/NotoColorEmoji.ttf",
               "/usr/share/fonts/google-noto-emoji/NotoColorEmoji.ttf", "/usr/share/fonts/noto-emoji/NotoColorEmoji.ttf")
TEXT_EMOJI = 1.4          # a typed emoji's height, measured against a capital letter
_emoji_font: list = []


def _is_emoji(cluster: str) -> bool:
    """A plain symbol such as (c) or an arrow is only an emoji when it asks to be one (or is in the emoji block)."""
    c = cluster[0]
    return ord(c) >= 0x1F000 or "️" in cluster or "‍" in cluster or 0x2600 <= ord(c) <= 0x27BF


def split_emoji(text: str) -> list:
    """[(is_emoji, piece)] in order."""
    out, at = [], 0
    for m in EMOJI_RX.finditer(text or ""):
        if not _is_emoji(m.group()) or "︎" in m.group():
            continue
        if m.start() > at:
            out.append((False, text[at:m.start()]))
        out.append((True, m.group()))
        at = m.end()
    if at < len(text or ""):
        out.append((False, text[at:]))
    return out


def _emoji_code(cluster: str) -> str:
    """The bundled picture's name: the code points without the 'show as emoji' mark."""
    return "-".join(f"{ord(c):x}" for c in cluster if c != "️")


def _colour_font():
    if not _emoji_font:
        import os
        win = os.environ.get("WINDIR", "C:/Windows").replace("\\", "/") + "/Fonts/seguiemj.ttf"
        _emoji_font.append(next((f for f in (win,) + EMOJI_FONTS if Path(f).is_file()), None))
    return _emoji_font[0]


def can_colour(cluster: str) -> bool:
    return (EMOJI_DIR / f"{_emoji_code(cluster)}.png").is_file() or _colour_font() is not None


def emoji_picture(cluster: str, out: Path) -> bool:
    """Writes a square colour picture of one emoji. Without the shaping library, a mark that changes an emoji
    (a skin tone, two joined into one) cannot be drawn joined, so only its main emoji is drawn."""
    bundled = EMOJI_DIR / f"{_emoji_code(cluster)}.png"
    if bundled.is_file():
        shutil.copyfile(bundled, out)
        return True
    font = _colour_font()
    if not font:
        return False
    try:
        from PIL import Image, ImageDraw, ImageFont
        draw = cluster[:2] if 0x1F1E6 <= ord(cluster[0]) <= 0x1F1FF else cluster[0]
        f = None
        for size in (160, 136, 109):            # some colour fonts only come in fixed sizes
            try:
                f = ImageFont.truetype(font, size)
                break
            except OSError:
                continue
        if f is None:
            return False
        im = Image.new("RGBA", (420, 300), (0, 0, 0, 0))
        ImageDraw.Draw(im).text((210, 150), draw, font=f, embedded_color=True, anchor="mm")
        box = im.getbbox()
        if not box:
            return False
        im = im.crop(box)
        side = max(im.size)
        sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        sq.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
        sq.save(out)
        return True
    except Exception:  # noqa: BLE001 - no picture: the emoji is simply left out of the clip
        return False


def _emoji_px(f, size):
    return round(f.cap * size / (f.asc + f.desc) * TEXT_EMOJI)


def _pieces(f, text, size):
    """The text cut into what the font draws and colour emoji, each with its width: [(is_emoji, piece, width)]."""
    out = []
    for emo, t in split_emoji(text):
        if emo and can_colour(t):
            out.append((True, t, _emoji_px(f, size) * 1.08))
        elif out and not out[-1][0]:
            out[-1] = (False, out[-1][1] + t, f.width(out[-1][1] + t, size))
        else:
            out.append((False, t, f.width(t, size)))
    return out


def _measure(f, text, size):
    return sum(p[2] for p in _pieces(f, text, size))


def _place_line(f, text, size, left, cy, glyphs, a, b, fade=0.0):
    """Lays out one line from its left edge: returns [(x centre, text)] for the drawn parts, and adds its colour
    emoji to `glyphs`."""
    drawn, x = [], left
    for emo, t, wd in _pieces(f, text, size):
        if emo:
            glyphs.append({"e": t, "x": round(x + wd / 2), "y": round(cy + f.cap_shift(size)), "size": _emoji_px(f, size),
                           "a": round(a, 3), "b": round(b, 3), "fade": fade})
        else:
            lead = len(t) - len(t.lstrip())
            core = t.strip()
            if core:
                x0 = x + f.width(t[:lead], size) if lead else x
                drawn.append((x0 + f.width(core, size) / 2, core))
        x += wd
    return drawn


LEVEL_STEP = 0.1          # seconds per loudness reading


def clip_levels(src: Path, start: float, end: float):
    """How loud the clip is, in dB, every LEVEL_STEP seconds. None if the sound can't be read."""
    import numpy as np
    p = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start:.2f}", "-t", f"{end - start:.2f}", "-i", str(src),
                        "-map", "0:a:0", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                       capture_output=True, creationflags=NO_WINDOW, timeout=120)
    if p.returncode != 0 or len(p.stdout) < 1600:
        return None
    a = np.frombuffer(p.stdout[: len(p.stdout) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768
    n = int(8000 * LEVEL_STEP)
    a = a[: len(a) // n * n].reshape(-1, n)
    return 20 * np.log10(np.sqrt((a ** 2).mean(axis=1)) + 1e-5)


def loud_moments(levels, dur) -> list:
    """The seconds where the sound jumps well above the rest of the clip: a scream, a laugh, an explosion.
    At most ZOOM_MAX, spaced out, none at the very start or end."""
    import numpy as np
    if levels is None or len(levels) < 30:
        return []
    sm = np.convolve(levels, np.ones(3) / 3, mode="same")
    base, top = float(np.median(sm)), float(np.percentile(sm, 97))
    need = max(base + 8, top - 1.5, -32)
    out = []
    for i in np.argsort(-sm):
        t = i * LEVEL_STEP
        if sm[i] < need or len(out) >= ZOOM_MAX:
            break
        if t < 0.8 or t > dur - 1.2 or any(abs(t - o) < 5 for o in out):
            continue
        j = i                                   # back up to where it got loud, so the punch lands on the moment
        while j > 0 and i - j < 5 and sm[j - 1] > base + 5:
            j -= 1
        out.append(round(max(0.0, float(j) * LEVEL_STEP - 0.05), 2))
    return sorted(out)


def quiet_cuts(words, levels, dur) -> list:
    """[(from, to)]: the dead air to take out. A pause between words counts only if nothing loud happens in it
    either: a silent stretch of gameplay with an explosion in it is kept."""
    import numpy as np
    if levels is None or len(levels) < 10:
        return []
    ws = sorted((w for w in words if 0 <= w["s"] < dur), key=lambda w: w["s"])
    if len(ws) < 3:
        return []
    talk = [levels[int(w["s"] / LEVEL_STEP): int(w["e"] / LEVEL_STEP) + 1] for w in ws]
    talk = np.concatenate([t for t in talk if len(t)]) if any(len(t) for t in talk) else levels
    quiet = float(np.median(talk)) - 10
    gaps = [(0.0, ws[0]["s"])] + [(ws[i]["e"], ws[i + 1]["s"]) for i in range(len(ws) - 1)]
    cuts = []
    for a, b in gaps:
        if b - a <= QUIET_GAP:
            continue
        # Only the truly quiet stretches of a pause go: a word's last sound often runs on past its timestamp, and
        # anything loud in the middle (a shot, a crash) stays with a little room around it.
        i0, i1 = int(a / LEVEL_STEP), min(len(levels), int(b / LEVEL_STEP) + 1)
        run = None
        for i in range(i0, i1 + 1):
            q = i < i1 and float(levels[i]) < quiet
            if q and run is None:
                run = i
            elif not q and run is not None:
                rs, re_ = max(a, run * LEVEL_STEP), min(b, i * LEVEL_STEP)
                run = None
                if re_ - rs < QUIET_GAP:
                    continue
                lo, hi = (rs + QUIET_KEEP if rs > 0 else 0.0), re_ - QUIET_KEEP
                if hi - lo >= 0.25:
                    cuts.append((round(lo, 2), round(hi, 2)))
    if sum(b - a for a, b in cuts) > CUT_MOST * dur:      # mostly quiet: it is the clip, not dead air
        cuts.sort(key=lambda c: c[0] - c[1])
        kept, total = [], 0.0
        for a, b in cuts:
            if total + b - a <= CUT_MOST * dur:
                kept.append((a, b))
                total += b - a
        cuts = sorted(kept)
    return cuts


def shift_for(cuts):
    """A function that moves a time in the clip to where it lands once the cuts are taken out."""
    def shift(t):
        return t - sum(max(0.0, min(b, t) - a) for a, b in cuts)
    return shift


def _keep_expr(cuts, dur):
    keep, at = [], 0.0
    for a, b in cuts:
        if a > at:
            keep.append((at, a))
        at = b
    keep.append((at, dur + 1))
    return "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in keep)


JUMP_ZOOM = 1.08          # every other stretch between jump cuts is shown this much closer
SHAKE_FOR, SHAKE_PX = 0.4, 16


def _zoom_filter(moments, w, h, fps=None):
    """A quick punch-in at each moment, eased in and out, then back to normal. `moments` can also be
    {"moments": [...], "alt": [(from, to)...], "shakes": [...]}: the stretches shown a little closer to hide jump
    cuts, and the moments that shake."""
    fps = fps or config.OUT_FPS
    spec = moments if isinstance(moments, dict) else {"moments": moments}
    moments, alt, shakes = spec.get("moments") or [], spec.get("alt") or [], spec.get("shakes") or []
    if alt or shakes:
        return _move_filter(moments, alt, shakes, w, h, fps)
    terms = []
    for m in moments:
        up = f"clip((in/{fps}-{m:.3f})/{ZOOM_IN},0,1)"
        down = f"clip(({m + ZOOM_IN + ZOOM_HOLD + ZOOM_OUT:.3f}-in/{fps})/{ZOOM_OUT},0,1)"
        terms.append(f"min({up},{down})")
    v = terms[0]
    for t in terms[1:]:
        v = f"max({v},{t})"
    z = f"1+{ZOOM - 1:.3f}*({v})*(2-({v}))"
    return (f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={w}x{h}:fps={fps}")


def _move_filter(moments, alt, shakes, w, h, fps):
    """Punch-ins, closer stretches and shakes, all in one pass over the picture."""
    T = f"(in/{fps})"
    parts = ["1"]
    if moments:
        terms = [f"min(clip(({T}-{m:.3f})/{ZOOM_IN},0,1),clip(({m + ZOOM_IN + ZOOM_HOLD + ZOOM_OUT:.3f}-{T})/{ZOOM_OUT},0,1))"
                 for m in moments]
        v = terms[0]
        for t in terms[1:]:
            v = f"max({v},{t})"
        parts.append(f"(1+{ZOOM - 1:.3f}*({v})*(2-({v})))")
    if alt:
        parts.append(f"(1+{JUMP_ZOOM - 1:.3f}*(" + "+".join(f"between({T},{a:.3f},{b - 0.001:.3f})" for a, b in alt) + "))")
    env = "0"
    if shakes:
        env = "+".join(f"clip(1-({T}-{m:.3f})/{SHAKE_FOR},0,1)*gte({T},{m:.3f})" for m in shakes)
        parts.append(f"(1+0.05*({env}))")
    z = "*".join(parts)
    dx = f"{SHAKE_PX}*({env})*sin(2*PI*17*{T})" if shakes else "0"
    dy = f"{SHAKE_PX * 0.7:.0f}*({env})*cos(2*PI*23*{T})" if shakes else "0"
    return (f"zoompan=z='{z}':x='clip(iw/2-(iw/zoom/2)+{dx},0,iw-iw/zoom)':y='clip(ih/2-(ih/zoom/2)+{dy},0,ih-ih/zoom)'"
            f":d=1:s={w}x{h}:fps={fps}")


def _ts(t):
    t = max(0.0, t)
    h, m = int(t // 3600), int(t % 3600 // 60)
    return f"{h}:{m:02d}:{t % 60:05.2f}"


def _clean(text):
    return re.sub(r"[\x00-\x1f\x7f]+", " ", re.sub(r"[{}\\]", "", str(text))).strip()


def _key(word):
    return re.sub(r"[^a-z0-9']", "", word.lower())


def _keyword(g, texts, strong) -> int:
    """New: which word of a line "Keywords only" shows: one the AI marked as carrying the punch, or a shouted one,
    or else the longest word that isn't a small one (the, and, you...)."""
    for i, w in enumerate(g):
        if _key(w["w"]) in strong:
            return i
    for i, w in enumerate(g):
        if w.get("loud"):
            return i
    big = [i for i, w in enumerate(g) if _key(w["w"]) not in SMALL_WORDS]
    return max(big or range(len(g)), key=lambda i: len(texts[i]))


def _groups(words, per):
    out, cur = [], []
    for w in words:
        if cur and (len(cur) >= per or sum(len(x["w"]) for x in cur) + len(w["w"]) > 16
                    or w["s"] - cur[-1]["e"] > 0.45 or cur[-1]["w"][-1:] in ".?!"):
            out.append(cur)
            cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    return out


def geometry(src_w, src_h, layout):
    """Where the video sits in the 1080x1920 frame, and where hook and captions go."""
    if src_h >= src_w and layout not in ("crop", "split"):
        layout = "crop"  # already vertical or square: nothing to gain from a blurred fill
    if layout == "blur":
        fg_h = min(H, int(round(W * src_h / src_w / 2)) * 2)
    elif layout == "zoom":
        fg_h = 1000
    else:
        fg_h = H
    top = (H - fg_h) // 2
    if layout in ("crop", "gameplay", "stack", "split"):
        return layout, fg_h, 300, 1380
    return layout, fg_h, max(230, top - 190), min(1640, top + fg_h + 180)


def _hook_lines(f, text, size, glyphs, a, b, fade, cy):
    """One heading line: [(x centre, text)]. A line with colour emoji is drawn in parts around them."""
    if glyphs is None or not any(e for e, _t, _w in _pieces(f, text, size)):
        return [(W // 2, text)]
    return _place_line(f, text, size, (W - _measure(f, text, size)) / 2, cy, glyphs, a, b, fade)


def _hook_outline_events(hook, dur, y, glyphs=None):
    """The heading of the stacked layout: big white letters with a thick black outline, no box, sitting on the
    line between the facecam and the game, the way gaming shorts are usually titled."""
    f, size = _Font.get(STACK_HOOK["font"]), STACK_HOOK["size"]
    width = f.width if glyphs is None else (lambda t, sz: _measure(f, t, sz))   # noqa: E731
    words = hook.upper().split()
    if not words:
        return []
    lines = [" ".join(words)]
    if width(lines[0], size) > STACK_HOOK["max_w"] and len(words) > 1:
        cut = min(range(1, len(words)), key=lambda i: max(width(" ".join(words[:i]), size), width(" ".join(words[i:]), size)))
        lines = [" ".join(words[:cut]), " ".join(words[cut:])]
    widest = max(width(l, size) for l in lines)
    if widest > STACK_HOOK["max_w"]:
        size = max(48, int(size * STACK_HOOK["max_w"] / widest))
    line_h = f.em(size) * 1.08
    span = f"{_ts(0)},{_ts(dur)}"
    ev = []
    for i, line in enumerate(lines):
        cy = y - line_h * (len(lines) - 1) / 2 + i * line_h - f.cap_shift(size)
        for x, part in _hook_lines(f, line, size, glyphs, 0.0, dur, 0.16, cy):
            ev.append(f"Dialogue: 4,{span},StackHook,,0,0,0,,{{\\an5\\pos({x:.0f},{cy:.0f})\\fad(160,0)\\fs{size}}}{part}")
    return ev


def _hook_events(hook, dur, y, look="box", glyphs=None):
    """The heading: dark text in a white rounded box that fits it, on one line or two balanced ones."""
    if look == "outline":
        return _hook_outline_events(hook, dur, y, glyphs)
    f, size = _Font.get(HOOK["font"]), HOOK["size"]
    width = f.width if glyphs is None else (lambda t, sz: _measure(f, t, sz))   # noqa: E731
    words = hook.split()
    if not words:
        return []
    lines = [" ".join(words)]
    if width(lines[0], size) > HOOK["max_w"] and len(words) > 1:      # two lines, split where they come out most even
        cut = min(range(1, len(words)), key=lambda i: max(width(" ".join(words[:i]), size), width(" ".join(words[i:]), size)))
        lines = [" ".join(words[:cut]), " ".join(words[cut:])]
    widest = max(width(l, size) for l in lines)
    if widest > HOOK["max_w"]:
        size = max(40, int(size * HOOK["max_w"] / widest))
        widest = max(width(l, size) for l in lines)
    line_h = f.em(size) * 1.16
    bw, bh = widest + 2 * HOOK["pad_x"], line_h * len(lines) + 2 * HOOK["pad_y"]
    x0, y0, r = (W - bw) / 2, y - bh / 2, min(HOOK["radius"], bh / 2)
    x1, y1 = x0 + bw, y0 + bh
    n = lambda v: f"{v:.0f}"                                                         # noqa: E731
    box = (f"m {n(x0 + r)} {n(y0)} l {n(x1 - r)} {n(y0)} b {n(x1)} {n(y0)} {n(x1)} {n(y0)} {n(x1)} {n(y0 + r)} "
           f"l {n(x1)} {n(y1 - r)} b {n(x1)} {n(y1)} {n(x1)} {n(y1)} {n(x1 - r)} {n(y1)} "
           f"l {n(x0 + r)} {n(y1)} b {n(x0)} {n(y1)} {n(x0)} {n(y1)} {n(x0)} {n(y1 - r)} "
           f"l {n(x0)} {n(y0 + r)} b {n(x0)} {n(y0)} {n(x0)} {n(y0)} {n(x0 + r)} {n(y0)}")
    span = f"{_ts(0)},{_ts(dur)}"
    ev = [f"Dialogue: 3,{span},Hook,,0,0,0,,{{\\an7\\pos(0,0)\\fad(160,0)\\c&H{HOOK['box']}&\\p1}}{box}{{\\p0}}"]
    for i, line in enumerate(lines):
        cy = y - line_h * (len(lines) - 1) / 2 + i * line_h - f.cap_shift(size)
        for x, part in _hook_lines(f, line, size, glyphs, 0.0, dur, 0.16, cy):
            ev.append(f"Dialogue: 4,{span},Hook,,0,0,0,,{{\\an5\\pos({x:.0f},{cy:.0f})\\fad(160,0)\\fs{size}}}{part}")
    return ev


def build_ass(words, start, end, hook, style_name, highlight, hook_y, cap_y, hook_look="box", extra=(), glyphs=None) -> str:
    """The captions and heading of a clip. `extra` is more lines to draw (flashes, callouts, a progress bar...).
    Given a `glyphs` list, typed emoji are left out of the text and listed there, to be laid on in colour."""
    st = STYLES.get(style_name, STYLES["bounce"])
    anim = st.get("anim", "bounce")
    loud_c = LOUD_COLOUR if st["active"] != LOUD_COLOUR else LOUD_COLOUR_ALT
    words = [dict(w, s=w["s"] - CAPTION_LEAD, e=w["e"] - CAPTION_LEAD) for w in words]
    strong = {_key(h) for h in highlight if _key(h)}
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{st['font']},{st['size']},&H00{st['base']},&H00{st['base']},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,{st['outline']},0,5,0,0,0,1
Style: Hook,{HOOK['font']},{HOOK['size']},&H00{HOOK['ink']},&H00{HOOK['ink']},&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
Style: StackHook,{STACK_HOOK['font']},{STACK_HOOK['size']},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,{STACK_HOOK['outline']},{STACK_HOOK['shadow']},5,0,0,0,1
Style: Fx,Archivo Black,96,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,7,3,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    dur = end - start
    ev = _hook_events(_clean(hook), dur, hook_y, hook_look, glyphs)
    f = _Font.get(st["font"])
    f_w = f.width if glyphs is None else (lambda t, sz: _measure(f, t, sz))       # noqa: E731
    inside = [dict(w, w=_clean(w["w"])) for w in words if w["s"] >= start - 0.05 and w["s"] < end]
    inside = sorted((w for w in inside if w["w"]), key=lambda w: w["s"])
    for i, w in enumerate(inside[:-1]):
        w["e"] = max(w["s"], min(w["e"], inside[i + 1]["s"]))
    groups = _groups(inside, st["per"])
    for gi, g in enumerate(groups):
        g_start = max(0.0, g[0]["s"] - start)
        g_end = min(g[-1]["e"] + 0.25, groups[gi + 1][0]["s"] if gi + 1 < len(groups) else end) - start
        if g_end - g_start < 0.02:
            continue
        texts = []
        for x in g:
            t = re.sub(r"[.,;:]+$", "", x["w"])
            texts.append(t.upper() if st["upper"] else t)
        if not all(roman.drawable(t) for t in texts):
            # A script the caption font cannot draw (Japanese, Thai, Chinese...): its words cannot be measured, so
            # they are not placed one by one. The line is drawn whole and centred, in a font the system has for it.
            line = " ".join(texts)
            fs = max(44, min(int(st["size"] * 0.7), int(1500 / max(1, len(line)) * 1.6)))
            ev.append(f"Dialogue: 1,{_ts(g_start)},{_ts(g_end)},Cap,,60,60,0,,{{\\an5\\pos({W // 2},{cap_y:.0f})\\q0\\fs{fs}}}{line}")
            continue
        if anim == "keywords":                   # new: only the word that matters, big, popping in when it is said
            k = _keyword(g, texts, strong)
            g, texts = [g[k]], [texts[k]]
        size = st["size"]
        gap = f.width("n n", size) - 2 * f.width("n", size) + (2 * st["outline"] + 6) * size / st["size"]   # a space, plus room for both outlines
        total = sum(f_w(t, size) for t in texts) + gap * (len(texts) - 1)
        if total > CAP_MAX_W:                                  # a long phrase: shrink it to fit, never run off the frame
            size = max(36, int(size * CAP_MAX_W / total))
            gap = f.width("n n", size) - 2 * f.width("n", size) + (2 * st["outline"] + 6) * size / st["size"]   # a space, plus room for both outlines
            total = sum(f_w(t, size) for t in texts) + gap * (len(texts) - 1)
        cy = cap_y - f.cap_shift(size)
        x = (W - total) / 2
        p = st["pop"]
        for i, (w, t_all) in enumerate(zip(g, texts)):
            wd_all = f_w(t_all, size)
            a = max(g_start, w["s"] - start)
            b = (g[i + 1]["s"] - start) if i + 1 < len(g) else g_end
            parts = [(x + wd_all / 2, t_all)]
            if glyphs is not None and any(e for e, _t, _w in _pieces(f, t_all, size)):
                # typed emoji: shown in colour, still, for as long as the line is up; the words around them as usual
                parts = _place_line(f, t_all, size, x, cy, glyphs, g_start, g_end)
            x += wd_all + gap
            for cx, t in parts:
                wd = f.width(t, size)
                p = max(104, min(st["pop"], 100 + int(2200 / max(wd, 1))))   # long words grow less, so they never touch their neighbours
                pos = f"\\an5\\pos({cx:.0f},{cy:.0f})\\fs{size}"
                base = st["strong"] if _key(w["w"]) in strong else st["base"]
                if w.get("spk") and SPEAKER_COLOURS[w["spk"] % len(SPEAKER_COLOURS)]:
                    base = SPEAKER_COLOURS[w["spk"] % len(SPEAKER_COLOURS)]       # new: who said it
                if anim != "bounce":                     # new: the four other ways for the words to move
                    if w.get("loud"):
                        base = loud_c                    # shouted: in red, whichever way the words move
                    ev += _moving_word(anim, st, pos, t, base, a, b, g_start, g_end, w["e"] - w["s"], p)
                    continue
                if a - g_start >= 0.02:                                                   # waiting to be said
                    ev.append(f"Dialogue: 1,{_ts(g_start)},{_ts(a)},Cap,,0,0,0,,{{{pos}\\c&H{base}&}}{t}")
                if b - a >= 0.02 and w.get("loud"):                                        # shouted: bigger, red, a shake
                    q = p + 14
                    ev.append(f"Dialogue: 3,{_ts(a)},{_ts(b)},Cap,,0,0,0,,{{{pos}\\c&H{loud_c}&\\fscx90\\fscy90\\frz-5"
                              f"\\t(0,70,\\fscx{q}\\fscy{q}\\frz5)\\t(70,140,\\frz-4)\\t(140,210,\\frz3)"
                              f"\\t(210,300,\\fscx{q - 6}\\fscy{q - 6}\\frz0)}}{t}")
                elif b - a >= 0.02:                                                       # being said: colour and a quick pop, in front
                    ev.append(f"Dialogue: 2,{_ts(a)},{_ts(b)},Cap,,0,0,0,,{{{pos}\\c&H{st['active']}&\\fscx94\\fscy94"
                              f"\\t(0,90,\\fscx{p}\\fscy{p})\\t(90,200,\\fscx{p - 5}\\fscy{p - 5})}}{t}")
                if g_end - b >= 0.02:                                                     # said
                    ev.append(f"Dialogue: 1,{_ts(b)},{_ts(g_end)},Cap,,0,0,0,,{{{pos}\\c&H{base}&\\fscx{p - 5}\\fscy{p - 5}"
                              f"\\t(0,90,\\fscx100\\fscy100)}}{t}")
    return head + "\n".join(ev + list(extra)) + "\n"


def _moving_word(anim, st, pos, t, base, a, b, g_start, g_end, spoken, p) -> list:
    """New: one word of a caption line, for the karaoke, pop-in, typewriter and keywords-only styles. `a` and `b`
    are when the word starts and when the next one does (in the clip), `spoken` how long the word itself is said."""
    ev = []
    say = max(0.08, min(b - a, max(0.12, spoken)))           # how long the word takes, never past the next one
    if anim == "karaoke":
        # The whole line is up; each word fills with colour from left to right as it is said, and stays filled.
        if a - g_start >= 0.02:
            ev.append(f"Dialogue: 1,{_ts(g_start)},{_ts(a)},Cap,,0,0,0,,{{{pos}\\c&H{base}&}}{t}")
        if g_end - a >= 0.02:
            fill = st["active"] if base == st["base"] else base
            ev.append(f"Dialogue: 2,{_ts(a)},{_ts(g_end)},Cap,,0,0,0,,{{{pos}\\1c&H{fill}&\\2c&H{st['base']}&"
                      f"\\kf{max(1, round(say * 100))}}}{t}")
    elif anim == "type":
        # Nothing until the word is said, then its letters appear one at a time, as if typed.
        if g_end - a >= 0.02:
            each = max(1, round(say * 100 / max(1, len(t))))
            ev.append(f"Dialogue: 2,{_ts(a)},{_ts(g_end)},Cap,,0,0,0,,{{{pos}\\1c&H{base}&\\2a&HFF&}}"
                      + "".join(f"{{\\ko{each}}}{ch}" for ch in t))
    else:
        # pop (and keywords only): nothing until the word is said, then it pops in, in colour while it is said,
        # and stays until the line goes.
        if g_end - a >= 0.02:
            q, lit = p + 10, int(say * 1000)
            on = st["active"] if base == st["base"] else base
            ev.append(f"Dialogue: 2,{_ts(a)},{_ts(g_end)},Cap,,0,0,0,,{{{pos}\\c&H{on}&\\fscx30\\fscy30\\alpha&H60&"
                      f"\\t(0,90,\\fscx{q}\\fscy{q}\\alpha&H00&)\\t(90,180,\\fscx100\\fscy100)"
                      f"\\t({lit},{lit + 120},\\c&H{base}&)}}{t}")
    return ev


# ---------------------------------------------------------------- drawn on top: flash, callouts, progress bar, end card
LOUD_COLOUR, LOUD_COLOUR_ALT = "3030FF", "00D7FF"     # red for a shouted word (gold if the style's own colour is red)
# new: speaker colours. The first person heard keeps the style's own colour; the next ones are sky blue, green and
# pink (as ASS writes colours: blue, green, red). None of them is the yellow or red a word is lit up in.
SPEAKER_COLOURS = (None, "FFC94D", "7DFF8A", "E59CFF")
BRAND = "338BFF"          # PeakCut orange, as ASS writes colours (blue, green, red)
CALLOUT = {"box": "00E1FF", "ink": "14100E", "size": 74, "pad_x": 30, "pad_y": 16, "show": 1.7}


def _rect(x0, y0, x1, y1, r=0):
    n = lambda v: f"{v:.0f}"                                                         # noqa: E731
    if r <= 0:
        return f"m {n(x0)} {n(y0)} l {n(x1)} {n(y0)} {n(x1)} {n(y1)} {n(x0)} {n(y1)}"
    return (f"m {n(x0 + r)} {n(y0)} l {n(x1 - r)} {n(y0)} b {n(x1)} {n(y0)} {n(x1)} {n(y0)} {n(x1)} {n(y0 + r)} "
            f"l {n(x1)} {n(y1 - r)} b {n(x1)} {n(y1)} {n(x1)} {n(y1)} {n(x1 - r)} {n(y1)} "
            f"l {n(x0 + r)} {n(y1)} b {n(x0)} {n(y1)} {n(x0)} {n(y1)} {n(x0)} {n(y1 - r)} "
            f"l {n(x0)} {n(y0 + r)} b {n(x0)} {n(y0)} {n(x0)} {n(y0)} {n(x0 + r)} {n(y0)}")


def flash_events(times) -> list:
    """A quick white flash on each big moment."""
    return [f"Dialogue: 9,{_ts(t)},{_ts(t + 0.22)},Fx,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\c&HFFFFFF&\\1a&H50&"
            f"\\fad(0,190)\\p1}}{_rect(0, 0, W, H)}{{\\p0}}" for t in times]


def callout_events(items, y) -> list:
    """A short label in a yellow box with an arrow under it, pointing at what is happening: WAIT FOR IT, LOOK..."""
    f, size, ev = _Font.get(STACK_HOOK["font"]), CALLOUT["size"], []
    for t, text in items:
        text = _clean(text).upper()[:24]
        if not text:
            continue
        wd = f.width(text, size)
        bw, bh = wd + 2 * CALLOUT["pad_x"], f.em(size) * 1.12 + 2 * CALLOUT["pad_y"]
        x0, y0 = (W - bw) / 2, y - bh / 2
        a, b = t, t + CALLOUT["show"]
        pop = "\\fscx40\\fscy40\\t(0,140,\\fscx108\\fscy108)\\t(140,220,\\fscx100\\fscy100)\\fad(0,160)"
        ev.append(f"Dialogue: 6,{_ts(a)},{_ts(b)},Fx,,0,0,0,,{{\\an5\\pos({W // 2},{y:.0f})\\org({W // 2},{y:.0f}){pop}"
                  f"\\bord0\\shad0\\c&H{CALLOUT['box']}&\\p1}}{_rect(0, 0, bw, bh, 22)}{{\\p0}}")
        ev.append(f"Dialogue: 7,{_ts(a)},{_ts(b)},Fx,,0,0,0,,{{\\an5\\pos({W // 2},{y - f.cap_shift(size):.0f})"
                  f"\\org({W // 2},{y:.0f}){pop}\\fs{size}\\bord0\\shad0\\c&H{CALLOUT['ink']}&}}{text}")
        tip = y0 + bh + 70                                   # the arrow, bobbing down towards the action
        ev.append(f"Dialogue: 6,{_ts(a + 0.12)},{_ts(b)},Fx,,0,0,0,,{{\\an7"
                  f"\\move({W // 2 - 40},{y0 + bh + 6:.0f},{W // 2 - 40},{y0 + bh + 22:.0f},0,{int(CALLOUT['show'] * 1000)})"
                  f"\\bord5\\3c&H000000&\\shad0\\c&H{CALLOUT['box']}&\\fad(120,160)\\p1}}"
                  f"m 0 0 l 80 0 40 {tip - (y0 + bh + 14):.0f}{{\\p0}}")
    return ev


STICKER = {"box": "FFFFFF", "ink": "14100E", "size": 80, "pad_x": 30, "pad_y": 14, "show": 1.3}


def sticker_events(marks, y) -> tuple:
    """New: reaction stickers (LOL, NO WAY...), a tilted white tag that pops in on alternate sides with its emoji
    beside it. Returns (lines to draw, colour emoji to lay on)."""
    f, size, ev, glyphs = _Font.get(STACK_HOOK["font"]), STICKER["size"], [], []
    for i, (t, kind) in enumerate(marks):
        text, code = polish.STICKERS.get(kind, ("", ""))
        if not text:
            continue
        wd = f.width(text, size)
        bw, bh = wd + 2 * STICKER["pad_x"], f.em(size) * 1.1 + 2 * STICKER["pad_y"]
        left = i % 2 == 0
        cx = 300 if left else W - 300
        ang = 7 if left else -7
        a, b = t, t + STICKER["show"]
        pop = (f"\\frz{ang}\\fscx20\\fscy20\\t(0,120,\\fscx118\\fscy118)\\t(120,220,\\fscx100\\fscy100)"
               f"\\t(700,760,\\frz{ang + 4})\\t(760,820,\\frz{ang})\\fad(0,180)")
        ev.append(f"Dialogue: 8,{_ts(a)},{_ts(b)},Fx,,0,0,0,,{{\\an5\\pos({cx},{y:.0f})\\org({cx},{y:.0f}){pop}"
                  f"\\bord5\\3c&H000000&\\shad0\\c&H{STICKER['box']}&\\p1}}{_rect(0, 0, bw, bh, 18)}{{\\p0}}")
        ev.append(f"Dialogue: 9,{_ts(a)},{_ts(b)},Fx,,0,0,0,,{{\\an5\\pos({cx},{y - f.cap_shift(size):.0f})"
                  f"\\org({cx},{y:.0f}){pop}\\fs{size}\\bord0\\shad0\\c&H{STICKER['ink']}&}}{text}")
        e = chr(int(code, 16))
        es = int(bh * 1.25)
        ex = cx + (bw / 2 + es / 2 - 6) * (1 if left else -1)
        glyphs.append({"e": e, "x": round(ex), "y": round(y - bh * 0.55), "size": es, "a": round(a + 0.08, 3),
                       "b": round(b, 3), "fade": 0.1})
    return ev, glyphs


def progress_events(dur) -> list:
    """A thin bar along the top that fills up as the clip plays."""
    ms = int(dur * 1000)
    bar = _rect(0, 0, W, 12)
    return [f"Dialogue: 8,{_ts(0)},{_ts(dur)},Fx,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\c&H000000&\\1a&H99&\\p1}}{bar}{{\\p0}}",
            f"Dialogue: 9,{_ts(0)},{_ts(dur)},Fx,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\c&H{BRAND}&"
            f"\\clip(0,0,0,12)\\t(0,{ms},\\clip(0,0,{W},12))\\p1}}{bar}{{\\p0}}"]


ENDCARD_SHOW = 1.8


def endcard_events(dur, text="FOLLOW FOR MORE", handle="") -> list:
    """The last moments: the picture dims and FOLLOW FOR MORE pops up, with the creator's name under it."""
    a = max(0.0, dur - ENDCARD_SHOW)
    y = H * 0.46
    pop = "\\fscx50\\fscy50\\t(0,160,\\fscx110\\fscy110)\\t(160,260,\\fscx100\\fscy100)"
    ev = [f"Dialogue: 10,{_ts(a)},{_ts(dur)},Fx,,0,0,0,,{{\\an7\\pos(0,0)\\bord0\\shad0\\c&H000000&\\1a&H60&"
          f"\\fad(250,0)\\p1}}{_rect(0, 0, W, H)}{{\\p0}}",
          f"Dialogue: 11,{_ts(a + 0.1)},{_ts(dur)},Fx,,0,0,0,,{{\\an5\\pos({W // 2},{y:.0f}){pop}\\fs110}}{_clean(text).upper()[:30]}"]
    handle = _clean(handle)[:40]
    if handle:
        ev.append(f"Dialogue: 11,{_ts(a + 0.3)},{_ts(dur)},Fx,,0,0,0,,{{\\an5\\pos({W // 2},{y + 120:.0f})"
                  f"\\fad(150,0)\\fs70\\c&H{BRAND}&}}@{handle.lstrip('@')}")
    return ev


PIP_W = 380            # how wide the facecam is in the 1080-wide frame
PIP_MARGIN = 26
STACK_CAM_MIN, STACK_CAM_MAX = 640, 860     # how tall the facecam band is in the stacked layout (of 1920)


SPLIT_TOP = 960       # IRL on top, gameplay below: how tall the clip's band is (of 1920); the gameplay gets the rest
SPLIT_ZOOM_MIN = 0.1  # the closest zoom: the frame is a tenth of the video's width


def split_frame(frame, src_w, src_h) -> list:
    """The part of the video shown in the top band, as parts of the picture: [x, y, width, height]. It always has
    the band's shape. Smaller than the picture is zoomed in; bigger is zoomed out, and the empty edges are filled
    with a blurred copy. With no frame given, it fills the band from the middle of the picture."""
    k = src_w * SPLIT_TOP / (W * max(1, src_h))           # the frame's height for its width, as parts of the picture
    widest, filled = max(1.0, 1.0 / k), min(1.0, 1.0 / k)
    try:
        fx, fy, fw = (float(v) for v in frame[:3])
    except (TypeError, ValueError, IndexError):
        fw = filled
        fx, fy = (1 - fw) / 2, (1 - fw * k) / 2
    fw = max(SPLIT_ZOOM_MIN, min(widest, fw))
    fh = fw * k
    # smaller than the picture: kept inside it; bigger: the picture is kept inside it
    keep = lambda v, size: max(0.0, min(1 - size, v)) if size <= 1 else max(1 - size, min(0.0, v))   # noqa: E731
    return [round(keep(fx, fw), 4), round(keep(fy, fh), 4), round(fw, 4), round(fh, 4)]


def _split_top(frame, zoom, fps):
    """The top band of the split layout: the framed part of the clip, filled out with blur when zoomed out."""
    fx, fy, fw, fh = frame
    x0, y0, x1, y1 = max(0.0, fx), max(0.0, fy), min(1.0, fx + fw), min(1.0, fy + fh)
    zoomf = "," + _zoom_filter(zoom, W, SPLIT_TOP, fps) if zoom else ""
    if x0 - fx < 1e-4 and y0 - fy < 1e-4 and fx + fw - x1 < 1e-4 and fy + fh - y1 < 1e-4:
        return (f"[0:v]fps={config.OUT_FPS},crop=iw*{fw:.5f}:ih*{fh:.5f}:iw*{fx:.5f}:ih*{fy:.5f},"
                f"scale={W}:{SPLIT_TOP},setsar=1{zoomf}[cam];")
    even = lambda v: max(2, int(round(v / 2)) * 2)                                     # noqa: E731
    sw, sh = even(W * (x1 - x0) / fw), even(SPLIT_TOP * (y1 - y0) / fh)
    ox, oy = round(W * (x0 - fx) / fw), round(SPLIT_TOP * (y0 - fy) / fh)
    return (f"[0:v]fps={config.OUT_FPS},split=2[sbga][sbgb];"
            f"[sbga]scale=270:240:force_original_aspect_ratio=increase,crop=270:240,boxblur=6:2,"
            f"scale={W}:{SPLIT_TOP},eq=brightness=-0.14:saturation=1.15[tbg];"
            f"[sbgb]crop=iw*{x1 - x0:.5f}:ih*{y1 - y0:.5f}:iw*{x0:.5f}:ih*{y0:.5f},scale={sw}:{sh}[tfg];"
            f"[tbg][tfg]overlay={ox}:{oy},setsar=1{zoomf}[cam];")


# ---------------------------------------------------------------- new: following the person, blurring by hand
FOLLOW_STEP = 1 / 15      # how often the frame is moved, in seconds (smoothly, between the tracked points)
BLUR_MOST = 5             # boxes one clip can blur
FOLLOW_PART = 0.28        # how much of the frame, around its middle, is the person to follow


def _even(v):
    return max(2, int(round(v / 2)) * 2)


def _tracked(src, cache: Path, start, end, box, at, glide=True) -> list:
    """track.track, remembered in the clips folder: a re-make or a preview of the same clip doesn't look again."""
    key = hashlib.sha1(json.dumps([str(src), Path(src).stat().st_mtime, round(start, 2), round(end, 2),
                                   [round(v, 4) for v in box], round(at, 2), glide]).encode()).hexdigest()[:16]
    f = cache / "tracks" / f"{key}.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    path = track.track(src, start, end, box, at, glide=glide)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(path), encoding="utf-8")
    except OSError:
        pass
    return path


def follow_plan(src, cache, start, end, layout, frame, src_w, src_h, tl, ref=None):
    """The person kept in frame as they move (IRL on top, or the whole screen): what is in the middle of the frame
    halfway through the clip, where the frame was set, is followed through the clip, and the frame glides along with
    it. Returns {"old", "new", "cmds"}: the steady crop in the picture's recipe, the moving one, and its moves.
    None when there is nothing to follow (zoomed out, the whole picture shows anyway) or it can't be worked out."""
    if layout == "split" and frame:
        fx, fy, fw, fh = frame
        if fx < -1e-4 or fy < -1e-4 or fx + fw > 1 + 1e-4 or fy + fh > 1 + 1e-4:
            return None
        pw, ph, cw, ch = src_w, src_h, _even(fw * src_w), _even(fh * src_h)
        old = f"crop=iw*{fw:.5f}:ih*{fh:.5f}:iw*{fx:.5f}:ih*{fy:.5f},"
        win, c0 = (fw, fh), (fx + fw / 2, fy + fh / 2)
        make = lambda x, y: f"sendcmd=f=follow.txt,crop@fol={cw}:{ch}:{x}:{y},"          # noqa: E731
    elif layout == "crop":
        s = max(W / src_w, H / src_h)
        pw, ph, cw, ch = max(W, _even(src_w * s)), max(H, _even(src_h * s)), W, H
        old = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
        win, c0 = (W / pw, H / ph), (0.5, 0.5)
        make = lambda x, y: f"scale={pw}:{ph},sendcmd=f=follow.txt,crop@fol={W}:{H}:{x}:{y},"   # noqa: E731
    else:
        return None
    tw = win[0] * FOLLOW_PART
    th = min(win[1] * FOLLOW_PART, tw * src_w / src_h)        # about square, in pixels
    mid = ref if ref is not None and 0 <= ref <= end - start else (end - start) / 2   # when the frame was set
    try:
        path = _tracked(src, cache, start, end, [c0[0] - tw / 2, c0[1] - th / 2, tw, th], start + mid)
    except Exception:  # noqa: BLE001 - not followed: the frame simply stays where it was set
        return None
    if not path:
        return None
    ref = track.at_time(path, mid)

    def place(s):
        p = track.at_time(path, s)
        cx = min(1 - win[0] / 2, max(win[0] / 2, c0[0] + p[0] - ref[0]))
        cy = min(1 - win[1] / 2, max(win[1] / 2, c0[1] + p[1] - ref[1]))
        return (max(0, min(pw - cw, int(round((cx - win[0] / 2) * pw)))),
                max(0, min(ph - ch, int(round((cy - win[1] / 2) * ph)))))

    points, u = [], 0.0
    while u < tl.dur + FOLLOW_STEP:
        x, y = place(tl.source(u))
        points.append((u, {"crop@fol": {"x": x, "y": y}}))
        u += FOLLOW_STEP
    first = points[0][1]["crop@fol"]
    return {"old": old, "new": make(first["x"], first["y"]), "cmds": track.commands(points)}


def blur_plan(src, cache, start, end, blurs, src_w, src_h):
    """The boxes to blur, each following what it covers if asked: [{"chain", "cmds"}] to put on the source picture
    before anything else. Times are seconds of the clip (from start)."""
    out = []
    for i, b in enumerate((blurs or [])[:BLUR_MOST]):
        try:
            bx, by, bw, bh = (float(v) for v in b["box"])
        except (KeyError, TypeError, ValueError):
            continue
        w, h = _even(bw * src_w), _even(bh * src_h)
        if w < 8 or h < 8:
            continue
        r = max(2, min(w, h) // 6)
        cr = max(1, min(r, min(w, h) // 4 - 1))
        x0, y0 = int(bx * src_w), int(by * src_h)
        cmds = ""
        if b.get("follow"):
            try:
                path = _tracked(src, cache, start, end, [bx, by, bw, bh], start + float(b.get("at") or 0), glide=False)
            except Exception:  # noqa: BLE001 - not followed: the box stays where it was drawn
                path = []
            pts = []
            for t, cx, cy in path:
                x = max(0, min(src_w - w, int(round(cx * src_w - w / 2))))
                y = max(0, min(src_h - h, int(round(cy * src_h - h / 2))))
                pts.append((t, {f"crop@bc{i}": {"x": x, "y": y}, f"overlay@bo{i}": {"x": x, "y": y}}))
            if pts:
                cmds = track.commands(pts)
                x0, y0 = pts[0][1][f"crop@bc{i}"]["x"], pts[0][1][f"crop@bc{i}"]["y"]
        x0, y0 = max(0, min(src_w - w, x0)), max(0, min(src_h - h, y0))
        send = f"sendcmd=f=blur{i}.txt," if cmds else ""
        chain = (f"split=2[bm{i}][bk{i}];[bk{i}]{send}crop@bc{i}={w}:{h}:{x0}:{y0},boxblur=lr={r}:lp=3:cr={cr}:cp=3[bb{i}];"
                 f"[bm{i}][bb{i}]overlay@bo{i}={x0}:{y0}")
        out.append({"chain": chain, "cmds": cmds, "i": i})
    return out


def stack_split(facecam) -> int:
    """How tall the facecam band is in the stacked layout: the webcam's own shape at full width, kept between
    a third and a little under half of the frame, so the game below always has the most room."""
    fx, fy, fw, fh = (float(v) for v in facecam)
    natural = W * fh / max(1.0, fw)
    return int(round(max(STACK_CAM_MIN, min(STACK_CAM_MAX, natural)) / 2)) * 2


def _filter(layout, fg_h, facecam=None, pre="", zoom=None, fps=None, hq=False, source=None, cam_fps=0.0, frame=None,
            game_speed=1.0):
    """The picture part of the clip. `pre` runs first on the source (taking out dead air); `zoom` is the
    moments to punch in on: on the webcam in the stacked layout, on the whole frame otherwise. `source` is a
    picture already cut into its edit (and at its frame rate) to start from, instead of the source video."""
    fps = fps or config.OUT_FPS
    start = source if source else f"[0:v]fps={fps},{pre}"
    g = _layout_filter(layout, fg_h, facecam, zoom, fps, hq, cam_fps, frame, game_speed).replace(f"[0:v]fps={config.OUT_FPS},", start)
    if zoom and "[cam]" not in g:
        g = g[: g.rindex("[v0];")] + f",{_zoom_filter(zoom, W, H, fps)}[v0];"
    return g


def _game_speed(speed) -> str:
    """Faster or slower gameplay below the clip: its frames are given new times (it has no sound to change)."""
    return "" if not speed or abs(speed - 1) < 0.01 else f"setpts=(PTS-STARTPTS)/{speed:g},"


def _layout_filter(layout, fg_h, facecam=None, zoom=None, fps=None, hq=False, cam_fps=0.0, frame=None, game_speed=1.0):
    # A webcam that changes less often than the clip plays (a 15 fps camera in a 60 fps stream) is given its missing
    # frames by motion interpolation, on the small webcam picture before it is enlarged, so the face moves smoothly.
    smooth = ""
    if cam_fps and fps and cam_fps < 0.75 * fps:
        smooth = f",fps={cam_fps:g},{polish.CAM_SMOOTH.format(rate=fps)}"
    if layout == "split" and frame:
        # The clip, framed by hand, fills the top band; the gameplay video (input 1, no sound) fills the bottom.
        game_h = H - SPLIT_TOP
        return (_split_top(frame, zoom, fps or config.OUT_FPS)
                + f"[1:v]{_game_speed(game_speed)}fps={fps or config.OUT_FPS},scale={W}:{game_h}:force_original_aspect_ratio=increase,"
                  f"crop={W}:{game_h},setsar=1[game];[cam][game]vstack=inputs=2[v0];")
    if layout == "stack" and facecam:
        # The webcam fills the top band and the game fills everything under it, both edge to edge.
        fx, fy, fw, fh = (int(v) for v in facecam)
        if fw > 8 and fh > 8:
            cam_h = stack_split(facecam)
            game_h = H - cam_h
            return (f"[0:v]fps={config.OUT_FPS},split=2[g][fc];"
                    f"[fc]crop={fw}:{fh}:{fx}:{fy}{smooth},scale={W}:{cam_h}:force_original_aspect_ratio=increase,"
                    f"crop={W}:{cam_h}{',' + HQ_CAM_SHARPEN if hq and W * cam_h > 2.2 * fw * fh else ''}"
                    f"{',' + _zoom_filter(zoom, W, cam_h, fps) if zoom else ''},setsar=1[cam];"
                    f"[g]scale={W}:{game_h}:force_original_aspect_ratio=increase,crop={W}:{game_h},setsar=1[game];"
                    f"[cam][game]vstack=inputs=2[v0];")
    if layout == "gameplay" and facecam:
        # The game fills the screen, and the webcam sits in the top corner of it, so a viewer sees
        # the play and the face at the same time.
        fx, fy, fw, fh = (int(v) for v in facecam)
        if fw > 8 and fh > 8:
            pip_h = max(2, int(round(PIP_W * fh / fw)))
            return (f"[0:v]fps={config.OUT_FPS},split=2[base][fc];"
                    f"[base]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1[b];"
                    f"[fc]crop={fw}:{fh}:{fx}:{fy}{smooth},scale={PIP_W}:{pip_h},setsar=1[p];"
                    f"[b][p]overlay={W - PIP_W - PIP_MARGIN}:{PIP_MARGIN}[v0];")
    if layout == "crop" or (layout == "gameplay" and not facecam):
        return f"[0:v]fps={config.OUT_FPS},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1[v0];"
    return (f"[0:v]fps={config.OUT_FPS},split=2[a][b];"
            f"[a]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=6:2,"
            f"scale={W}:{H},eq=brightness=-0.14:saturation=1.15[bg];"
            f"[b]scale={W}:{fg_h}:force_original_aspect_ratio=increase,crop={W}:{fg_h}[fg];"
            f"[bg][fg]overlay=0:(H-h)/2,setsar=1[v0];")


def _hook_y(layout, hook_y, facecam=None):
    """Where the heading goes. In the gameplay layout the webcam sits in the top corner, so a heading
    across the top would run under it: it goes just below the picture instead."""
    if layout == "gameplay" and facecam and len(facecam) == 4 and facecam[2] > 8:
        return PIP_MARGIN + int(round(PIP_W * facecam[3] / facecam[2])) + 32
    return hook_y


_qsv_ok = None
HQ_FPS_MAX = 60           # top quality keeps the source's frame rate, up to this
HQ_SCALE = "lanczos+accurate_rnd+full_chroma_int"   # the sharpest way to resize, for top quality
HQ_CAM_SHARPEN = "unsharp=5:5:0.5:5:5:0"           # a light sharpen on a webcam blown up to the full width
DRAFT_FPS = 15            # a preview is made at half the frame rate: half the work, and plenty to judge it by
RENDER_SECONDS = 600      # one clip's video encode; far beyond normal, so a frozen encoder is stopped, not waited on


def render_clip(src: Path, out_dir: Path, name: str, clip: dict, words: list, src_w: int, src_h: int,
                speech=None, draft=False, background=None) -> dict:
    """Writes <name>.mp4, <name>.jpg and <name>.ass into out_dir. Returns file names.
    `speech` is what was said, for finding dead air when the captions are off (it defaults to `words`).
    `draft` makes a quick, small version to preview, with everything else the same.
    `background` is (gameplay video, where in it to start) for the IRL-on-top layout."""
    out_dir.mkdir(parents=True, exist_ok=True)
    start, end = clip["start"], clip["end"]
    layout, fg_h, hook_y, cap_y = geometry(src_w, src_h, clip.get("layout", "blur"))
    face = clip.get("facecam")
    if layout == "gameplay" and not (face and len(face) == 4):
        layout = "crop"     # no webcam found: the game fills the screen, which is still the right shape
    if layout == "stack" and not (face and len(face) == 4 and face[2] > 8 and face[3] > 8):
        # No webcam found: there is nothing to put on top, so the whole picture is kept, with blurred fill.
        layout, fg_h, hook_y, cap_y = geometry(src_w, src_h, "blur")
    if layout == "split" and not background:
        # No gameplay video to put below: the whole picture is kept, with blurred fill.
        layout, fg_h, hook_y, cap_y = geometry(src_w, src_h, "blur")
    frame = split_frame(clip.get("frame"), src_w, src_h) if layout == "split" else None
    hook_look = "box"
    if layout == "split":
        hook_y = SPLIT_TOP                               # on the line between the clip and the gameplay
        cap_y = SPLIT_TOP + int((H - SPLIT_TOP) * 0.62)
        hook_look = "outline"
    if layout == "stack":
        cam_h = stack_split(face)
        hook_y = cam_h                                   # on the line between the facecam and the game
        cap_y = cam_h + int((H - cam_h) * 0.62)          # over the game, clear of the app buttons at the bottom
        hook_look = "outline"
    hook_y = _hook_y(layout, hook_y, face)
    # new: the heading and captions where they were dragged to, as parts of the height
    for k in ("hook_pos", "cap_pos"):
        try:
            v = float(clip[k]) if clip.get(k) is not None else None
        except (TypeError, ValueError):
            v = None
        if v is not None:
            v = int(H * max(0.04, min(0.96, v)))
            hook_y, cap_y = (v, cap_y) if k == "hook_pos" else (hook_y, v)
    shown = words if clip.get("captions", True) else []
    fx = _extras(src, clip, start, end, shown, speech if speech is not None else words, hook_y, cap_y)
    fx["glyphs"] = list(fx.get("sticker_glyphs") or [])  # typed emoji (and the stickers' emoji), laid on in colour
    fx["follow"] = (follow_plan(src, out_dir, start, end, layout, frame, src_w, src_h, fx["tl"], clip.get("follow_at"))
                    if clip.get("follow") and layout in ("split", "crop") else None)
    fx["blurs"] = blur_plan(src, out_dir, start, end, clip.get("blurs"), src_w, src_h)
    if fx["words"] is not None:
        # The edit changed (parts out, a teaser, a slowed moment) or the words were marked: everything drawn on the
        # clip is placed where it now plays.
        ass = build_ass(fx["words"], 0.0, fx["dur"], clip.get("hook", ""), clip.get("style", "bounce"),
                        clip.get("highlight_words", []), hook_y, cap_y, hook_look, fx["ass"], fx["glyphs"])
    else:
        ass = build_ass(shown, start, end, clip.get("hook", ""), clip.get("style", "bounce"),
                        clip.get("highlight_words", []), hook_y, cap_y, hook_look, fx["ass"], fx["glyphs"])
    if fx["emoji"]:
        st = STYLES.get(clip.get("style", "bounce"), STYLES["bounce"])
        fx["emoji_y"] = int(cap_y - _Font.get(st["font"]).em(st["size"]) * 0.55 - 24 - EMOJI_SIZE)
    # The clip is made in a short work folder and moved into place afterwards. The caption step of ffmpeg cannot
    # open files whose full path is longer than 260 characters on Windows, which a data folder deep inside other
    # folders easily reaches. Inside the work folder every name is short and relative (a drive colon would also
    # break the filter syntax).
    work = Path(tempfile.mkdtemp(prefix="pk"))
    try:
        if layout in FACECAM_LAYOUTS and face and not draft:
            fx["cam_fps"] = polish.webcam_rate(src, start, end, face, frame_rate(src))
        out = _render_in(work, src, out_dir, name, start, end, layout, fg_h, ass, face=face, fx=fx, draft=draft,
                         hq=bool(clip.get("hq")), frame=frame, background=background if layout == "split" else None)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    out["cut"] = fx["quiet"]          # seconds of dead air taken out (the parts cut by hand are not counted)
    out["pos_used"] = [round(hook_y / H, 4), round(cap_y / H, 4)]   # where the heading and captions sit
    out["length"] = round(fx["dur"], 2)  # how long the finished clip plays
    t = fx.get("teaser")
    out["teaser"] = [round(start + t[0], 2), round(start + t[1], 2)] if t else None   # the cold open used, in the source
    return out


def _merge(parts) -> list:
    out = []
    for a, b in sorted(parts):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _extras(src, clip, start, end, shown, speech, hook_y=300, cap_y=1380) -> dict:
    """What the asked-for touches add to this clip: the edit (dead air and cut parts out, a teaser up front, a
    slowed moment), the moments to zoom on and shake, emoji, what is drawn on top, the sound effects and the colour.
    Any of them that can't be worked out is simply left off; the clip is still made."""
    dur = end - start
    fx = {"zoom": [], "emoji": [], "dur": dur, "quiet": 0, "words": None, "ass": [], "sounds": {}, "mutes": [],
          "look": "", "loop": bool(clip.get("loop")), "clean": bool(clip.get("clean_audio"))}
    rel = lambda ws: [dict(w, s=w["s"] - start, e=w["e"] - start) for w in ws if start - 0.05 <= w["s"] < end]  # noqa: E731
    said = rel(speech)
    # the parts cut out by hand, in seconds of this clip
    skip = [(round(max(0.0, a - start), 2), round(min(dur, b - start), 2)) for a, b in clip.get("skip") or []]
    skip = [(a, b) for a, b in skip if b - a > 0.05]
    levels = None
    if polish.wants_levels(clip):
        try:
            levels = clip_levels(src, start, end)
        except Exception:  # noqa: BLE001
            levels = None
    if clip.get("cut_silence"):
        quiet = quiet_cuts([dict(w, s=w["s"] - start, e=w["e"] - start) for w in speech], levels, dur)
        fx["quiet"] = round(sum(b - a for a, b in quiet), 1)
        skip += quiet
    cuts = _merge(skip)
    big = polish.biggest_moment(levels, dur)
    teaser = None
    if clip.get("cold_open"):
        # chosen by hand after the clip was made, or else the AI's best line, or else the words around the loudest moment
        at = clip.get("cold_at")
        teaser = (polish.hand_teaser(clip["cold_hand"], dur) if clip.get("cold_hand")
                  else polish.snap_teaser(said, at[0], at[1], dur) if at else polish.teaser_near(said, big, dur))
    fx["teaser"] = teaser
    ramp = polish.ramp_for(levels, dur, cuts) if clip.get("ramp") else None
    tl = polish.Timeline(dur, cuts, teaser, ramp)
    fx["tl"], fx["dur"] = tl, tl.dur

    # the words: marked when shouted, starred when sworn, then placed where they play
    words = rel(shown)
    if clip.get("react"):
        words = polish.mark_loud(words, levels)
    beeps = []
    how = polish.bleep_how(clip)                 # new: beep over it, mute it, muffle it, or only star the captions
    if clip.get("bleep"):
        for w in said if how != "text" else ():
            if polish.is_swear(w["w"]):
                beeps.append((w["s"] - 0.03, w["e"] + 0.03))
        words = [dict(w, w=polish.masked(w["w"])) if polish.is_swear(w["w"]) else w for w in words]
    if not tl.plain or clip.get("react") or clip.get("bleep"):
        fx["words"] = tl.words(words)
    placed = fx["words"] if fx["words"] is not None else words

    # big moments: a punch-in, a shake and a flash, a boom
    loud = loud_moments(levels, dur) if any(clip.get(k) for k in ("zoom", "impact", "sfx")) else []
    loud_at = [x for x in (tl.main(t) for t in loud) if x is not None]
    spec = {"moments": loud_at if clip.get("zoom") else [], "alt": [], "shakes": loud_at if clip.get("impact") else []}
    if clip.get("jumpcut"):
        spec["alt"] = [s for i, s in enumerate(tl.stretches()) if i % 2 == 1]
    if spec["moments"] or spec["alt"] or spec["shakes"]:
        fx["zoom"] = spec if (spec["alt"] or spec["shakes"]) else spec["moments"]
    if clip.get("emoji"):
        base = placed if shown else tl.words(said)
        fx["emoji"] = emoji_moments(base, tl.dur, clip.get("highlight_words", []))

    # drawn on top
    if clip.get("impact"):
        fx["ass"] += flash_events(loud_at)
    if clip.get("callouts"):
        items = clip.get("callout_list")
        if items is None and big is not None and big >= 2.5:
            items = [{"t": big - 1.6, "text": "WAIT FOR IT"}]
        marks = []
        for it in items or []:
            t = tl.main(float(it["t"]))
            if t is not None and t < tl.dur - 1.0 and all(abs(t - m) > 2.0 for m, _ in marks):
                marks.append((t, it["text"]))
        fx["ass"] += callout_events(marks, (hook_y + cap_y) / 2)
    if clip.get("stickers"):            # new: reaction stickers, where the AI put them or by the words and loudness
        items = clip.get("sticker_list")
        if items is None:
            items = polish.stickers_by_rule(said, loud_moments(levels, dur), dur)
        marks = []
        for it in items or []:
            t = tl.main(float(it.get("t", -1)))
            if t is not None and t < tl.dur - 0.8 and all(abs(t - m) > 2.5 for m, _ in marks):
                marks.append((t, it.get("kind")))
        ev, fx["sticker_glyphs"] = sticker_events(marks[:polish.STICKER_MOST], hook_y + (cap_y - hook_y) * 0.32)
        fx["ass"] += ev
        fx["pops"] = [t for t, _ in marks[:polish.STICKER_MOST]]
    if clip.get("progress"):
        fx["ass"] += progress_events(tl.dur)
    if clip.get("endcard") and tl.dur > ENDCARD_SHOW + 2:
        fx["ass"] += endcard_events(tl.dur, clip.get("end_text") or "FOLLOW FOR MORE", clip.get("handle") or "")

    # sound
    if clip.get("sfx"):
        fx["sounds"] = {"whooshes": tl.joins, "booms": loud_at[:3],
                        "risers_to": [t for t in [tl.main(big) if big is not None else None] if t and t >= 1.8]}
    for a, b in beeps:
        for t in tl.at(max(0.0, a)):
            fx["mutes"].append((round(t, 3), round(t + b - a, 3)))
    if fx.get("pops"):
        fx["sounds"]["pops"] = fx["pops"]
    if fx["mutes"] and how == "beep":
        fx["sounds"]["beeps"] = fx["mutes"]
    fx["mute_how"] = how                         # mute or muffle: no beep to cover it, so the sound fades out and in
    placed = [(float(m["t"]), m["file"], float(m.get("v", 1.0))) for m in clip.get("sound_files") or []
              if 0 <= float(m["t"]) < tl.dur]
    if placed:                                    # new: sound effects put on the clip by hand, at their place in it
        fx["sounds"]["placed"] = placed

    # colour
    look = clip.get("look") or ""
    if look in polish.LOOKS and look:
        fx["look"] = polish.look_filter(look, polish.brightness(src, start, end) if look == "auto" else None)
    return fx


def hq_rate(src) -> int:
    """The frame rate a top-quality clip is made at: the source's own (a 60 fps stream stays 60), never more than
    HQ_FPS_MAX, and the usual rate when it can't be told."""
    r = frame_rate(src)
    if r < 12:
        return config.OUT_FPS
    return int(min(HQ_FPS_MAX, round(r)))


LOOP_BLEND = 0.35         # seconds the end fades into the first frame, so a replay runs on without a jump


def _glyph_pictures(work: Path, glyphs) -> dict:
    """{(picture file, size): [places]} for the typed emoji, the pictures written into the work folder."""
    out, made = {}, {}
    for g in glyphs:
        if g["e"] not in made:
            pic = f"g{len(made)}.png"
            made[g["e"]] = pic if emoji_picture(g["e"], work / pic) else None
        if made[g["e"]] and g["b"] - g["a"] >= 0.02:
            out.setdefault((made[g["e"]], g["size"]), []).append(g)
    return out


def _edit_filter(tl, rate) -> str:
    """The source cut into the pieces of the edit and joined in order, picture and sound: [tv] and [ta]."""
    n = len(tl.segs)
    v = f"[0:v]fps={rate},split={n}" + "".join(f"[s{i}]" for i in range(n)) + ";"
    # The sound is brought to 48 kHz before it is cut: cutting a 44.1 kHz stream at times that fall between its
    # samples, then joining the pieces, left the start of the clip with a tangle of tiny sound packets and one
    # 2-second one. Browsers shrug that off; the Windows player stuttered for the first seconds trying to follow it.
    a = "[0:a:0]aresample=48000,asplit=" + str(n) + "".join(f"[q{i}]" for i in range(n)) + ";"
    join = ""
    for i, (x, y, sp, _o, _k) in enumerate(tl.segs):
        length = (y - x) / sp
        v += f"[s{i}]trim=start={x:.3f}:end={y:.3f},setpts=(PTS-STARTPTS)/{sp}[p{i}];"
        tempo = f",atempo={sp}" if sp != 1 else ""
        fade = f",afade=t=in:d=0.008,afade=t=out:st={max(0.0, length - 0.008):.3f}:d=0.008"   # no click at a join
        a += f"[q{i}]atrim=start={x:.3f}:end={y:.3f},asetpts=PTS-STARTPTS{tempo}{fade}[r{i}];"
        join += f"[p{i}][r{i}]"
    return v + a + join + f"concat=n={n}:v=1:a=1[tv0][ta];[tv0]fps={rate}[tv];"


def _render_in(work: Path, src: Path, out_dir: Path, name: str, start, end, layout, fg_h, ass: str, face=None,
               fx=None, draft=False, hq=False, frame=None, background=None) -> dict:
    global _qsv_ok
    fx = fx or {"zoom": [], "emoji": [], "dur": end - start}
    tl = fx.get("tl")
    plain = tl is None or tl.plain
    (work / f"{name}.ass").write_text(ass, encoding="utf-8")
    (work / "f").mkdir()
    for f in config.FONTS_DIR.glob("*.ttf"):
        shutil.copyfile(f, work / "f" / f.name)
    rate = DRAFT_FPS if draft else hq_rate(src) if hq else config.OUT_FPS
    fc = "" if plain else _edit_filter(tl, rate)
    fc += _filter(layout, fg_h, face, "", fx["zoom"] or None, rate, hq and not draft, source=None if plain else "[tv]",
                  cam_fps=fx.get("cam_fps") or 0.0, frame=frame,
                  game_speed=background[2] if background and len(background) > 2 else 1.0)
    fol = fx.get("follow")
    if fol and fol["old"] in fc:              # new: the frame glides along with the person
        (work / "follow.txt").write_text(fol["cmds"], encoding="utf-8")
        fc = fc.replace(fol["old"], fol["new"], 1)
    if fx.get("blurs"):                       # new: boxes blurred on the source picture, before anything else
        pre, last = "", "0:v"
        for b in fx["blurs"]:
            if b["cmds"]:
                (work / f"blur{b['i']}.txt").write_text(b["cmds"], encoding="utf-8")
            pre += f"[{last}]{b['chain']}[bs{b['i']}];"
            last = f"bs{b['i']}"
        fc = pre + fc.replace("[0:v]", f"[{last}]")
    if fx.get("look"):
        fc = fc[: fc.rindex("[v0];")] + f",{fx['look']}[v0];"
    if fx.get("loop") and fx["dur"] > 3:
        # the end fades into the clip's own first frame, so when it plays again there is no jump
        fc += (f"[v0]split=2[lm][lf];[lf]trim=end_frame=1,loop=loop=-1:size=1,setpts=N/{rate}/TB,"
               f"trim=duration={LOOP_BLEND}[lff];[lm][lff]xfade=transition=fade:duration={LOOP_BLEND}:"
               f"offset={fx['dur'] - LOOP_BLEND:.3f}[v0l];")
        vin = "v0l"
    else:
        vin = "v0"
    # Every extra input below is eight entries long, so the number of the next one is 1 + len(inputs) // 8.
    inputs = []
    if background:      # the gameplay video, input 1: from its chosen point, starting again if it runs out
        # (played faster, more of it is needed; played slower, less)
        need = fx["dur"] * (background[2] if len(background) > 2 else 1.0) + 0.2
        inputs += ["-stream_loop", "-1", "-ss", f"{background[1]:.2f}", "-t", f"{need:.2f}", "-i", str(background[0])]
    glyphs = _glyph_pictures(work, fx.get("glyphs") or [])
    cover_t = min(1.2, fx["dur"] / 2)
    look = []
    if not draft:      # new: the same moment without any text on it, for the live look in the editor
        fc += f"[{vin}]split=2[{vin}m][lookv];[lookv]trim=start={cover_t:.2f},setpts=PTS-STARTPTS[look];"
        vin = f"{vin}m"
        look = ["-map", "[look]", "-frames:v", "1", "-q:v", "4", f"{name}.look.jpg"]
    if fx["emoji"] or glyphs:
        fc += f"[{vin}]ass={name}.ass:fontsdir=f[c0];"
        last, y0 = "c0", fx.get("emoji_y", H // 2)
        for i, (a, b, code) in enumerate(fx["emoji"]):
            k = 1 + len(inputs) // 8
            inputs += ["-loop", "1", "-framerate", str(rate), "-t", f"{fx['dur']:.2f}", "-i", str(EMOJI_DIR / f"{code}.png")]
            fade_out = max(a, b - 0.15)
            fc += (f"[{k}:v]format=rgba,scale={EMOJI_SIZE}:{EMOJI_SIZE},fade=t=in:st={a:.2f}:d=0.12:alpha=1,"
                   f"fade=t=out:st={fade_out:.2f}:d=0.15:alpha=1[e{i}];"
                   f"[{last}][e{i}]overlay=x={(W - EMOJI_SIZE) // 2}:y='{y0}+36*max(0,1-(t-{a:.2f})/0.18)'"
                   f":enable='between(t,{a:.2f},{b:.2f})'[c{i + 1}];")
            last = f"c{i + 1}"
        # typed emoji: one picture per emoji and size, copied for each place it shows
        n = 0
        for (pic, size), places in glyphs.items():
            k = 1 + len(inputs) // 8
            inputs += ["-loop", "1", "-framerate", str(rate), "-t", f"{fx['dur']:.2f}", "-i", pic]
            fc += f"[{k}:v]format=rgba,scale={size}:{size},split={len(places)}" + "".join(f"[g{n + j}]" for j in range(len(places))) + ";"
            for g in places:
                fade = f"fade=t=in:st={g['a']:.2f}:d={g['fade']:.2f}:alpha=1" if g["fade"] else "null"
                fc += (f"[g{n}]{fade}[gf{n}];[{last}][gf{n}]overlay=x={g['x'] - size // 2}:y={g['y'] - size // 2}"
                       f":enable='between(t,{g['a']:.2f},{g['b']:.2f})'[t{n}];")
                last = f"t{n}"
                n += 1
        fc += f"[{last}]null[v]"
    else:
        fc += f"[{vin}]ass={name}.ass:fontsdir=f[v]"
    if hq and not draft:                       # every resize done the sharpest way
        fc = re.sub(r"(scale=[^,;\[\]]+)", rf"\1:flags={HQ_SCALE}", fc)
    if draft:                                  # a preview: made at half size, so it is ready quickly
        fc = fc.replace("[v]", "[vf]") + f";[vf]scale={W // 2}:{H // 2}[v]"

    # the sound: as it was, or through the asked-for touches
    snd = fx.get("sounds") or {}
    extra_track = bool(snd) and polish.fx_track(work / "fx.wav", fx["dur"], **snd)
    # New: with sound effects put on by hand, the clip's sound is also kept without them, so the Sound effects
    # window can play the clip with the effects as they are being placed, without hearing the old ones twice.
    base_out, base_track, base_audio = bool(extra_track and snd.get("placed") and not draft), False, []
    if base_out:
        rest = {k: v for k, v in snd.items() if k != "placed"}
        base_track = bool(rest) and polish.fx_track(work / "fxbase.wav", fx["dur"], **rest)
        base_audio = ["-map", "[ab]", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", f"{name}.base.m4a"]
    chain = []
    if fx.get("mutes") and fx.get("mute_how") == "muffle":
        chain.append(polish.muffle_filter(fx["mutes"]))
    elif fx.get("mutes") and fx.get("mute_how") == "mute":
        chain.append(polish.mute_filter(fx["mutes"]))
    elif fx.get("mutes"):
        chain.append("volume=volume=0:enable='" + "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in fx["mutes"]) + "'")
    if fx.get("clean"):
        chain.append(polish.VOICE_CLEAN)
    chain.append("loudnorm=I=-14:TP=-1.5:LRA=11")
    tail = ""
    if fx.get("loop") and fx["dur"] > 3:
        tail = f",afade=t=in:d=0.06,afade=t=out:st={fx['dur'] - 0.3:.3f}:d=0.3"
    if plain and not extra_track and len(chain) == 1 and not tail:
        sound = ["-map", "0:a:0", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11"]          # exactly as always
    else:
        a_in = "[0:a:0]" if plain else "[ta]"
        # Every sound frame is then given a clean, gapless time from its place in the stream, so any player
        # follows it smoothly from the first second.
        clean = ",aresample=48000,asetpts=N/SR/TB"
        if extra_track:
            k = 1 + len(inputs) // 8              # every picture above is one input of eight words
            inputs += ["-i", "fx.wav"]
            split = ""
            if base_out:                          # new: the voice also kept apart, for the sound without the hand-put effects
                split, base_in = ",asplit=2[am][amb]", "[amb]"
            fc += (f";{a_in}{','.join(chain)},aresample=48000{split if split else '[am]'};[{k}:a]aresample=48000[ax];"
                   f"[am][ax]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.95{tail}{clean}[a]")
            if base_out and base_track:
                inputs += ["-i", "fxbase.wav"]
                fc += (f";[{k + 1}:a]aresample=48000[axb];{base_in}[axb]amix=inputs=2:normalize=0:duration=first,"
                       f"alimiter=limit=0.95{tail}{clean}[ab]")
            elif base_out:
                fc += f";{base_in}anull{tail}{clean}[ab]"
        else:
            fc += f";{a_in}{','.join(chain)}{tail}{clean}[a]"
        sound = ["-map", "[a]"]
    base = (["-ss", f"{start:.2f}", "-t", f"{end - start:.2f}", "-i", str(src)] + inputs
            + ["-filter_complex", fc, "-map", "[v]"] + sound
            + ["-c:a", "aac", "-b:a", "256k" if hq and not draft else "160k", "-ar", "48000", "-movflags", "+faststart"]
            + (["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"] if hq and not draft else [])
            + ["-pix_fmt"])
    encoders = []
    if draft:
        # A preview: the quickest encode, and the source read without its finest smoothing (reading it is most of
        # the time a clip takes on a small machine; the difference can't be seen in a preview).
        encoders.append(("draft", ["yuv420p", "-c:v", "libx264", "-crf", "28", "-preset", "ultrafast"], ["-skip_loop_filter", "all"]))
    elif hq:
        # Top quality: a fine encode, not a quick one. Fine detail, dark scenes and fast motion stay clean. The
        # graphics chip does it when it can (measured: as good as the slow software encode, four times sooner).
        if _qsv_ok is not False:
            encoders.append(("qsv", ["nv12", "-c:v", "h264_qsv", "-global_quality", "18", "-preset", "veryslow",
                                     "-profile:v", "high"]))
        encoders.append(("hq", ["yuv420p", "-c:v", "libx264", "-crf", "16", "-preset", "fast", "-profile:v", "high",
                                "-x264-params", "aq-mode=3"]))
    elif _qsv_ok is not False:
        encoders.append(("qsv", ["nv12", "-c:v", "h264_qsv", "-global_quality", "23", "-preset", "fast"]))
    if not draft and not hq:                   # the usual encode, and the fallback for the quick one
        encoders.append(("x264", ["yuv420p", "-c:v", "libx264", "-crf", "21", "-preset", "veryfast"]))
    err = None
    for label, enc, *read in encoders:
        cmd = ["ffmpeg", "-y", "-v", "error"] + (read[0] if read else []) + base + enc + [f"{name}.mp4"] + look + base_audio
        p = subprocess.run(cmd, cwd=work, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", creationflags=NO_WINDOW, timeout=RENDER_SECONDS)
        if p.returncode == 0:
            if label == "qsv":
                _qsv_ok = True
            break
        err = p.stderr[-1200:]
        if label == "qsv":
            _qsv_ok = False
    else:
        raise RuntimeError(f"Render failed: {err}")
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{cover_t:.2f}", "-i", f"{name}.mp4", "-frames:v", "1",
         "-q:v", "3", f"{name}.jpg"], cwd=work)
    for ext in ("mp4", "jpg", "ass", "look.jpg", "base.m4a"):
        if ext not in ("look.jpg", "base.m4a") or (work / f"{name}.{ext}").is_file():
            shutil.move(str(work / f"{name}.{ext}"), str(out_dir / f"{name}.{ext}"))
        elif ext == "base.m4a" and not draft:
            (out_dir / f"{name}.{ext}").unlink(missing_ok=True)      # no hand-put sounds now: no sound without them
    return {"file": f"{name}.mp4", "cover": f"{name}.jpg", "layout": layout, "sounds_baked": bool(base_audio)}
