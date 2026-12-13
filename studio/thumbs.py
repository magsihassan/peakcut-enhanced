"""New: thumbnails for clips, made in the "Thumbnail maker" window of the clip editor.

A thumbnail is built from a picture of the original video (not the finished clip, so no captions are in the way):
the strongest moments are found by how sharp, colourful, well lit and loud they are; the picture is given colour and
punch; then the words, a colour, an arrow or circle and an emoji are laid on in one of a few tried styles. Two shapes:
wide for YouTube videos, tall for Shorts, TikTok and Reels covers."""
import io
import math
import subprocess
from pathlib import Path

import numpy as np

from . import render
from .media import NO_WINDOW

SHAPES = {"wide": (1280, 720), "tall": (1080, 1920)}
STYLES = {"bold": "Big words", "banner": "Banner", "spotlight": "Spotlight", "panel": "Framed",
          "versus": "Before and after", "clean": "Clean"}
COLOURS = {"yellow": (255, 212, 0), "red": (255, 45, 45), "green": (61, 255, 110), "cyan": (34, 211, 255),
           "pink": (255, 62, 165), "orange": (255, 138, 0)}
LIGHT = ("yellow", "green", "cyan", "orange")          # colours dark words read well on
EMOJI = ("😱", "😂", "🔥", "💀", "🤯", "😳", "💰", "🚨", "❌", "✅", "👀", "😭")
MOMENTS = 6                # strong moments offered to pick from
SAMPLES = 32               # pictures looked at across a clip to find them
FONTS = Path(render.__file__).resolve().parent / "fonts"


# ---------------------------------------------------------------- the pictures
def _source(job, clip):
    if clip.get("src") and Path(clip["src"]).is_file():
        return Path(clip["src"]), clip.get("src_offset", 0.0)
    if job.get("source_path") and Path(job["source_path"]).is_file():
        return Path(job["source_path"]), 0.0
    raise FileNotFoundError("The original video is no longer here, so pictures can't be taken from it.")


def _z(v):
    v = np.asarray(v, dtype=float)
    return (v - v.mean()) / (v.std() + 1e-9)


def moments(job, clip) -> list:
    """The strongest moments of a clip for a thumbnail, in seconds of the video, in time order. Found once."""
    span = [round(clip["start"], 2), round(clip["end"], 2)]
    got = clip.get("thumb_moments") or {}
    if got.get("for") == span and got.get("at"):
        return got["at"]
    src, off = _source(job, clip)
    a, b = clip["start"] + 0.2, max(clip["start"] + 0.5, clip["end"] - 0.2)
    dur = b - a
    w, h = 192, 108
    p = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, a - off):.2f}", "-t", f"{dur:.2f}", "-i", str(src),
                        "-an", "-vf", f"fps={SAMPLES / dur:.5f},scale={w}:{h},format=rgb24", "-f", "rawvideo", "-"],
                       capture_output=True, timeout=180, creationflags=NO_WINDOW)
    n = len(p.stdout) // (w * h * 3)
    if p.returncode != 0 or n == 0:
        at = [round(a + dur * (i + 0.5) / MOMENTS, 2) for i in range(MOMENTS)]
    else:
        f = np.frombuffer(p.stdout[: n * w * h * 3], dtype=np.uint8).reshape(n, h, w, 3).astype(np.float32) / 255
        times = a + (np.arange(n) + 0.5) * dur / n
        g = f.mean(axis=3)
        lap = 4 * g[:, 1:-1, 1:-1] - g[:, :-2, 1:-1] - g[:, 2:, 1:-1] - g[:, 1:-1, :-2] - g[:, 1:-1, 2:]
        sharp = np.log(lap.var(axis=(1, 2)) + 1e-6)                     # in focus, not blurred by movement
        bright = g.mean(axis=(1, 2))
        exposure = 1 - np.clip(np.abs(bright - 0.48) * 2.2, 0, 1)      # neither too dark nor washed out
        rg = f[..., 0] - f[..., 1]
        yb = 0.5 * (f[..., 0] + f[..., 1]) - f[..., 2]
        colour = np.sqrt(rg.std(axis=(1, 2)) ** 2 + yb.std(axis=(1, 2)) ** 2) + 0.3 * np.sqrt(rg.mean(axis=(1, 2)) ** 2 + yb.mean(axis=(1, 2)) ** 2)
        contrast = g.std(axis=(1, 2))
        d = np.abs(np.diff(g, axis=0)).mean(axis=(1, 2))
        change = np.minimum(np.concatenate([[d[0] if len(d) else 0], d]), np.concatenate([d, [d[-1] if len(d) else 0]]))
        loud = np.zeros(n)
        try:                                                           # a loud moment is usually a reaction
            lv = render.clip_levels(src, a - off, b - off)
            if lv is not None and len(lv):
                for i, t in enumerate(times):
                    j = int((t - a) / render.LEVEL_STEP)
                    loud[i] = lv[max(0, j - 5): j + 6].max() if j - 5 < len(lv) else lv[-1]
        except Exception:  # noqa: BLE001
            pass
        score = _z(sharp) + 0.6 * _z(colour) + 0.4 * _z(contrast) + 1.5 * exposure + 0.7 * _z(loud) - 0.8 * _z(change)
        gap = max(1.0, dur / 12)
        at = []
        for i in np.argsort(-score):
            if all(abs(times[i] - x) >= gap for x in at):
                at.append(float(times[i]))
            if len(at) == MOMENTS:
                break
        at = sorted(round(x, 2) for x in at)
    clip["thumb_moments"] = {"for": span, "at": at}
    return at


