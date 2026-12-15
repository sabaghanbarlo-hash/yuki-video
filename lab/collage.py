"""The collage stage: a cream page, one or two pictures that change every few seconds, Yuki reacting in a corner.

    CollageStage(scene).frame(shot, t_rel, dur, mouth, amp, t_abs) -> RGBA 1280x720   (same interface as Stage2D / Stage3D)

A shot (see collage_dir.py) says what is on the page: kind (media | text | icons | stat), layout, treatment, entrance, and how Yuki
looks. Pictures come from lab/media.py (shot['media'] = file paths, prefetched before rendering); a picture that could not be fetched
is drawn by the lab's own flat / toon engines instead, so a shot is never empty.
Rendering is stateless: a frame depends only on (shot, time), so any worker can render any frame.
"""
import functools, math, random
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageChops

from .canvas import Cv, ease_out, ease_in_out, ease_back, shade
from .fonts import font
from . import yuki_rig as Y
from . import overlays as O
from . import motion_text as MT

W, H = 1280, 720
PAPER = (246, 226, 200)        # the page colour (#F6E2C8)
INK = (58, 54, 50)
PANEL_COLOURS = [(188, 208, 62), (240, 160, 64), (96, 176, 204), (232, 112, 122), (156, 136, 214), (250, 206, 84)]
SHAPE_COLOURS = [(30, 98, 214), (216, 40, 56), (255, 200, 60), (40, 170, 160), (250, 130, 60), (120, 90, 200)]


def clamp(x, a=0.0, b=1.0):
    return a if x < a else (b if x > b else x)


# ------------------------------------------------------------------ the page
@functools.lru_cache(maxsize=1)
def paper():
    rng = np.random.default_rng(7)
    base = np.zeros((H, W, 3), np.float32) + np.array(PAPER, np.float32)
    lo = rng.normal(0, 1, (H // 24 + 2, W // 24 + 2)).astype(np.float32)
    lo = np.array(Image.fromarray(((lo - lo.min()) / (np.ptp(lo) + 1e-6) * 255).astype(np.uint8)).resize((W, H), Image.BICUBIC), np.float32) / 255.0
    base += (lo[..., None] - 0.5) * 5.0
    grain = rng.normal(0, 1.2, (H, W, 1)).astype(np.float32)
    base += grain
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    d = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2)
    base -= (np.clip(d - 0.8, 0, 1) ** 2 * 7.0)[..., None]
    return Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), "RGB").convert("RGBA")


# ------------------------------------------------------------------ geometry
# Vertical (Short) pictures are drawn smaller than the old full-page panels so they read clearly on a phone, sit well clear of
# Yuki at the bottom and of the Shorts UI (title / buttons) on the edges. 1.0 = the old size.
PORTRAIT_PANEL_SCALE = 0.72
PORTRAIT_PANEL_CENTER_Y = 400      # where the picture block is centred (frame is 1280 tall; Yuki lives below ~800)
PORTRAIT_ICON_SCALE = 0.72


def _shrink_panels(panels, k=None, cy=None):
    """Scale a list of (x, y, w, h) rects about the middle of their bounding box by k, then centre the block at y = cy."""
    k = PORTRAIT_PANEL_SCALE if k is None else k
    cy = PORTRAIT_PANEL_CENTER_Y if cy is None else cy
    if not panels or k == 1.0:
        return panels
    x0 = min(p[0] for p in panels); y0 = min(p[1] for p in panels)
    x1 = max(p[0] + p[2] for p in panels); y1 = max(p[1] + p[3] for p in panels)
    mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    out = []
    for (x, y, w, h) in panels:
        nw, nh = int(round(w * k)), int(round(h * k))
        nx = int(round(mx + (x - mx) * k))
        ny = int(round(cy + (y - my) * k))
        out.append((nx, ny, nw, nh))
    return out


# A drawn picture is always a whole 1280 x 720 (16:9) scene. The vertical page used to cut a near-square window out of the middle of it,
# which sliced off anybody standing off-centre. So in a Short, a drawn picture gets a 16:9 box instead and the whole scene fits.
PORTRAIT_DRAWN_W = 672           # one picture: nearly the full width of the 720 page
PORTRAIT_CAM_DAMP = 0.25         # how much of the drawn picture's camera push / pan is kept in a Short (1.0 = all of it)
PORTRAIT_MAX_CHAR_SCALE = 2.0    # biggest a drawn person gets in a Short (the 'reaction' close-up was 2.7 and lost its head)
PORTRAIT_DRAWN_W_SPLIT = 520     # two pictures stacked: narrower so both stay clear of Yuki at the bottom


def fit_drawn_rect(rect, width, dy=0):
    """(x, y, w, h) -> a 16:9 box `width` wide, centred on the old box (dy moves it down)."""
    x, y, w, h = rect
    nh = int(round(width * 9 / 16))
    return (int(round(x + w / 2 - width / 2)), int(round(y + h / 2 - nh / 2 + dy)), int(width), nh)


def geometry_portrait(layout, side):
    """The vertical (Short) page, 720 x 1280: the picture on top (smaller, centred in the safe area), Yuki big at the bottom (she alternates left / right like she does in the wide video)."""
    r = side == "r"
    yx = 235 if r else W - 235
    if layout == "full":
        g = dict(panels=[(24, 48, 672, 690)], yuki=(yx, H + 30, 0.88))
    elif layout == "mid":
        g = dict(panels=[(60, 80, 600, 640)], yuki=(yx, H + 30, 0.88))
    elif layout == "center":
        g = dict(panels=[(40, 100, 640, 600)], yuki=(yx, H + 30, 0.86))
    elif layout == "split":
        g = dict(panels=[(60, 36, 600, 330), (60, 386, 600, 330)], yuki=(yx, H + 34, 0.86))
    elif layout == "fullbleed":
        return dict(panels=[(0, 0, W, H)], yuki=(yx, H + 40, 0.8))
    elif layout == "title":
        g = dict(panels=[(40, 250, 640, 470)], yuki=(yx, H + 34, 0.86), text=(30, 44, 660, 190))
        g["panels"] = _shrink_panels(g["panels"], cy=PORTRAIT_PANEL_CENTER_Y + 80)
        return g
    elif layout == "icons":
        return dict(panels=[], yuki=(W // 2, H + 36, 0.8))
    elif layout == "stat":
        return dict(panels=[], yuki=(yx, H + 30, 0.88), text=(30, 170, 660, 400))
    else:
        g = dict(panels=[(40, 100, 640, 600)], yuki=(yx, H + 30, 0.78))
    g["panels"] = _shrink_panels(g["panels"])
    return g


def geometry(layout, side):
    """-> dict(panels=[(x, y, w, h)], yuki=(x, floor_y, scale)). side = where the panel sits ('l' / 'r'); Yuki takes the other corner."""
    if H > W:
        return geometry_portrait(layout, side)
    r = side == "r"
    if layout == "full":
        return dict(panels=[(236 if r else 34, 38, 1010, 566)], yuki=(150 if r else 1130, H + 92, 0.72))
    if layout == "mid":
        return dict(panels=[(450 if r else 110, 66, 720, 452)], yuki=(222 if r else 1058, H + 56, 0.82))
    if layout == "center":
        return dict(panels=[(250, 44, 780, 440)], yuki=(124 if r else 1156, H + 84, 0.66))
    if layout == "split":
        xs = (300, 790) if r else (60, 550)
        return dict(panels=[(xs[0], 52, 430, 470), (xs[1], 52, 430, 470)], yuki=(150 if r else 1130, H + 84, 0.72))
    if layout == "fullbleed":
        return dict(panels=[(0, 0, W, H)], yuki=(160 if r else 1120, H + 100, 0.62))
    if layout == "title":
        return dict(panels=[(470 if r else 56, 196, 750, 470)], yuki=(200 if r else 1080, H + 30, 0.88), text=(470 if r else 56, 40, 750, 150))
    if layout == "icons":
        return dict(panels=[], yuki=(640, H + 40, 0.84))
    if layout == "stat":
        return dict(panels=[], yuki=(220 if r else 1060, H + 24, 0.86), text=(450 if r else 40, 170, 790, 380))
    return dict(panels=[(250, 44, 780, 440)], yuki=(112, H + 58, 0.52))


# ------------------------------------------------------------------ small drawing helpers
@functools.lru_cache(maxsize=256)
def round_mask(w, h, r):
    m = Image.new("L", (w * 3, h * 3), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w * 3 - 1, h * 3 - 1), radius=r * 3, fill=255)
    return m.resize((w, h), Image.LANCZOS)


@functools.lru_cache(maxsize=64)
def shadow_img(w, h, r=10, blur=14, alpha=70):
    pad = blur * 3
    im = Image.new("L", (w + pad * 2, h + pad * 2), 0)
    ImageDraw.Draw(im).rounded_rectangle((pad, pad, pad + w, pad + h), radius=r, fill=alpha)
    im = im.filter(ImageFilter.GaussianBlur(blur))
    out = Image.new("RGBA", im.size, (40, 30, 20, 0)); out.putalpha(im)
    return out, pad


def paste(dst, im, x, y, alpha=1.0):
    O.paste(dst, im, x, y, alpha)


@functools.lru_cache(maxsize=96)
def blob_parts(w, h, seed):
    """(mask L, backdrop RGBA) for the paper-cut look: a wobbly cut-out edge and flat colour shapes sticking out behind it."""
    rng = random.Random(seed)
    pad = 60
    cw, ch = w + pad * 2, h + pad * 2
    n = rng.randint(7, 10)
    pts = []
    for i in range(n):                                       # walk round the rectangle, wobbling the corners and edges
        a = 2 * math.pi * i / n + rng.uniform(-0.12, 0.12)
        rx, ry = w / 2, h / 2
        k = 1 / max(abs(math.cos(a)) / rx, abs(math.sin(a)) / ry, 1e-6)
        k *= rng.uniform(0.90, 1.0)
        pts.append((cw / 2 + math.cos(a) * k, ch / 2 + math.sin(a) * k))
    S = 3
    mask = Image.new("L", (cw * S, ch * S), 0)
    ImageDraw.Draw(mask).polygon([(x * S, y * S) for x, y in pts], fill=255)
    outline = mask.filter(ImageFilter.MaxFilter(25))
    back = Image.new("RGBA", (cw * S, ch * S), (0, 0, 0, 0))
    bd = ImageDraw.Draw(back)
    cols = rng.sample(SHAPE_COLOURS, 3)
    # big flat shapes behind: a slanted slab, a circle, a corner wedge
    sx = rng.choice([-1, 1])
    bd.polygon([((cw / 2 + sx * w * 0.10) * S, (ch / 2 - h * 0.46) * S), ((cw / 2 + sx * w * 0.62) * S, (ch / 2 - h * 0.50) * S),
                ((cw / 2 + sx * w * 0.56) * S, (ch / 2 + h * 0.10) * S), ((cw / 2 + sx * w * 0.14) * S, (ch / 2 + h * 0.02) * S)], fill=cols[0] + (255,))
    cx = cw / 2 - sx * w * 0.42
    bd.ellipse(((cx - h * 0.22) * S, (ch / 2 + h * 0.18) * S, (cx + h * 0.22) * S, (ch / 2 + h * 0.62) * S), fill=cols[1] + (255,))
    bd.polygon([((cw / 2 - sx * w * 0.5) * S, (ch / 2 - h * 0.5) * S), ((cw / 2 - sx * w * 0.16) * S, (ch / 2 - h * 0.5) * S), ((cw / 2 - sx * w * 0.5) * S, (ch / 2 - h * 0.12) * S)], fill=cols[2] + (255,))
    ol = Image.new("RGBA", back.size, (255, 255, 255, 0)); ol.putalpha(outline)
    back = Image.alpha_composite(back, ol)
    return mask.resize((cw, ch), Image.LANCZOS), back.resize((cw, ch), Image.LANCZOS), pad


# ------------------------------------------------------------------ reaction cards beside Yuki
@functools.lru_cache(maxsize=64)
def accent_img(kind, size):
    S = 3
    n = int(size * S)
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    u = n / 100.0

    def card(col, glyph, gcol, rot):
        c = Image.new("RGBA", (n, n), (0, 0, 0, 0))
        cd = ImageDraw.Draw(c)
        cd.rounded_rectangle((22 * u, 8 * u, 78 * u, 92 * u), radius=5 * u, fill=col)
        f = font(int(62 * u), "bold")
        tw_ = cd.textlength(glyph, font=f)
        cd.text((50 * u - tw_ / 2, 50 * u - 36 * u), glyph, font=f, fill=gcol)
        return c.rotate(rot, resample=Image.BICUBIC, center=(n / 2, n / 2))

    if kind == "q":
        im = card((250, 208, 214, 255), "?", (74, 36, 58), 9)
    elif kind == "ex":
        im = card((178, 38, 42, 255), "!", (255, 235, 225), -10)
    elif kind == "zzz":
        for i, (sz, ox, oy, a) in enumerate(((34, 12, 62, 255), (46, 38, 36, 235), (62, 56, 6, 215))):
            f = font(int(sz * u), "bold")
            d.text((ox * u, oy * u), "Z", font=f, fill=(128, 142, 196, a))
    elif kind == "sweat":
        for (cx, cy, r) in ((44, 56, 17), (74, 30, 11)):
            d.polygon([(cx * u, (cy - r * 2.1) * u), ((cx - r * 0.95) * u, (cy - r * 0.2) * u), ((cx + r * 0.95) * u, (cy - r * 0.2) * u)], fill=(120, 190, 240, 255))
            d.ellipse(((cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u), fill=(120, 190, 240, 255))
            d.ellipse(((cx - r * 0.5) * u, (cy - r * 0.55) * u, (cx - r * 0.1) * u, (cy - r * 0.1) * u), fill=(220, 242, 255, 255))
    elif kind == "anger":
        col = (214, 44, 48, 255)
        for (a, b) in (((18, 36), (44, 36)), ((18, 36), (18, 10)), ((82, 36), (56, 36)), ((82, 36), (82, 10)),
                       ((18, 64), (44, 64)), ((18, 64), (18, 90)), ((82, 64), (56, 64)), ((82, 64), (82, 90))):
            d.line([(a[0] * u, a[1] * u), (b[0] * u, b[1] * u)], fill=col, width=int(9 * u))
    elif kind == "spark":
        for (cx, cy, r) in ((40, 58, 26), (74, 28, 17), (20, 22, 11)):
            pts = [(cx, cy - r), (cx + r * .25, cy - r * .25), (cx + r, cy), (cx + r * .25, cy + r * .25), (cx, cy + r), (cx - r * .25, cy + r * .25), (cx - r, cy), (cx - r * .25, cy - r * .25)]
            d.polygon([(x * u, y * u) for x, y in pts], fill=(255, 205, 70, 255))
    elif kind == "heart":
        for (cx, cy, r) in ((40, 60, 24), (72, 30, 15)):
            col = (240, 90, 126, 255)
            d.ellipse(((cx - r) * u, (cy - r * 0.9) * u, cx * u, (cy + r * 0.1) * u), fill=col)
            d.ellipse((cx * u, (cy - r * 0.9) * u, (cx + r) * u, (cy + r * 0.1) * u), fill=col)
            d.polygon([((cx - r * 0.97) * u, (cy - r * 0.2) * u), ((cx + r * 0.97) * u, (cy - r * 0.2) * u), (cx * u, (cy + r * 1.05) * u)], fill=col)
    elif kind == "dots":                                                   # speechless  ...
        d.rounded_rectangle((8 * u, 26 * u, 92 * u, 66 * u), radius=14 * u, fill=(246, 244, 236, 255), outline=(70, 66, 80, 255), width=int(3 * u))
        d.polygon([(26 * u, 64 * u), (24 * u, 84 * u), (44 * u, 64 * u)], fill=(246, 244, 236, 255))
        for cx in (30, 50, 70):
            d.ellipse(((cx - 6) * u, 40 * u, (cx + 6) * u, 52 * u), fill=(70, 66, 80, 255))
    elif kind == "ha":                                                     # laughing
        f = font(int(34 * u), "bold")
        for (tx, ty, a) in (("HA", 6, 20), ("HA", 30, 52)):
            pass
        d.text((6 * u, 14 * u), "HA", font=f, fill=(244, 160, 50, 255))
        d.text((30 * u, 52 * u), "HA", font=f, fill=(238, 110, 60, 255))
    elif kind == "gloom":                                                  # dark mood lines
        for x in (20, 36, 52, 68, 84):
            d.line([(x * u, 8 * u), (x * u, (46 + (x % 3) * 14) * u)], fill=(86, 92, 150, 255), width=int(6 * u))
    elif kind == "note":
        col = (96, 120, 220, 255)
        for (cx, cy) in ((34, 70), (68, 54)):
            d.ellipse(((cx - 13) * u, (cy - 9) * u, (cx + 11) * u, (cy + 9) * u), fill=col)
            d.line([((cx + 9) * u, cy * u), ((cx + 9) * u, (cy - 42) * u)], fill=col, width=int(5 * u))
        d.line([(43 * u, 28 * u), (77 * u, 12 * u)], fill=col, width=int(9 * u))
    elif kind == "star":
        for (cx, cy, r) in ((34, 60, 24), (72, 28, 16)):
            pts = []
            for i_ in range(10):
                rr = r if i_ % 2 == 0 else r * 0.45
                a = math.radians(-90 + i_ * 36)
                pts.append(((cx + rr * math.cos(a)) * u, (cy + rr * math.sin(a)) * u))
            d.polygon(pts, fill=(255, 205, 70, 255))
    elif kind == "bulb":
        d.ellipse((28 * u, 10 * u, 72 * u, 54 * u), fill=(255, 220, 90, 255))
        d.rounded_rectangle((38 * u, 50 * u, 62 * u, 74 * u), radius=4 * u, fill=(190, 190, 200, 255))
        d.rectangle((40 * u, 76 * u, 60 * u, 82 * u), fill=(140, 140, 156, 255))
        for ang in (-60, -30, 0, 30, 60):
            a = math.radians(ang - 90)
            d.line([(50 * u + math.cos(a) * 36 * u, 32 * u + math.sin(a) * 36 * u), (50 * u + math.cos(a) * 46 * u, 32 * u + math.sin(a) * 46 * u)], fill=(255, 200, 60, 255), width=int(4 * u))
    return im.resize((int(size), int(size)), Image.LANCZOS)


# ------------------------------------------------------------------ the stage
from . import props  # noqa: F401  (extra drawings)


class CollageStage:
    wants_vis = True                      # gets the mouth shape encoded in `mouth` (see compose.scene_frame)

    def __init__(self, scene):
        self.sc = scene
        self.seed = scene["seed"]
        self._imgs = {}
        self._base = {}
        self._drawn = {}
        self._dframe = {}

    # ---- pictures
    def _source(self, shot, qi):
        """The picture for panel qi of a shot as an RGB image, or None (then it is drawn)."""
        paths = shot.get("media") or []
        p = paths[qi] if qi < len(paths) else None
        if not p:
            return None
        if p not in self._imgs:
            try:
                im = Image.open(p); im.load(); self._imgs[p] = im.convert("RGB")
            except Exception:
                self._imgs[p] = None
        return self._imgs[p]

    def _drawn_stage(self, shot, qi, pw, ph):
        key = (id(shot), qi)
        if key not in self._drawn:
            from . import director as D, knowledge as K, illustrate as IL
            from .stage2d import Stage2D
            rec = (shot.get("draw") or [None] * (qi + 1))[qi] if qi < len(shot.get("draw") or []) else None
            if rec is None:                                              # old plans: plan it now (still from the beat's words)
                rec = IL.plan_picture(shot["text"], shot["seed"], IL.new_memory(), self.sc.get("topic") or "generic", shot.get("face", "neutral"), qi)
            txt = shot["text"]
            sub = dict(idx=0, heading="", kind="body", style="toon", env=rec["env"], pal=rec["pal"], tod=None, seed=shot["seed"] + qi, topic=rec["topic"], mood=rec["mood"], cues={},
                       sentences=[dict(text=txt, spoken=txt, mood="neutral", pause=None, inline=[], para_end=True)], text=txt)
            sshot = dict(sent=[0, 0], text=txt, template=rec["tpl"], cam=rec["cam"], actors=[dict(a) for a in rec["actors"]], feat=dict(mood=rec["mood"], ents=[]))
            if H > W:                                                    # Short: the whole picture stays in view (calm camera, no close-up bigger than the box)
                sshot["cam"] = dict(rec["cam"], damp=PORTRAIT_CAM_DAMP)
                for a in sshot["actors"]:
                    if a.get("k") == "char":
                        a["scale"] = min(a.get("scale", 1.0), PORTRAIT_MAX_CHAR_SCALE)
            st2 = Stage2D(sub); st2.no_labels = True
            self._drawn[key] = (st2, sshot)
        return self._drawn[key]

    def _drawn_box(self, shot, qi, rect):
        """Vertical page only: the box for panel qi. Real pictures keep theirs; a drawn picture gets a whole-scene 16:9 box."""
        if self._source(shot, qi) is not None or shot["layout"] in ("icons", "stat"):
            return rect
        if shot["layout"] == "fullbleed":                                    # was the whole page: now a framed picture, up in the safe area
            return fit_drawn_rect((0, 80, W, 640), PORTRAIT_DRAWN_W, 40)
        if shot["layout"] == "split":
            return fit_drawn_rect(rect, PORTRAIT_DRAWN_W_SPLIT)
        return fit_drawn_rect(rect, PORTRAIT_DRAWN_W, 40)

    def _picture(self, shot, qi, pw, ph, t_rel, dur, t_abs):
        """RGB picture exactly pw x ph for panel qi at this moment (Ken Burns on stills; live drawing for drawn pictures)."""
        src = self._source(shot, qi)
        u = clamp(t_rel / max(0.5, dur))
        if src is not None:
            key = (id(src), pw, ph)
            if key not in self._base:
                ar = pw / ph
                sw, sh_ = src.size
                if sw / sh_ > ar:
                    nw = int(sh_ * ar); box = ((sw - nw) // 2, 0, (sw - nw) // 2 + nw, sh_)
                else:
                    nh = int(sw / ar); box = (0, (sh_ - nh) // 2, sw, (sh_ - nh) // 2 + nh)
                self._base[key] = src.crop(box).resize((int(pw * 1.16), int(ph * 1.16)), Image.LANCZOS)
            base = self._base[key]
            kb = shot["kb"]
            z = kb["z0"] + (kb["z1"] - kb["z0"]) * ease_in_out(u)
            bw, bh = base.size
            ww, wh = bw / (z * 1.16), bh / (z * 1.16)
            cx = bw / 2 + kb["dx"] * (bw - ww) * (u - 0.5)
            cy = bh / 2 + kb["dy"] * (bh - wh) * (u - 0.5)
            x0 = clamp(cx - ww / 2, 0, bw - ww); y0 = clamp(cy - wh / 2, 0, bh - wh)
            return base.crop((int(x0), int(y0), int(x0 + ww), int(y0 + wh))).resize((pw, ph), Image.BILINEAR)
        stage, sshot = self._drawn_stage(shot, qi, pw, ph)
        q = round(t_abs * 12) / 12.0                                   # drawn pictures move at 12 fps (half the work)
        fkey = (id(shot), qi, q)
        if fkey not in self._dframe:
            if len(self._dframe) > 6:
                self._dframe.clear()
            im = stage.frame(sshot, max(0.0, q - 0.0) % 40.0, 40.0, 0.0, 0.0, q).convert("RGB")
            ar = pw / ph
            iw, ih = im.size                                          # the drawn stage is always 1280 x 720; cut the panel's shape out of it
            if iw / ih > ar:
                nw = int(ih * ar); im = im.crop(((iw - nw) // 2, 0, (iw - nw) // 2 + nw, ih))
            else:
                nh = int(iw / ar); im = im.crop((0, (ih - nh) // 2, iw, (ih - nh) // 2 + nh))
            self._dframe[fkey] = im.resize((pw, ph), Image.BILINEAR)
        return self._dframe[fkey]

    # ---- entrance animation of the page content
    @staticmethod
    def _enter(kind, t, side):
        """-> (scale, dx, dy, alpha) for content that entered `t` seconds ago."""
        if kind == "pop":
            p = clamp(t / 0.30); return (0.86 + 0.14 * ease_back(p), 0, 0, clamp(t / 0.12))
        if kind == "slide":
            p = ease_out(clamp(t / 0.34)); return (1.0, (1 - p) * (260 if side == "r" else -260), 0, clamp(t / 0.14))
        if kind == "rise":
            p = ease_out(clamp(t / 0.34)); return (1.0, 0, (1 - p) * 90, clamp(t / 0.16))
        if kind == "fade":
            return (1.0, 0, 0, ease_in_out(clamp(t / 0.45)))
        return (1.0 + 0.03 * (1 - clamp(t / 0.16)), 0, 0, 1.0)

    # ---- one panel with its treatment
    def _panel(self, frame, shot, qi, rect, t_rel, dur, t_abs, ent):
        x, y, pw, ph = rect
        sc_, dx, dy, al = ent
        treat = shot["treat"] if shot["layout"] != "fullbleed" else "bleed"
        if H > W and treat == "bleed" and (pw, ph) != (W, H):                          # a drawn full-bleed in a Short is a framed box, not the whole page
            treat = "frame"
        rng = random.Random(shot["seed"] + qi)
        if treat == "bleed":
            pic = self._picture(shot, qi, pw, ph, t_rel, dur, t_abs).convert("RGBA")
            paste(frame, pic, 0, 0, al)
            return
        inner_pad = 0
        colour = PANEL_COLOURS[(shot["colour"] + qi) % len(PANEL_COLOURS)]
        if treat == "color":
            inner_pad = 22
        ipw, iph = pw - inner_pad * 2, ph - inner_pad * 2
        pic = self._picture(shot, qi, ipw, iph, t_rel, dur, t_abs).convert("RGBA")
        layer = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        if treat == "frame":
            pic.putalpha(round_mask(ipw, iph, 6)); layer.alpha_composite(pic, (0, 0))
        elif treat == "color":
            bg = Image.new("RGBA", (pw, ph), colour + (255,)); bg.putalpha(round_mask(pw, ph, 14)); layer.alpha_composite(bg)
            pic.putalpha(round_mask(ipw, iph, 8)); layer.alpha_composite(pic, (inner_pad, inner_pad))
            d = ImageDraw.Draw(layer)
            d.rounded_rectangle((1, 1, pw - 2, ph - 2), radius=14, outline=shade(colour, 0.45) + (255,), width=3)
        elif treat == "sticker":
            ring = 10
            pic2 = pic.resize((ipw - ring * 2, iph - ring * 2), Image.BILINEAR)
            white = Image.new("RGBA", (pw, ph), (255, 252, 246, 255)); white.putalpha(round_mask(pw, ph, 14)); layer.alpha_composite(white)
            pic2.putalpha(round_mask(pic2.width, pic2.height, 8)); layer.alpha_composite(pic2, (ring + inner_pad, ring + inner_pad))
        elif treat == "blob":
            mask, back, pad = blob_parts(pw, ph, shot["seed"] + qi)
            big = Image.new("RGBA", (pw + pad * 2, ph + pad * 2), (0, 0, 0, 0))
            big.alpha_composite(back)
            full = pic.resize((pw, ph), Image.BILINEAR)
            cut = Image.new("RGBA", big.size, (0, 0, 0, 0)); cut.paste(full, (pad, pad))
            cut.putalpha(ImageChops.multiply(cut.getchannel("A"), mask))
            big.alpha_composite(cut)
            layer = big
        lw, lh = layer.size
        s = sc_ * (1.0 + 0.012 * math.sin(t_abs * 1.1 + qi))
        if abs(s - 1) > 1e-3:
            layer = layer.resize((max(1, int(lw * s)), max(1, int(lh * s))), Image.BILINEAR)
        ox = x + pw / 2 - layer.width / 2 + dx
        oy = y + ph / 2 - layer.height / 2 + dy
        if treat in ("frame", "color", "sticker"):
            sh, pad = shadow_img(pw, ph, 12, 14, 62)
            if abs(s - 1) > 1e-3:
                sh = sh.resize((int(sh.width * s), int(sh.height * s)), Image.BILINEAR); pad = int(pad * s)
            paste(frame, sh, ox - pad + 3, oy - pad + 9, al)
        rot = {"sticker": (-1.6, 1.4), "blob": (-1.0, 1.0)}.get(treat)
        if rot:
            layer = layer.rotate(rot[qi % 2], resample=Image.BICUBIC, expand=True)
            ox -= (layer.width - lw * s) / 2; oy -= (layer.height - lh * s) / 2
        paste(frame, layer, ox, oy, al)
        if treat == "blob" and shot.get("face") in ("worried", "curious", "shocked") and t_rel > 0.25:
            self._doodles(frame, ox, oy, pw, ph, shot, t_rel, t_abs)

    def _doodles(self, frame, ox, oy, pw, ph, shot, t_rel, t_abs):
        """Scribbled ? ! # @ marks floating by a confused head (paper-collage detail)."""
        rng = random.Random(shot["seed"])
        f = font(52, "bold")
        d_img = Image.new("RGBA", (260, 120), (0, 0, 0, 0))
        dd = ImageDraw.Draw(d_img)
        for i, g in enumerate(("?", "#", "@", "!")):
            col = (40, 40, 48, 255) if i % 2 == 0 else (30, 120, 160, 255)
            dd.text((12 + i * 56, 14 + 18 * math.sin(i * 2 + t_abs * 2)), g, font=f, fill=col)
        paste(frame, d_img, ox + pw * 0.36, oy - 26, clamp((t_rel - 0.25) / 0.2))

    # ---- animated text cards and real references (movie scenes, portraits, paintings, your own clips)
    def _place(self, frame, layer, rect, ent, t_abs, shadow=True):
        """Put a finished panel image on the page with the beat's entrance animation and the paper-collage drop shadow."""
        x, y, pw, ph = rect
        sc_, dx, dy, al = ent
        s_ = sc_ * (1.0 + 0.010 * math.sin(t_abs * 1.1))
        lw, lh = layer.size
        if abs(s_ - 1) > 1e-3:
            layer = layer.resize((max(1, int(lw * s_)), max(1, int(lh * s_))), Image.BILINEAR)
        ox = x + pw / 2 - layer.width / 2 + dx
        oy = y + ph / 2 - layer.height / 2 + dy
        if shadow:
            sh, pad = shadow_img(pw, ph, 12, 14, 70)
            if abs(s_ - 1) > 1e-3:
                sh = sh.resize((int(sh.width * s_), int(sh.height * s_)), Image.BILINEAR); pad = int(pad * s_)
            paste(frame, sh, ox - pad + 3, oy - pad + 9, al)
        paste(frame, layer, ox, oy, al)

    def _kinetic(self, frame, shot, geo, t_rel, dur, t_abs, ent):
        x, y, pw, ph = geo["panels"][0]
        card = MT.render(shot["mt"], pw, ph, t_rel, dur)
        self._place(frame, card, (x, y, pw, ph), ent, t_abs)

    def _kb_base(self, path, pw, ph):
        """The picture of a reference prepared for panel pw x ph (1.16 x larger, so it can drift): fills the panel, or - for portraits, posters,
        paintings whose shape does not fit - sits whole on a blurred copy of itself."""
        key = ("ref", path, pw, ph)
        if key in self._base:
            return self._base[key]
        try:
            im = Image.open(path); im.load(); im = im.convert("RGB")
        except Exception:
            self._base[key] = None
            return None
        bw, bh = int(pw * 1.16), int(ph * 1.16)
        ar_i, ar_p = im.width / im.height, pw / ph
        cover = im.copy()
        if ar_i > ar_p:
            nw = int(im.height * ar_p); cover = im.crop(((im.width - nw) // 2, 0, (im.width - nw) // 2 + nw, im.height))
        else:
            nh = int(im.width / ar_p); cover = im.crop((0, (im.height - nh) // 2, im.width, (im.height - nh) // 2 + nh))
        cover = cover.resize((bw, bh), Image.LANCZOS)
        if abs(math.log(ar_i / ar_p)) > 0.30:
            back = cover.filter(ImageFilter.GaussianBlur(max(8, bw // 40)))
            back = Image.blend(back, Image.new("RGB", back.size, (20, 17, 14)), 0.38)
            k = min(bw * 0.94 / im.width, bh * 0.94 / im.height)
            fg = im.resize((max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS)
            back.paste(fg, ((bw - fg.width) // 2, (bh - fg.height) // 2))
            cover = back
        if len(self._base) > 80:                                   # a film-filled video uses many pictures: do not keep them all
            self._base.clear()
        self._base[key] = cover
        return cover

    def _kb_crop(self, base, pw, ph, u, z0, z1, dx, dy):
        z = z0 + (z1 - z0) * ease_in_out(clamp(u))
        bw, bh = base.size
        ww, wh = bw / (z * 1.16), bh / (z * 1.16)
        cx = bw / 2 + dx * (bw - ww) * (clamp(u) - 0.5)
        cy = bh / 2 + dy * (bh - wh) * (clamp(u) - 0.5)
        x0 = clamp(cx - ww / 2, 0, bw - ww); y0 = clamp(cy - wh / 2, 0, bh - wh)
        return base.crop((int(x0), int(y0), int(x0 + ww), int(y0 + wh))).resize((pw, ph), Image.BILINEAR)

    @staticmethod
    @functools.lru_cache(maxsize=8)
    def _film_overlay(pw, ph):
        """Soft vignette + film grain tile, drawn once per panel size."""
        yy, xx = np.mgrid[0:ph, 0:pw].astype(np.float32)
        d = np.sqrt(((xx - pw / 2) / (pw / 2)) ** 2 + ((yy - ph / 2) / (ph / 2)) ** 2)
        vig = (np.clip(d - 0.62, 0, 1) ** 1.6 * 150).astype(np.uint8)
        v = Image.new("RGBA", (pw, ph), (8, 6, 4, 0)); v.putalpha(Image.fromarray(vig, "L"))
        rng = np.random.default_rng(11)
        g = rng.normal(128, 38, (ph + 64, pw + 64)).clip(0, 255).astype(np.uint8)
        return v, Image.fromarray(g, "L")

    def _ref_chip(self, text, ph):
        size = max(18, int(ph * 0.056))
        f = font(size, "medium")
        d0 = ImageDraw.Draw(Image.new("L", (4, 4)))
        tw_ = int(d0.textlength(text, font=f))
        pad_x, pad_y, dot = int(size * 0.8), int(size * 0.5), int(size * 0.42)
        w_, h_ = tw_ + pad_x * 2 + dot + int(size * 0.5), int(size * 1.25) + pad_y
        im = Image.new("RGBA", (w_ * 2, h_ * 2), (0, 0, 0, 0))
        ImageDraw.Draw(im).rounded_rectangle((0, 0, w_ * 2 - 1, h_ * 2 - 1), radius=h_, fill=(20, 16, 12, 214), outline=(255, 255, 255, 40), width=2)
        im = im.resize((w_, h_), Image.LANCZOS)
        d = ImageDraw.Draw(im)
        d.ellipse((pad_x, (h_ - dot) // 2, pad_x + dot, (h_ + dot) // 2), fill=MT.AMBER + (255,))
        d.text((pad_x + dot + int(size * 0.5), (h_ - size * 1.2) // 2 - 1), text, font=f, fill=MT.WHITE + (255,))
        return im

    def _ref_layer(self, shot, pw, ph, t_rel, dur, t_abs, bleed=False):
        ref = shot["ref"]
        clip = ref.get("clip")
        movie = ref.get("rtype") in ("movie", "tv") or bool(clip)
        if clip and clip.get("dir"):
            i = min(clip["n"] - 1, int(t_rel * clip.get("fps", 24)))
            key = ("clipframe", clip["dir"], i, pw, ph)
            if key not in self._base:
                if len(self._base) > 80:
                    self._base.clear()
                try:
                    im = Image.open(f"{clip['dir']}/{i + 1:05d}.jpg").convert("RGB")
                    ar = pw / ph
                    if im.width / im.height > ar:
                        nw = int(im.height * ar); im = im.crop(((im.width - nw) // 2, 0, (im.width - nw) // 2 + nw, im.height))
                    else:
                        nh = int(im.width / ar); im = im.crop((0, (im.height - nh) // 2, im.width, (im.height - nh) // 2 + nh))
                    self._base[key] = im.resize((pw, ph), Image.BILINEAR)
                except Exception:
                    self._base[key] = Image.new("RGB", (pw, ph), (12, 10, 8))
            pic = self._base[key]
        else:
            paths = [p for p in ref.get("paths", [])] or [None]
            n = len(paths)
            seg = max(1.4, dur / n) if n > 1 else dur
            idx = min(n - 1, int(t_rel / seg))
            u = clamp((t_rel - idx * seg) / seg) if n > 1 else clamp(t_rel / max(0.5, dur))
            rng = random.Random(shot["seed"] + idx * 7)
            kb = (1.0, 1.10 + rng.random() * 0.04, rng.choice((-1, 1)) * 0.6, rng.choice((-1, 1)) * 0.4) if idx % 2 == 0 else (1.12, 1.0, rng.choice((-1, 1)) * 0.6, rng.choice((-1, 1)) * 0.4)
            base = self._kb_base(paths[idx], pw, ph) if paths[idx] else None
            pic = self._kb_crop(base, pw, ph, u, *kb) if base is not None else Image.new("RGB", (pw, ph), (20, 17, 14))
            if n > 1 and idx + 1 < n and (t_rel - idx * seg) > seg - 0.38:                      # cross-fade into the next scene
                b2 = self._kb_base(paths[idx + 1], pw, ph)
                if b2 is not None:
                    nxt = self._kb_crop(b2, pw, ph, 0.0, 1.12, 1.0, 0.5, 0.3)
                    pic = Image.blend(pic, nxt, ease_in_out(clamp((t_rel - idx * seg - (seg - 0.38)) / 0.38)))
        pic = pic.convert("RGBA")
        vig, grain = self._film_overlay(pw, ph)
        pic.alpha_composite(vig)
        if movie:                                                              # film look: a little grain that flickers, thin cinema bars
            ox_, oy_ = (int(t_abs * 24 * 37) % 64), (int(t_abs * 24 * 53) % 64)
            gtile = grain.crop((ox_, oy_, ox_ + pw, oy_ + ph))
            ga = gtile.point(lambda v: abs(v - 128) // 3)
            noise = Image.merge("RGBA", (gtile, gtile, gtile, ga))
            pic.alpha_composite(noise)
            bar = int(ph * 0.055)
            ImageDraw.Draw(pic).rectangle((0, 0, pw, bar), fill=(0, 0, 0, 255)); ImageDraw.Draw(pic).rectangle((0, ph - bar, pw, ph), fill=(0, 0, 0, 255))
        label = ref.get("title") or ""
        if label and t_rel > 0.25:
            text = label + ("  ·  " + ref["tag"] if ref.get("tag") else "")
            chip = self._ref_chip(text[:42], ph)
            p = ease_out(clamp((t_rel - 0.25) / 0.35))
            m = int(ph * (0.09 if movie else 0.05))
            if bleed and shot.get("yuki_side") == "l":                          # full-screen: keep the tag clear of Yuki
                paste(pic, chip, pw - chip.width - int(pw * 0.035) + (1 - p) * 22, ph - chip.height - m, p)
            else:
                paste(pic, chip, int(pw * 0.035) + (1 - p) * -22, ph - chip.height - m, p)

        return pic

    def _ref(self, frame, shot, geo, t_rel, dur, t_abs, ent):
        x, y, pw, ph = geo["panels"][0]
        layer = self._ref_layer(shot, pw, ph, t_rel, dur, t_abs, bleed=shot["layout"] == "fullbleed")
        if shot["layout"] == "fullbleed":
            paste(frame, layer, 0, 0, ent[3])
            return
        layer.putalpha(round_mask(pw, ph, 8))
        edge = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        ImageDraw.Draw(edge).rounded_rectangle((1, 1, pw - 2, ph - 2), radius=8, outline=(255, 252, 246, 255), width=5)
        layer.alpha_composite(edge)
        self._place(frame, layer, (x, y, pw, ph), ent, t_abs)

    # ---- text kinds
    def _title(self, frame, shot, geo, t_rel, ent):
        tx, ty, tw_, th = geo["text"]
        txt = shot["title"] or shot["text"]
        n = int(len(txt) * clamp(t_rel / 0.55) + 0.999)
        shown = txt[:max(1, n)]
        size = 88 if len(txt) <= 14 else 72 if len(txt) <= 22 else 58
        im = Image.new("RGBA", (tw_, th), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        f = font(size, "medium")
        if d.textlength(txt, font=f) <= tw_ - 24:                    # one line (always the case on the wide page)
            full_w = d.textlength(txt, font=f)
            d.text(((tw_ - full_w) / 2, (th - size) / 2 - 8), shown, font=f, fill=INK)
        else:                                                         # too wide (the vertical page): wrap into lines, shrink until it fits
            while True:
                f = font(size, "medium")
                lines, cur = [], ""
                for wd in txt.split():
                    t2 = (cur + " " + wd).strip()
                    if d.textlength(t2, font=f) <= tw_ - 24 or not cur:
                        cur = t2
                    else:
                        lines.append(cur); cur = wd
                lines.append(cur)
                if (len(lines) * size * 1.18 <= th - 8 and max(d.textlength(l, font=f) for l in lines) <= tw_ - 24) or size <= 30:
                    break
                size -= 4
            y0 = (th - len(lines) * size * 1.18) / 2
            left = len(shown)
            for i, ln in enumerate(lines):
                part = ln[:max(0, left)]
                left -= len(ln) + 1
                if part:
                    d.text(((tw_ - d.textlength(ln, font=f)) / 2, y0 + i * size * 1.18), part, font=f, fill=INK)
        paste(frame, im, tx, ty, ent[3])

    def _stat(self, frame, shot, geo, t_rel, ent):
        from .stage2d import count_text
        tx, ty, tw_, th = geo["text"]
        st = shot["stat"] or dict(display="", sub="")
        num = count_text(st["display"], clamp(t_rel / 1.1))
        size = 190 if len(num) <= 6 else 140 if len(num) <= 10 else 100
        f = font(size, "bold")
        im = Image.new("RGBA", (tw_, th), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        while size > 40 and d.textlength(num, font=f) > tw_ - 20:      # (vertical page: the number must fit the narrower column)
            size -= 8; f = font(size, "bold")
        col = shade(PANEL_COLOURS[shot["colour"] % len(PANEL_COLOURS)], -0.38)
        w_ = d.textlength(num, font=f)
        d.text(((tw_ - w_) / 2, 40), num, font=f, fill=col)
        if st["sub"]:
            s2 = 48
            f2 = font(s2, "medium")
            while s2 > 24 and d.textlength(st["sub"], font=f2) > tw_ - 20:
                s2 -= 4; f2 = font(s2, "medium")
            w2 = d.textlength(st["sub"], font=f2)
            d.text(((tw_ - w2) / 2, 40 + size * 1.35), st["sub"], font=f2, fill=INK)
        paste(frame, im, tx, ty + (1 - ease_out(clamp(t_rel / 0.4))) * 30, ent[3])

    def _icons(self, frame, shot, t_rel, dur, t_abs):
        from . import entities as E, flat_env as F
        items = shot["icons"][:3]
        n = len(items)
        xs = {1: [1020], 2: [230, 1050], 3: [190, 1090, 880]}[max(1, n)]
        ys = {1: 340, 2: 330, 3: 330}[max(1, n)]
        if H > W:                                                      # vertical page: spread them down the middle
            pos = {1: [(360, 430)], 2: [(200, 430), (520, 430)], 3: [(180, 360), (540, 360), (360, 620)]}[max(1, n)]
        pal = F.PALETTES["day"]
        for i, it in enumerate(items):
            t0 = 0.15 + i * max(0.4, min(1.1, dur * 0.28))
            lt = t_rel - t0
            if lt <= 0:
                continue
            p = ease_back(clamp(lt / 0.4))
            cx, cy = xs[i], ys - (170 if (n == 3 and i == 2) else 0)
            if H > W:
                cx, cy = pos[i]
            cv = Cv(300, 300, 2)
            try:
                E.draw_entity(cv, it["entity"], 150, 130, 190 * (PORTRAIT_ICON_SCALE if H > W else 1.0) * max(0.05, p), t_abs, pal, shot["seed"] + i)
            except Exception:
                pass
            im = cv.image()
            f = font(40, "medium")
            lw = int(ImageDraw.Draw(Image.new("L", (4, 4))).textlength(it["label"], font=f)) + 20
            li = Image.new("RGBA", (lw, 60), (0, 0, 0, 0)); ImageDraw.Draw(li).text((10, 6), it["label"], font=f, fill=INK)
            paste(frame, im, cx - 150, cy - 150 + math.sin(t_abs * 1.6 + i) * 5, clamp(lt / 0.15))
            paste(frame, li, cx - lw / 2, cy + 82, clamp((lt - 0.1) / 0.2))

    # ---- Yuki
    def _yuki(self, frame, shot, geo, t_rel, mouth, t_abs):
        x, fy, s = geo["yuki"]
        if shot["layout"] in ("icons",):
            x = W / 2
        blend = clamp(t_rel / 0.30)
        prev = shot.get("prev") or {}
        pp = prev.get("pose")
        if prev.get("flip") != shot["flip"]:
            pp = None
        hop = clamp(t_rel / 0.45) if (shot.get("hop") and t_rel < 0.45) else 0.0
        s = round(s * 50) / 50.0
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        vis = int(mouth // 10) if mouth >= 10 else None
        mouth = mouth - 10 * (vis or 0)
        ox, oy = Y.draw_figure(layer, x, fy, s, pose=shot["pose"], prev_pose=pp, blend=blend, t=t_abs, face=shot["face"], amp=mouth, vis=vis,
                               gaze=shot["gaze"], tilt=shot["tilt"], flip=shot["flip"], hop=hop)
        if shot["layout"] == "fullbleed":                            # a soft paper-white halo so she reads on a busy picture
            a = layer.getchannel("A").reduce(4).filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(1.25)).resize((W, H), Image.BILINEAR)   # worked out small: full size is far too slow for a whole video
            halo = Image.new("RGBA", (W, H), (250, 246, 238, 0)); halo.putalpha(a.point(lambda v: min(255, int(v * 1.15))))
            frame.alpha_composite(halo)
        frame.alpha_composite(layer)
        # reaction cards
        head_x, head_y = ox + 240 * s, oy + 190 * s
        dirx = -1 if shot["flip"] else 1
        for i, acc in enumerate(shot.get("accents", [])[:2]):
            lt = t_rel - 0.18 - i * 0.14
            if lt <= 0:
                continue
            p = ease_back(clamp(lt / 0.32))
            size = int(max(24, 150 * s * p))
            im = accent_img(acc, max(24, int(round(size / 8.0)) * 8))
            wob = math.sin(t_abs * 4.0 + i) * 4
            im = im.rotate(wob, resample=Image.BICUBIC)
            ax = head_x + dirx * (180 + i * 70) * s - im.width / 2
            ay = head_y - (170 + (i % 2) * 20) * s - im.height / 2 + math.sin(t_abs * 2.0 + i) * 4
            paste(frame, im, ax, ay, clamp(lt / 0.12))

    # ---- one frame
    def frame(self, shot, t_rel, dur, mouth=0.0, amp=0.0, t_abs=0.0):
        frame = paper().copy()
        geo = geometry(shot["layout"], shot["side"])
        ent = self._enter(shot["enter"], t_rel, shot["side"])
        layout = shot["layout"]
        if H > W and shot.get("kind") not in ("kinetic", "ref"):               # Short: drawn pictures get a 16:9 box so the whole scene shows
            geo = dict(geo, panels=[self._drawn_box(shot, qi, r) for qi, r in enumerate(geo["panels"])])
        if layout in ("full", "mid", "center", "split", "fullbleed") and shot.get("kind") == "kinetic" and shot.get("mt"):
            self._kinetic(frame, shot, geo, t_rel, dur, t_abs, ent)
        elif layout in ("full", "mid", "center", "split", "fullbleed") and shot.get("kind") == "ref" and shot.get("ref"):
            self._ref(frame, shot, geo, t_rel, dur, t_abs, ent)
        elif layout in ("full", "mid", "center", "split", "fullbleed"):
            for qi, rect in enumerate(geo["panels"]):
                self._panel(frame, shot, qi, rect, t_rel, dur, t_abs, ent if qi == 0 else self._enter(shot["enter"], max(0.0, t_rel - 0.12), shot["side"]))
        elif layout == "title":
            self._title(frame, shot, geo, t_rel, ent)
            x, y, pw, ph = geo["panels"][0]
            pic = self._picture(shot, 0, pw, ph, t_rel, dur, t_abs).convert("RGBA")
            pic.putalpha(round_mask(pw, ph, 18))
            sc_, dx, dy, al = self._enter("rise" if shot["enter"] in ("cut", "slide") else shot["enter"], max(0.0, t_rel - 0.18), shot["side"])
            paste(frame, pic, x + dx, y + dy, al)
        elif layout == "stat":
            self._stat(frame, shot, geo, t_rel, ent)
        elif layout == "icons":
            self._icons(frame, shot, t_rel, dur, t_abs)
        self._yuki(frame, shot, geo, t_rel, float(mouth), t_abs)
        return frame