def picture(job, clip, at: float, small=False) -> Path:
    """A picture of the original video at a moment of the clip (kept, so it is only taken once)."""
    at = round(min(max(float(at), clip["start"]), clip["end"] - 0.05), 2)
    src, off = _source(job, clip)
    out = Path(job["dir"]) / "clips" / "thumbs" / f"{clip['id']}-{int(round(at * 100))}{'-s' if small else ''}.jpg"
    if out.is_file():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    scale = "scale=360:-2" if small else "scale='min(1920,iw)':-2"
    p = subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, at - off):.2f}", "-i", str(src),
                        "-frames:v", "1", "-vf", scale, "-q:v", "4" if small else "2", str(out)],
                       capture_output=True, timeout=60, creationflags=NO_WINDOW)
    if p.returncode != 0 or not out.is_file():
        raise FileNotFoundError("Couldn't take a picture from the video at that moment.")
    return out


def focus_of(job, clip) -> list:
    """Where the person most likely is, as parts of the picture: the part chosen for the top of an IRL + gameplay
    clip, or the middle, a little high (where a face usually is)."""
    w, h = job.get("width") or 0, job.get("height") or 0
    fr = clip.get("frame")
    if fr and w and h:
        return [round((fr[0] + fr[2] / 2) / w, 3), round((fr[1] + fr[3] * 0.42) / h, 3)]
    return [0.5, 0.42]


def _cam(job, clip):
    """The streamer's webcam, as parts of the picture, when the video has one."""
    box, w, h = clip.get("facecam") or job.get("facecam"), job.get("width") or 0, job.get("height") or 0
    if not box or not w or not h:
        return None
    return [box[0] / w, box[1] / h, box[2] / w, box[3] / h]


# ---------------------------------------------------------------- drawing helpers
def _pil():
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, ImageStat
    return Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps, ImageStat


def _grade(im, punch=1.0):
    """Colour and punch, the way thumbnails are graded: fuller colour, more contrast, dark pictures lifted, crisper."""
    Image, _D, ImageEnhance, ImageFilter, _F, ImageOps, ImageStat = _pil()
    im = ImageOps.autocontrast(im, cutoff=0.6)
    mean = ImageStat.Stat(im.convert("L")).mean[0] / 255
    if mean < 0.4:
        g = math.log(0.45) / math.log(max(mean, 0.05))
        lut = [int(255 * (i / 255) ** g) for i in range(256)]
        im = im.point(lut * 3)
    im = ImageEnhance.Color(im).enhance(1 + 0.35 * punch)
    im = ImageEnhance.Contrast(im).enhance(1 + 0.12 * punch)
    return im.filter(ImageFilter.UnsharpMask(radius=2, percent=int(80 * punch), threshold=2))


def _cover(im, W, H, focus, zoom=1.0):
    """The picture filling W x H, cut around the focus point. Returns (picture, where the focus ended up)."""
    Image = _pil()[0]
    s = max(W / im.width, H / im.height) * zoom
    nw, nh = max(W, round(im.width * s)), max(H, round(im.height * s))
    big = im.resize((nw, nh), Image.LANCZOS)
    fx, fy = focus[0] * nw, focus[1] * nh
    left = int(min(max(fx - W / 2, 0), nw - W))
    top = int(min(max(fy - H / 2, 0), nh - H))
    return big.crop((left, top, left + W, top + H)), (fx - left, fy - top)


BAND = (0.17, 0.56)          # a tall thumbnail of a wide video: where the picture sits (top, height, as parts of H)


def _stage(im, W, H, focus, zoom=1.0):
    """The picture filling W x H. A wide video in a tall thumbnail would have to be blown up almost twice to fill
    it (blurry, and mostly ceiling), so there the picture goes across the middle at about its real size, over a
    dark, blurred copy of itself, with soft edges. Returns (picture, where the focus ended up)."""
    if W / H > 0.8 or im.width / im.height < 0.75:
        return _cover(im, W, H, focus, zoom)
    Image, _D, ImageEnhance, ImageFilter, *_ = _pil()
    bg, _t = _cover(im, W, H, focus, 1.0)
    bg = bg.resize((W // 10, H // 10), Image.BILINEAR).filter(ImageFilter.GaussianBlur(3)).resize((W, H), Image.BICUBIC)
    bg = ImageEnhance.Brightness(ImageEnhance.Color(bg).enhance(0.8)).enhance(0.5)
    y0, bh = int(H * BAND[0]), int(H * BAND[1])
    band, (tx, ty) = _cover(im, W, bh, focus, zoom)
    fade = int(bh * 0.08)
    a = np.ones(bh, np.float32)
    ramp = np.linspace(0, 1, fade, dtype=np.float32) ** 1.4
    a[:fade], a[bh - fade:] = ramp, ramp[::-1]
    mask = Image.fromarray((np.repeat(a[:, None], W, axis=1) * 255).astype(np.uint8))
    bg.paste(band, (0, y0), mask)
    return bg, (tx, ty + y0)


def _vignette(im, amount=0.35):
    Image = _pil()[0]
    W, H = im.size
    y, x = np.ogrid[0:H, 0:W]
    r = np.sqrt(((x - W / 2) / (W / 2)) ** 2 + ((y - H / 2) / (H / 2)) ** 2) / math.sqrt(2)
    shade = np.clip(1 - amount * np.clip((r - 0.45) / 0.55, 0, 1) ** 1.6, 0, 1)
    a = np.asarray(im).astype(np.float32) * shade[..., None]
    return Image.fromarray(a.clip(0, 255).astype(np.uint8))


def _shade(im, where, strength=0.75, reach=0.5):
    """A dark fade from one edge (bottom, top or left), so words over it stand out on any picture."""
    Image = _pil()[0]
    W, H = im.size
    if where in ("bottom", "top"):
        u = np.linspace(0, 1, H)
        u = u if where == "bottom" else u[::-1]
        a = np.clip((u - (1 - reach)) / reach, 0, 1) ** 1.3 * strength
        mask = np.repeat(a[:, None], W, axis=1)
    else:
        u = np.linspace(1, 0, W)
        a = np.clip((u - (1 - reach)) / reach, 0, 1) ** 1.3 * strength
        mask = np.repeat(a[None, :], H, axis=0)
    arr = np.asarray(im).astype(np.float32) * (1 - mask[..., None])
    return Image.fromarray(arr.clip(0, 255).astype(np.uint8))


def _font(name, size):
    ImageFont = _pil()[4]
    return ImageFont.truetype(str(FONTS / render.FONT_FILES[name]), max(8, int(size)))


def _lines(words, font_name, max_w, max_h, most_lines, start):
    """The biggest size the words fit at: (size, font, [[(word, index)]])."""
    size = start
    while True:
        f = _font(font_name, size)
        lines, cur = [], []
        for i, w in enumerate(words):
            test = " ".join(x for x, _ in cur + [(w, i)])
            if not cur or f.getlength(test) <= max_w:
                cur.append((w, i))
            else:
                lines.append(cur)
                cur = [(w, i)]
        if cur:
            lines.append(cur)
        widest = max(f.getlength(" ".join(x for x, _ in l)) for l in lines)
        if (len(lines) <= most_lines and widest <= max_w and len(lines) * size * 1.02 <= max_h) or size <= 24:
            return size, f, lines
        size = int(size * 0.94)


def _text_layer(size_wh, words, marks, colour, font_name, box, align="left", most_lines=3, start=None,
                plain=(255, 255, 255), stroke=True, shadow=True, angle=0.0):
    """The words drawn big inside box (x, y, w, h), the marked ones in the colour, with a thick outline and a hard
    shadow. Returns (layer, the box the words actually take)."""
    Image, ImageDraw, _E, ImageFilter, *_ = _pil()
    W, H = size_wh
    x0, y0, bw, bh = box
    size, f, lines = _lines(words, font_name, bw, bh, most_lines, start or bh)
    lh = size * 1.02
    total = lh * len(lines)
    sw = max(3, int(size * 0.085)) if stroke else 0      # stroke "marked": only the coloured words are outlined
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shad = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d, ds = ImageDraw.Draw(layer), ImageDraw.Draw(shad)
    y = y0 + (bh - total) / 2
    space = f.getlength(" ")
    left_most, right_most = W, 0
    for line in lines:
        lw = f.getlength(" ".join(w for w, _ in line))
        x = x0 if align == "left" else x0 + (bw - lw) / 2 if align == "center" else x0 + bw - lw
        left_most, right_most = min(left_most, x), max(right_most, x + lw)
        for w, i in line:
            fill = colour if i in marks else plain
            off = max(4, size * 0.06)
            if shadow:
                ds.text((x + off, y + off), w, font=f, fill=(0, 0, 0, 230), stroke_width=sw, stroke_fill=(0, 0, 0, 230))
            d.text((x, y), w, font=f, fill=fill, stroke_width=sw if stroke != "marked" or i in marks else 0,
                   stroke_fill=(0, 0, 0))
            x += f.getlength(w) + space
        y += lh
    if shadow:
        shad = shad.filter(ImageFilter.GaussianBlur(max(1, size * 0.02)))
        shad.alpha_composite(layer)
        layer = shad
    used = (left_most, y0 + (bh - total) / 2, right_most - left_most, total)
    if angle:
        cx, cy = used[0] + used[2] / 2, used[1] + used[3] / 2
        layer = layer.rotate(angle, resample=Image.BICUBIC, center=(cx, cy))
    return layer, used


def _emoji(im, glyph, cx, cy, side, angle=10):
    """An emoji stuck on like a sticker: a white edge round it and a soft shadow."""
    Image, _D, _E, ImageFilter, *_ = _pil()
    code = render._emoji_code(glyph)
    pic = render.EMOJI_DIR / f"{code}.png"
    if pic.is_file():
        e = Image.open(pic).convert("RGBA")
    else:
        tmp = Path(render.config.TMP_DIR) / f"thumb-emoji-{code}.png"
        if not render.emoji_picture(glyph, tmp):
            return im
        e = Image.open(tmp).convert("RGBA")
    side = int(side)
    e = e.resize((side, side), Image.LANCZOS)
    pad = int(side * 0.12)
    canvas = Image.new("RGBA", (side + 2 * pad, side + 2 * pad), (0, 0, 0, 0))
    canvas.paste(e, (pad, pad), e)
    a = canvas.split()[3]
    edge = a.filter(ImageFilter.MaxFilter(_odd(side * 0.07)))
    white = Image.new("RGBA", canvas.size, (255, 255, 255, 255))
    white.putalpha(edge)
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 160))
    shadow.putalpha(edge.filter(ImageFilter.GaussianBlur(side * 0.04)).point(lambda v: v * 0.6))
    out = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    out.alpha_composite(shadow, (int(side * 0.03), int(side * 0.04)))
    out.alpha_composite(white)
    out.alpha_composite(canvas)
    out = out.rotate(angle, resample=Image.BICUBIC, expand=True)
    im = im.convert("RGBA")
    im.alpha_composite(out, (int(cx - out.width / 2), int(cy - out.height / 2)))
    return im


def _odd(v):
    v = max(3, int(v))
    return v if v % 2 else v + 1


def _arrow(im, p0, p1, width, colour, bend=0.22):
    """A thick, curved arrow in the colour with a black edge, from p0 to the point p1."""
    Image, ImageDraw, *_ = _pil()
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    (x0, y0), (x1, y1) = p0, p1
    dx, dy = x1 - x0, y1 - y0
    L = math.hypot(dx, dy) or 1
    cx, cy = (x0 + x1) / 2 - dy * bend, (y0 + y1) / 2 + dx * bend
    head = width * 2.6
    pts = []
    for i in range(61):
        t = i / 60
        pts.append(((1 - t) ** 2 * x0 + 2 * (1 - t) * t * cx + t * t * x1, (1 - t) ** 2 * y0 + 2 * (1 - t) * t * cy + t * t * y1))
    tx, ty = pts[-1][0] - pts[-4][0], pts[-1][1] - pts[-4][1]
    tl = math.hypot(tx, ty) or 1
    ux, uy = tx / tl, ty / tl
    shaft = [p for p in pts if math.hypot(x1 - p[0], y1 - p[1]) > head * 0.8]
    base = (x1 - ux * head, y1 - uy * head)
    tri = [(x1, y1), (base[0] - uy * head * 0.62, base[1] + ux * head * 0.62), (base[0] + uy * head * 0.62, base[1] - ux * head * 0.62)]
    edge = max(4, int(width * 0.28))
    for fill, extra in (((0, 0, 0, 255), edge), (colour + (255,), 0)):
        if len(shaft) > 1:
            d.line(shaft, fill=fill, width=int(width + 2 * extra), joint="curve")
            r = (width + 2 * extra) / 2
            d.ellipse([shaft[0][0] - r, shaft[0][1] - r, shaft[0][0] + r, shaft[0][1] + r], fill=fill)
        grow = extra * 1.6
        big = [(tri[0][0] + ux * grow, tri[0][1] + uy * grow),
               (tri[1][0] - ux * grow - uy * grow, tri[1][1] - uy * grow + ux * grow),
               (tri[2][0] - ux * grow + uy * grow, tri[2][1] - uy * grow - ux * grow)]
        d.polygon(big, fill=fill)
    im = im.convert("RGBA")
    im.alpha_composite(layer)
    return im


def _arrow_to(im, used, target, stop, colour, W, H):
    """An arrow from beside the words (or, with no words, from a far corner) to just short of the target."""
    short = min(W, H) * 0.1
    side = ((W * 0.1 if target[0] > W / 2 else W * 0.9), target[1] - min(W, H) * 0.12)   # in from the side
    start = side
    if used:
        x, y, w, h = used
        sx, sy = min(max(target[0], x), x + w), min(max(target[1], y), y + h)    # the words' nearest edge
        if (sx, sy) != tuple(target):
            dx, dy = target[0] - sx, target[1] - sy
            L = math.hypot(dx, dy) or 1
            gap = min(W, H) * 0.035
            if L - stop - gap >= short:
                start = (sx + dx / L * gap, sy + dy / L * gap)
    sx, sy = start
    dx, dy = target[0] - sx, target[1] - sy
    L = math.hypot(dx, dy) or 1
    if L - stop < short:
        return im                                        # too short to read as an arrow
    return _arrow(im, (sx, sy), (target[0] - dx / L * stop, target[1] - dy / L * stop), max(14, min(W, H) * 0.03), colour)


def _ring(im, c, r, width, colour):
    Image, ImageDraw, *_ = _pil()
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    edge = max(4, int(width * 0.3))
    d.ellipse([c[0] - r - edge, c[1] - r - edge, c[0] + r + edge, c[1] + r + edge], outline=(0, 0, 0, 255), width=int(width + 2 * edge))
    d.ellipse([c[0] - r, c[1] - r, c[0] + r, c[1] + r], outline=colour + (255,), width=int(width))
    im = im.convert("RGBA")
    im.alpha_composite(layer)
    return im


def _framed(pic, border, angle):
    """A picture with a thick white border and a thin black edge, a little turned, casting a soft shadow."""
    Image, _D, _E, ImageFilter, *_ = _pil()
    b = int(border)
    w, h = pic.size
    card = Image.new("RGBA", (w + 2 * b + 6, h + 2 * b + 6), (0, 0, 0, 255))
    card.paste(Image.new("RGBA", (w + 2 * b, h + 2 * b), (255, 255, 255, 255)), (3, 3))
    card.paste(pic.convert("RGBA"), (b + 3, b + 3))
    card = card.rotate(angle, resample=Image.BICUBIC, expand=True)
    pad = int(b * 3)
    out = Image.new("RGBA", (card.width + 2 * pad, card.height + 2 * pad), (0, 0, 0, 0))
    sh = Image.new("RGBA", card.size, (0, 0, 0, 200))
    sh.putalpha(card.split()[3].point(lambda v: int(v * 0.7)))
    out.alpha_composite(sh, (pad + int(b * 0.8), pad + int(b * 1.1)))
    out = out.filter(ImageFilter.GaussianBlur(b * 0.9))
    out.alpha_composite(card, (pad, pad))
    return out


# ---------------------------------------------------------------- the styles
def compose(pics, o, focus, cam=None):
    """The thumbnail. pics: one or two pictures of the video (PIL). o: the chosen options."""
    Image, ImageDraw, ImageEnhance, ImageFilter, *_ = _pil()
    W, H = SHAPES[o["shape"]]
    wide = o["shape"] == "wide"
    colour = COLOURS[o["colour"]]
    words = o["text"].split()
    marks = set(o["marks"])
    style = o["style"]
    main = _grade(pics[0])
    target = None
    emoji_at = None
    used = None
    stop = min(W, H) * 0.14                          # how far short of the person an arrow stops

    if style == "bold":
        im, target = _stage(main, W, H, focus, 1.08)
        im = _vignette(_shade(im, "bottom", 0.8, 0.55 if wide else 0.4), 0.3)
        if wide:
            box = (W * 0.045, H * 0.5, W * 0.91, H * 0.44)
        else:
            box = (W * 0.06, H * 0.69, W * 0.88, H * 0.18)
        im = im.convert("RGBA")
        if words:
            layer, used = _text_layer((W, H), words, marks, colour, "Anton", box, "left" if wide else "center", 2 if wide else 3, angle=0)
            im.alpha_composite(layer)
        emoji_at = (W * 0.86, H * 0.2, H * 0.27) if wide else (W * 0.82, H * 0.24, W * 0.24)

    elif style == "banner":
        im, target = _stage(main, W, H, focus, 1.05)
        im = _vignette(im, 0.3).convert("RGBA")
        if words:
            ink = (0, 0, 0) if o["colour"] in LIGHT else (255, 255, 255)
            box = (W * 0.08, H * 0.58, W * 0.84, H * 0.3) if wide else (W * 0.1, H * 0.72, W * 0.8, H * 0.13)
            layer, used = _text_layer((W, H), words, marks, (255, 255, 255) if ink == (0, 0, 0) else COLOURS["yellow"],
                                      "Archivo Black", box, "center", 2, plain=ink, stroke="marked", shadow=False)
            pad = H * 0.03 if wide else W * 0.04
            band = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            bd = ImageDraw.Draw(band)
            x0, y0, x1, y1 = used[0] - pad * 1.4, used[1] - pad, used[0] + used[2] + pad * 1.4, used[1] + used[3] + pad
            bd.rectangle([x0 - 8, y0 - 8, x1 + 8, y1 + 8], fill=(0, 0, 0, 255))
            bd.rectangle([x0, y0, x1, y1], fill=colour + (255,))
            band.alpha_composite(layer)
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            band = band.rotate(-4, resample=Image.BICUBIC, center=(cx, cy))
            im.alpha_composite(band)
        emoji_at = (W * 0.85, H * 0.22, H * 0.28) if wide else (W * 0.82, H * 0.24, W * 0.24)

    elif style == "spotlight":
        base, target = _stage(main, W, H, focus, 1.05 if wide else 1.2)
        dark = ImageEnhance.Brightness(ImageEnhance.Color(base).enhance(0.3)).enhance(0.42)
        r = min(W, H) * (0.24 if wide else 0.2)
        y, x = np.ogrid[0:H, 0:W]
        dist = np.sqrt((x - target[0]) ** 2 + (y - target[1]) ** 2)
        mask = Image.fromarray((np.clip(1 - (dist - r) / (r * 0.35), 0, 1) * 255).astype(np.uint8))
        im = Image.composite(base, dark, mask)
        im = _ring(im, target, r, max(10, min(W, H) * 0.022), colour)
        box = None
        if wide:                                    # beside the ring, on the side with more room
            right = W * 0.955 - (target[0] + r * 1.3)
            left = (target[0] - r * 1.3) - W * 0.045
            if max(left, right) >= W * 0.3:
                box = (target[0] + r * 1.3, H * 0.1, right, H * 0.8) if right >= left else (W * 0.045, H * 0.1, left, H * 0.8)
        if box is None:                             # above or below it, on the side with more room
            lo, hi = (H * 0.05, H * 0.94) if wide else (H * 0.13, H * 0.87)   # tall: the middle 3:4 that apps keep
            below = hi - (target[1] + r * 1.25)
            above = (target[1] - r * 1.25) - lo
            box = ((W * 0.06, target[1] + r * 1.25, W * 0.88, min(below, H * 0.3)) if below >= above
                   else (W * 0.06, max(lo, target[1] - r * 1.25 - H * 0.3), W * 0.88, min(above, H * 0.3)))
        im = im.convert("RGBA")
        if words:
            layer, used = _text_layer((W, H), words, marks, colour, "Anton", box, "center", 3)
            im.alpha_composite(layer)
        if o.get("arrow"):
            im = _arrow_to(im, used, target, r * 1.15, colour, W, H)
        side = min(W, H) * 0.2                      # the emoji sits on the ring, away from where an arrow comes in
        ex = target[0] + (r if target[0] > W / 2 else -r) * 0.85
        emoji_at = (min(max(ex, side * 0.62), W - side * 0.62), max(target[1] - r * 0.85, side * 0.62), side)
        target = None                               # already pointed at

    elif style == "panel":
        bg, _t = _cover(main, W, H, focus, 1.35)
        bg = bg.filter(ImageFilter.GaussianBlur(W * 0.018))
        bg = ImageEnhance.Brightness(bg).enhance(0.55)
        im = Image.blend(bg, Image.new("RGB", (W, H), colour), 0.18).convert("RGBA")
        src = main
        if cam:                                     # a stream: the webcam is what goes in the frame
            cx0, cy0, cw, ch = cam
            pad = 0.04
            box = (max(0, (cx0 - cw * pad)) * src.width, max(0, (cy0 - ch * pad)) * src.height,
                   min(1, cx0 + cw * (1 + pad)) * src.width, min(1, cy0 + ch * (1 + pad)) * src.height)
            sub = src.crop(tuple(int(v) for v in box))
        else:
            ratio = 0.8 if wide else 1.0            # width / height of what is framed
            sh_ = src.height * 0.82
            sw_ = min(src.width, sh_ * ratio)
            fx, fy = focus[0] * src.width, focus[1] * src.height
            l = min(max(fx - sw_ / 2, 0), src.width - sw_)
            t = min(max(fy - sh_ * 0.45, 0), src.height - sh_)
            sub = src.crop((int(l), int(t), int(l + sw_), int(t + sh_)))
        if wide:
            ph = H * 0.78
            pw = min(W * 0.56, ph * sub.width / sub.height)
            ph = pw * sub.height / sub.width
        else:
            pw = W * 0.84
            ph = min(H * 0.5, pw * sub.height / sub.width)
            pw = ph * sub.width / sub.height
        card = _framed(sub.resize((int(pw), int(ph)), Image.LANCZOS), min(W, H) * 0.016, 3 if wide else -2)
        if wide:
            px, py = W * 0.97 - card.width + card.width * 0.08, (H - card.height) / 2
            box = (W * 0.045, H * 0.1, W * 0.97 - card.width * 0.92 - W * 0.07, H * 0.8)
        else:
            px, py = (W - card.width) / 2, H * 0.12
            box = (W * 0.06, py + card.height * 0.92, W * 0.88, H * 0.88 - py - card.height * 0.92)
        im.alpha_composite(card, (int(px), int(py)))
        target = (px + card.width / 2, py + card.height / 2)
        stop = min(card.width, card.height) * 0.42
        if words:
            layer, used = _text_layer((W, H), words, marks, colour, "Anton", box, "center", 4 if wide else 3)
            im.alpha_composite(layer)
        emoji_at = (px + card.width * 0.82, py + card.height * 0.2, min(W, H) * 0.24)

    elif style == "versus":
        other = _grade(pics[1] if len(pics) > 1 else pics[0])
        if wide:
            hw = int(W * 0.56)
            ha, _t = _cover(main, hw, H, focus, 1.0)
            hb, _t2 = _cover(other, hw, H, focus, 1.0)
            a, b = Image.new("RGB", (W, H)), Image.new("RGB", (W, H))
            a.paste(ha, (0, 0))
            b.paste(hb, (W - hw, 0))
            poly_b = [(W * 0.54, 0), (W, 0), (W, H), (W * 0.46, H)]
            line = [(W * 0.54, 0), (W * 0.46, H)]
        else:
            a, _x = _cover(main, W, int(H * 0.56), focus, 1.0)
            b, _y = _cover(other, W, int(H * 0.56), focus, 1.0)
            full = Image.new("RGB", (W, H))
            full.paste(a, (0, 0))
            full.paste(b, (0, H - b.height))
            a = b = full
            poly_b = [(0, H * 0.53), (W, H * 0.47), (W, H), (0, H)]
            line = [(0, H * 0.53), (W, H * 0.47)]
        m = Image.new("L", (W, H), 0)
        ImageDraw.Draw(m).polygon(poly_b, fill=255)
        im = Image.composite(b, a, m) if wide else a
        im = im.convert("RGBA")
        d = ImageDraw.Draw(im)
        lw = min(W, H) * 0.03
        d.line(line, fill=(0, 0, 0, 255), width=int(lw + 12))
        d.line(line, fill=colour + (255,), width=int(lw))
        lf = _font("Archivo Black", min(W, H) * (0.065 if wide else 0.05))
        for label, (x, y) in (("BEFORE", (W * 0.04, H * 0.05 if wide else H * 0.03)),
                              ("AFTER", (W * 0.96, H * 0.05) if wide else (W * 0.04, H * 0.935))):
            tw = lf.getlength(label)
            bx = x - tw if (wide and label == "AFTER") else x
            pad = lf.size * 0.3
            d.rectangle([bx - pad, y - pad * 0.6, bx + tw + pad, y + lf.size * 1.1 + pad * 0.4], fill=(0, 0, 0, 255))
            d.text((bx, y), label, font=lf, fill=colour if label == "AFTER" else (255, 255, 255))
        if words:
            box = (W * 0.05, H * 0.62, W * 0.9, H * 0.33) if wide else (W * 0.06, H * 0.405, W * 0.88, H * 0.19)
            layer, used = _text_layer((W, H), words, marks, colour, "Anton", box, "center", 2)
            im.alpha_composite(layer)
        emoji_at = (W * 0.9, H * 0.36, H * 0.22) if wide else (W * 0.84, H * 0.75, W * 0.22)
        target = None

    else:  # clean
        im, target = _stage(main, W, H, focus, 1.0)
        im = _vignette(_shade(im, "bottom", 0.6, 0.35), 0.25).convert("RGBA")
        if words:
            box = (W * 0.06, H * 0.74, W * 0.88, H * 0.2) if wide else (W * 0.08, H * 0.73, W * 0.84, H * 0.12)
            layer, used = _text_layer((W, H), words, marks, colour, "Poppins ExtraBold", box, "center", 2)
            im.alpha_composite(layer)
        emoji_at = (W * 0.88, H * 0.16, H * 0.22) if wide else (W * 0.82, H * 0.24, W * 0.2)

    if o.get("arrow") and target:                   # an arrow from the words onto the person
        im = _arrow_to(im, used if words else None, target, stop, colour, W, H)
    if o.get("emoji") and emoji_at:
        im = _emoji(im, o["emoji"], *emoji_at, angle=10)
    return im.convert("RGB")


def clean_options(raw: dict, clip: dict) -> dict:
    """The options sent from the page, checked."""
    raw = raw if isinstance(raw, dict) else {}
    o = {"shape": raw.get("shape") if raw.get("shape") in SHAPES else "wide",
         "style": raw.get("style") if raw.get("style") in STYLES else "bold",
         "colour": raw.get("colour") if raw.get("colour") in COLOURS else "yellow",
         "emoji": raw.get("emoji") if raw.get("emoji") in EMOJI else "",
         "arrow": raw.get("arrow") is True}
    text = " ".join(t for emo, t in render.split_emoji(str(raw.get("text") or "")[:60]) if not emo)
    o["text"] = " ".join(text.upper().split()[:6])
    try:
        o["marks"] = [int(i) for i in (raw.get("marks") or [])[:6] if 0 <= int(i) < 6]
    except (TypeError, ValueError):
        o["marks"] = []
    for k in ("at", "at2"):
        try:
            v = float(raw.get(k))
            o[k] = v if math.isfinite(v) else None
        except (TypeError, ValueError):
            o[k] = None
    try:
        fx, fy = (float(v) for v in raw.get("focus"))
        o["focus"] = [min(1.0, max(0.0, fx)), min(1.0, max(0.0, fy))] if math.isfinite(fx) and math.isfinite(fy) else None
    except (TypeError, ValueError):
        o["focus"] = None
    return o


def make(job, clip, raw: dict) -> bytes:
    """The thumbnail as a JPEG, from the options sent from the page."""
    Image = _pil()[0]
    o = clean_options(raw, clip)
    best = moments(job, clip)
    at = o["at"] if o["at"] is not None else (best[len(best) // 2] if best else (clip["start"] + clip["end"]) / 2)
    pics = [Image.open(picture(job, clip, at)).convert("RGB")]
    if o["style"] == "versus":
        at2 = o["at2"] if o["at2"] is not None else next((t for t in reversed(best) if abs(t - at) > 1), clip["end"] - 0.5)
        pics.append(Image.open(picture(job, clip, at2)).convert("RGB"))
    focus = o["focus"] or focus_of(job, clip)
    im = compose(pics, o, focus, _cam(job, clip) if o["style"] == "panel" else None)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92, optimize=True)
    return buf.getvalue()
