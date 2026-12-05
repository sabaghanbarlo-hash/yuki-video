"""Animated text cards for the Collage look ("kinetic text").

Yuki stays in her corner exactly as before; the panel next to her sometimes becomes a dark, warm card where the words of the beat are
typeset on screen in time with the narration, the key words glow amber, list items pop up as cards, a pivot gets underlined:

    words      a hook / question / strong claim: the words appear as they are spoken, the key words light up  ("Why was that so *awkward?*")
    cards      2-3 options side by side (or stacked on a Short) that light up one after the other   ("MAYBE you didn't know what to say" ...)
    statement  one centred sentence on a pulsing ring with an icon                                   ("Here's something most people *don't realize.*")
    stack      "X isn't about being ..." followed by the things it is not, one line at a time

The director (collage_dir.py) chooses WHICH of these from what the beat says (`plan`), the stage (collage.py) calls `render` for every frame.
Rendering is stateless: a frame depends only on (card description, size, time), so any render worker can draw any frame.

Switches: `--motion off` (generate.py) or YUKI_MOTION=off brings back the old Collage look exactly.
"""
import functools, math, os, re

from PIL import Image, ImageDraw, ImageFilter

from .fonts import font
from .canvas import ease_out, ease_back

# ------------------------------------------------------------------ switches
CONFIG = dict(
    motion=os.environ.get("YUKI_MOTION", "on").strip().lower() not in ("off", "0", "no", "false"),
    refs=os.environ.get("YUKI_REFS", "on").strip().lower() not in ("off", "0", "no", "false"),
)


def configure(motion=None, refs=None):
    if motion is not None:
        CONFIG["motion"] = bool(motion)
    if refs is not None:
        CONFIG["refs"] = bool(refs)


def motion_on():
    return CONFIG["motion"]


def refs_on():
    return CONFIG["refs"]


# ------------------------------------------------------------------ look (taken from the reference video: charcoal, warm glow, amber)
BG_TOP, BG_BOT = (30, 24, 18), (16, 13, 10)
AMBER = (255, 178, 52)
WHITE = (247, 244, 238)
GREY = (160, 152, 142)


def clamp(x, a=0.0, b=1.0):
    return a if x < a else (b if x > b else x)


# ------------------------------------------------------------------ planning: what kind of card does this beat want?
NEG = {"not", "never", "no", "don't", "doesn't", "didn't", "can't", "won't", "isn't", "aren't", "wasn't", "cannot", "nobody", "nothing", "dont", "doesnt", "cant"}
EXTRA_STOP = {"here's", "heres", "that's", "thats", "it's", "its", "there's", "what's", "you're", "they're", "we're", "i'm", "let's", "isn't", "don't", "doesn't", "can't", "won't", "didn't"}

INSIGHT = re.compile(r"\b(here.s (something|the (thing|truth|part|problem|catch|secret|surprising)|what)|here is (the|something|what)|the (surprising|real|hidden|hard|honest|uncomfortable|crazy|weird) (part|truth|reason|thing)|"
                     r"(most|many) people (don.t|do not|never|fail|miss|forget|ignore)|what (most|many) people|nobody (tells|talks|teaches|warns)|turns? out|the (truth|secret|key|trick|answer) is|"
                     r"(here.s|this is) (why|how|where)|that.s the (point|thing|catch|secret))\b", re.I)
STACK = re.compile(r"\b(isn.t|aren.t|is not|are not|not|never|doesn.t|don.t)\s+(?:just\s+|only\s+|really\s+)?(?:about\s+|a matter of\s+)?(?:being\s+|having\s+|making\s+)?", re.I)
PIVOT = re.compile(r"\b(instead|rather than|it.s about|it is about|what matters|the (key|point|goal) is|it.s (really )?(just|simply)|is (really )?about)\b", re.I)
STRONG = re.compile(r"\b(always|never|every|everything|nothing|only|impossible|worst|best|biggest|hardest|simplest|truth|secret|nobody|everyone|forever|all)\b", re.I)
QUOTE = re.compile(r"[\"“]([^\"”]{6,80})[\"”]")


def _tokens(txt):
    return [w for w in re.sub(r"\[[^\]]*\]", " ", txt).split() if w.strip()]


def _nw(w):
    return re.sub(r"[^\w']", "", w.lower().replace("’", "'"))


def _stop():
    from .collage_dir import QSTOP, FILLER_WORDS
    return QSTOP | FILLER_WORDS | EXTRA_STOP


def content_idx(words):
    st = _stop()
    return [i for i, w in enumerate(words) if _nw(w) not in st and len(_nw(w)) >= 3]


def pick_hl(words, tail=True, after=None):
    """Which words light up.  Default: the last content word (+ a negator or a second content word right before it).  `after` = only look past that index."""
    ci = [i for i in content_idx(words) if after is None or i > after]
    if not ci:
        return []
    last = ci[-1]
    hl = [last]
    if last - 1 >= 0 and _nw(words[last - 1]) in NEG:
        hl.insert(0, last - 1)
    elif len(ci) >= 2 and ci[-2] == last - 1 and len(_nw(words[last])) + len(_nw(words[last - 1])) <= 18 and (after is not None or len(words) <= 6):
        hl.insert(0, ci[-2])
    elif last - 1 >= 0 and _nw(words[last - 1]) in ("really", "so", "too", "very") and False:
        hl.insert(0, last - 1)
    return hl


def _icon_for(text):
    try:
        from . import icons
        hit = icons.find(text, 1)
        return hit[0][0] if hit else None
    except Exception:
        return None


def split_kicker(txt):
    """'Have you ever walked away from a conversation, wondering why it felt awkward?' -> (small grey lead-in, big line)."""
    m = list(re.finditer(r"[,;:—–…]\s+|\.\.\.\s*", txt))
    for c in m:
        a, b = txt[:c.start()].strip(), txt[c.end():].strip()
        if 3 <= len(a.split()) <= 9 and 2 <= len(b.split()) <= 8:
            return a + "…", b
    return None, txt


def list_parts(txt):
    """'You didn't know what to say, you talked too much, or they didn't seem interested' -> three short parts (2-3 only, each 2-8 words)."""
    t = re.sub(r"\[[^\]]*\]", " ", txt).strip()
    qm = t.endswith("?")
    t = t.rstrip(".!?…")
    parts = [p.strip() for p in re.split(r"\s*[,;]\s*(?:and\s+|or\s+|but\s+)?|\s+or\s+(?=maybe\b)", t) if p.strip()]
    if len(parts) < 2 and re.search(r"\bmaybe\b.*\bor maybe\b", t, re.I):
        parts = [p.strip() for p in re.split(r"\s+or\s+(?=maybe)", t, flags=re.I)]
    parts = [re.sub(r"^(?:and|or|but|then|so)\s+", "", p, flags=re.I).strip() for p in parts]
    if not (2 <= len(parts) <= 3) or any(not (2 <= len(p.split()) <= 8) or len(p) > 46 for p in parts):
        return None
    if sum(len(p.split()) for p in parts) < 6:
        return None
    if len(parts) == 2 and (qm or not re.search(r"\b(or|maybe|either|whether)\b", t, re.I)):      # "X, wondering why Y" is one thought, not two options
        return None
    if any(re.match(r"\w+ing\b", p) for p in parts[1:]):
        return None
    return parts


def stack_parts(txt):
    """'Great communication isn't about being the funniest, the smartest, or the most talkative' -> (lead-in, [lines])."""
    t = re.sub(r"\[[^\]]*\]", " ", txt).strip().rstrip(".!?…")
    m = STACK.search(t)
    if not m or m.start() < 4:
        return None
    lead, rest = t[:m.end()].strip(), t[m.end():].strip()
    items = [re.sub(r"^(?:and|or|but|nor)\s+", "", p.strip(), flags=re.I) for p in re.split(r"\s*,\s*|\s+or\s+|\s+nor\s+", rest) if p.strip()]
    if not (2 <= len(items) <= 4) or any(not (1 <= len(p.split()) <= 5) for p in items):
        return None
    return lead + "…", [i[:1].upper() + i[1:] for i in items]


def wants_whole(txt):
    """True when the sentence should stay ONE beat because it is a list / 'isn't about X, Y, Z' (it needs the whole sentence to play out)."""
    if len(txt.split()) > 26:
        return False
    return bool(stack_parts(txt) or list_parts(txt))


def plan(txt, role=None, forced=None, hl_words=None):
    """-> card description (dict) or None.  `forced` = one of words / cards / statement / stack; `hl_words` = text of the words to light up."""
    t = re.sub(r"\[[^\]]*\]", " ", txt).strip()
    words = t.split()
    n = len(words)
    if n < 2:
        return None
    low = t.lower()

    def with_hl(words_, default):
        if hl_words:
            want = {_nw(x) for x in hl_words.split()}
            idx = [i for i, w in enumerate(words_) if _nw(w) in want]
            if idx:
                return idx
        return default

    def mk_words(style, p, kicker=None, main=None, underline=False, after=None, hl=None, icon=False):
        main = main or t
        ws = main.split()
        d = dict(style=style, kicker=kicker, words=ws, hl=with_hl(ws, hl if hl is not None else pick_hl(ws, after=after)), underline=underline, p=p)
        d["icon"] = (_icon_for(t) or "1f4a1") if icon else None
        return d

    sp = stack_parts(t) if forced in (None, "stack") else None
    if sp:
        lead, lines = sp
        return dict(style="stack", kicker=lead, items=[dict(label=l, icon=_icon_for(l)) for l in lines], p=1.0)
    lp = list_parts(t) if forced in (None, "cards") else None
    if lp:
        maybe = [bool(re.match(r"maybe\b", p, re.I)) for p in lp]
        items = []
        for i, p in enumerate(lp):
            tag = ("MAYBE" if i == 0 else "OR MAYBE" if i == len(lp) - 1 else "MAYBE") if maybe[i] else f"{i + 1:02d}"
            lab = re.sub(r"^maybe\s+", "", p, flags=re.I)
            items.append(dict(label=lab[:1].upper() + lab[1:], tag=tag, icon=_icon_for(lab)))
        return dict(style="cards", kicker=None, items=items, p=0.95)
    if forced == "statement" or INSIGHT.search(low):
        return mk_words("statement", 0.9, icon=True, hl=None)
    if forced == "words":
        k, main = split_kicker(t)
        return mk_words("words", 1.0, kicker=k, main=main)
    if role == "hook" or t.endswith("?"):
        k, main = split_kicker(t)
        return mk_words("words", 0.55, kicker=k, main=main)
    pv = PIVOT.search(t)
    if pv and n <= 12:
        after = len(t[:pv.end()].split()) - 1
        return mk_words("words", 0.7, underline=True, after=after if after < n - 1 else None)
    if QUOTE.search(t) and n <= 14:
        q = QUOTE.search(t).group(1)
        return mk_words("statement", 0.6, main=q, icon=False)
    if n <= 10 and STRONG.search(t):
        m = STRONG.search(t)
        idx = [i for i, w in enumerate(words) if _nw(w) == m.group(1).lower()]
        hl = idx[:1] if idx and idx[0] in content_idx(words) or (idx and _nw(words[idx[0]]) in ("never", "always", "nothing", "everything", "nobody", "everyone", "only")) else None
        return mk_words("words", 0.35, hl=hl)
    return None


# ------------------------------------------------------------------ drawing helpers
@functools.lru_cache(maxsize=16)
def card_bg(w, h):
    """Charcoal rounded card with a warm glow in one corner (the reference video's look)."""
    top, bot = BG_TOP, BG_BOT
    ys = (Image.linear_gradient("L").resize((w, h)).point(lambda v: v))          # 0 at the top -> 255 at the bottom
    base = Image.merge("RGB", [ys.point(lambda v, a=top[i], b=bot[i]: int(a + (b - a) * v / 255.0)) for i in range(3)])
    glow = Image.new("L", (w, h), 0)
    ImageDraw.Draw(glow).ellipse((int(w * 0.52), int(-h * 0.45), int(w * 1.25), int(h * 0.55)), fill=70)
    glow = glow.filter(ImageFilter.GaussianBlur(max(20, min(w, h) // 5)))
    warm = Image.new("RGB", (w, h), (120, 72, 18))
    base.paste(warm, (0, 0), glow)
    img = base.convert("RGBA")
    r = int(min(w, h) * 0.05) + 6
    m = Image.new("L", (w * 2, h * 2), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w * 2 - 1, h * 2 - 1), radius=r * 2, fill=255)
    m = m.resize((w, h), Image.LANCZOS)
    ImageDraw.Draw(img).rounded_rectangle((0, 0, w - 1, h - 1), radius=r, outline=(255, 255, 255, 26), width=2)
    img.putalpha(m)
    return img


@functools.lru_cache(maxsize=2048)
def _layout(words, size, maxw, weight, align):
    """-> ([(index, x, y, width)], block_w, block_h): the words flowed into lines no wider than maxw."""
    f = font(size, weight)
    space = f.getlength(" ")
    lines, cur, curw = [], [], 0.0
    for i, w in enumerate(words):
        ww = f.getlength(w)
        add = ww if not cur else space + ww
        if cur and curw + add > maxw:
            lines.append((cur, curw)); cur, curw = [(i, ww)], ww
        else:
            cur.append((i, ww)); curw += add
    if cur:
        lines.append((cur, curw))
    lh = int(size * 1.2)
    out, bw = [], 0
    for r, (ln, lw) in enumerate(lines):
        x = 0.0 if align == "left" else (maxw - lw) / 2.0
        bw = max(bw, lw)
        for i, ww in ln:
            out.append((i, x, r * lh, ww)); x += ww + space
    return out, bw, len(lines) * lh


def fit_block(words, maxw, maxh, max_size, min_size=26, weight="semibold", align="left", max_lines=4):
    words = tuple(words)
    size = int(max_size)
    while size >= min_size:
        out, bw, bh = _layout(words, size, int(maxw), weight, align)
        if bh <= maxh and len({y for _, _, y, _ in out}) <= max_lines:
            return size, out, bw, bh
        size -= 4
    out, bw, bh = _layout(words, min_size, int(maxw), weight, align)
    return min_size, out, bw, bh


def word_times(words, dur, lead=0.12, span=0.80):
    wt = [len(w) + 2.0 for w in words]
    tot = sum(wt)
    t, out = lead, []
    for w in wt:
        out.append(t)
        t += w / tot * (dur * span - lead)
    return out


def _paste(img, color, mask, box=None):
    if box:
        img.paste(color + (255,), (box[0], box[1]), mask)
    else:
        img.paste(color + (255,), (0, 0), mask)


def draw_words(img, words, pos, size, ox, oy, times, t, hl, weight="semibold", underline=False, glow=True):
    """Draw the words that have appeared so far, each one rising and fading in; words in `hl` in amber with a soft glow."""
    w, h = img.size
    f = font(size, weight)
    mn = Image.new("L", (w, h), 0); mh = Image.new("L", (w, h), 0)
    dn, dh = ImageDraw.Draw(mn), ImageDraw.Draw(mh)
    hl = set(hl)
    box = None
    run = {}
    for i, x, y, ww in pos:
        p = clamp((t - times[i]) / 0.30)
        if p <= 0:
            continue
        e = ease_out(p)
        a = int(255 * e)
        yy = oy + y + (1 - e) * size * 0.30
        if i in hl:
            sc_boost = 1.0 + 0.05 * math.sin(math.pi * clamp((t - times[i]) / 0.5))
            dh.text((ox + x, yy), words[i], font=f if sc_boost < 1.01 else font(int(size * sc_boost), weight), fill=a)
            bx = (ox + x - 20, yy - 20, ox + x + ww + 20, yy + size * 1.4 + 20)
            box = bx if box is None else (min(box[0], bx[0]), min(box[1], bx[1]), max(box[2], bx[2]), max(box[3], bx[3]))
            ln = run.setdefault(y, [x, x + ww, times[i]]); ln[0] = min(ln[0], x); ln[1] = max(ln[1], x + ww); ln[2] = max(ln[2], times[i])
        else:
            dn.text((ox + x, yy), words[i], font=f, fill=a)
    _paste(img, WHITE, mn)
    if box is not None:
        b = (max(0, int(box[0])), max(0, int(box[1])), min(w, int(box[2])), min(h, int(box[3])))
        if b[2] > b[0] and b[3] > b[1] and glow:
            g = mh.crop(b).filter(ImageFilter.GaussianBlur(max(6, size * 0.22))).point(lambda v: int(v * 0.65))
            img.paste(AMBER + (255,), (b[0], b[1]), g)
        _paste(img, AMBER, mh)
        if underline:
            for y, (x0, x1, tt) in run.items():
                p = ease_out(clamp((t - tt - 0.25) / 0.45))
                if p > 0:
                    th = max(3, int(size * 0.06))
                    yy = oy + y + size * 1.12
                    ImageDraw.Draw(img).rounded_rectangle((ox + x0, yy, ox + x0 + (x1 - x0) * p, yy + th), radius=th // 2, fill=AMBER + (255,))


@functools.lru_cache(maxsize=256)
def _icon(hexcode, size):
    from . import icons
    return icons.image(hexcode, size)


def icon_chip(size, hexcode=None, lit=False):
    """A round glass chip with the icon in it (a plain amber ring when there is no icon)."""
    s = int(size)
    im = Image.new("RGBA", (s * 2, s * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((0, 0, s * 2 - 1, s * 2 - 1), fill=(255, 176, 50, 46) if lit else (255, 255, 255, 22), outline=(255, 176, 50, 190) if lit else (255, 255, 255, 36), width=3)
    im = im.resize((s, s), Image.LANCZOS)
    ic = None
    if hexcode:
        try:
            ic = _icon(hexcode, int(s * 0.58))
        except Exception:
            ic = None
    if ic is not None:
        im.alpha_composite(ic, ((s - ic.width) // 2, (s - ic.height) // 2))
    else:
        d2 = ImageDraw.Draw(im)
        c, r = s // 2, int(s * 0.14)
        d2.ellipse((c - r, c - r, c + r, c + r), fill=AMBER + (255,) if lit else GREY + (255,))
    return im


def _put(img, sprite, x, y, alpha=1.0):
    if alpha < 1.0:
        sprite = sprite.copy(); a = sprite.getchannel("A").point(lambda v: int(v * alpha)); sprite.putalpha(a)
    img.alpha_composite(sprite, (int(x), int(y))) if (0 <= x and 0 <= y and x + sprite.width <= img.width and y + sprite.height <= img.height) else _put_clipped(img, sprite, x, y)


def _put_clipped(img, sprite, x, y):
    x, y = int(x), int(y)
    sx, sy = max(0, -x), max(0, -y)
    ex, ey = min(sprite.width, img.width - x), min(sprite.height, img.height - y)
    if ex > sx and ey > sy:
        img.alpha_composite(sprite.crop((sx, sy, ex, ey)), (x + sx, y + sy))


def _kicker(img, text, pad, size, t, alpha=1.0):
    p = ease_out(clamp(t / 0.35)) * alpha
    if p <= 0 or not text:
        return 0
    f = font(size, "medium")
    w, h = img.size
    ws = tuple(text.split())
    pos, bw, bh = _layout(ws, size, int(w - pad * 2), "medium", "left")
    m = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(m)
    for i, x, y, ww in pos:
        d.text((pad + x, pad + y - (1 - p) * 8), ws[i], font=f, fill=int(255 * p * 0.9))
    _paste(img, GREY, m)
    return bh


# ------------------------------------------------------------------ the four styles
def _r_words(mt, w, h, t, dur, centered=False):
    img = card_bg(w, h).copy()
    pad = int(min(w, h) * 0.085)
    words = mt["words"]
    kb = 0
    ksz = max(18, int(h * (0.050 if w >= h else 0.034)))
    if mt.get("kicker"):
        kb = _kicker(img, mt["kicker"], pad, ksz, t, alpha=1.0 if t < dur * 0.3 else 0.78) + ksz
    avail_h = h - pad * 2 - kb
    size, pos, bw, bh = fit_block(words, w - pad * 2, avail_h, h * (0.19 if w >= h else 0.11), min_size=28, align="center" if centered else "left")
    oy = pad + kb + max(0, (avail_h - bh) / 2) * (0.92 if not mt.get("kicker") else 1.0)
    ox = pad
    draw_words(img, words, pos, size, ox, oy, word_times(words, dur), t, mt.get("hl", []), underline=mt.get("underline", False))
    return img


def _r_statement(mt, w, h, t, dur):
    img = card_bg(w, h).copy()
    cx, cy = w / 2, h / 2
    ring = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(ring)
    base = min(w, h) * 0.50
    for k in range(3):
        ph = (t * 0.22 + k / 3.0) % 1.0
        r = base * (0.55 + 0.65 * ph)
        d.ellipse((cx - r, cy - r * 0.9, cx + r, cy + r * 0.9), outline=(255, 190, 90, int(46 * (1 - ph) * ease_out(clamp(t / 0.6)))), width=2)
    img.alpha_composite(ring)
    words = mt["words"]
    pad = int(min(w, h) * 0.10)
    icon_s = int(min(w, h) * 0.17) if mt.get("icon") else 0
    gap = int(icon_s * 0.35)
    avail_h = h - pad * 2 - icon_s - gap
    size, pos, bw, bh = fit_block(words, w - pad * 2, avail_h, h * (0.12 if w >= h else 0.075), min_size=26, align="center", max_lines=5)
    block_h = icon_s + (gap if icon_s else 0) + bh
    top = (h - block_h) / 2
    if icon_s:
        p = ease_back(clamp(t / 0.45))
        chip = icon_chip(max(8, int(icon_s * max(0.05, p))), mt["icon"], lit=False)
        _put(img, chip, cx - chip.width / 2, top + (icon_s - chip.height) / 2, clamp(t / 0.2))
    draw_words(img, words, pos, size, pad, top + icon_s + (gap if icon_s else 0), word_times(words, dur, lead=0.25), t, mt.get("hl", []), weight="semibold")
    return img


def _card_sprite(cw, ch, lit):
    im = Image.new("RGBA", (cw * 2, ch * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    r = int(min(cw, ch) * 0.09)
    d.rounded_rectangle((0, 0, cw * 2 - 1, ch * 2 - 1), radius=r * 2, fill=(255, 168, 40, 26) if lit else (255, 255, 255, 14),
                        outline=(255, 176, 50, 215) if lit else (255, 255, 255, 34), width=4)
    return im.resize((cw, ch), Image.LANCZOS)


@functools.lru_cache(maxsize=64)
def _glow_sprite(cw, ch):
    pad = 34
    g = Image.new("L", (cw + pad * 2, ch + pad * 2), 0)
    ImageDraw.Draw(g).rounded_rectangle((pad, pad, pad + cw, pad + ch), radius=int(min(cw, ch) * 0.1), fill=120)
    g = g.filter(ImageFilter.GaussianBlur(18))
    out = Image.new("RGBA", g.size, AMBER + (0,))
    out.putalpha(g)
    return out, pad


def _r_cards(mt, w, h, t, dur):
    img = card_bg(w, h).copy()
    items = mt["items"]
    n = len(items)
    portrait = h > w
    pad = int(min(w, h) * 0.07)
    gap = int(min(w, h) * 0.035)
    ktop = 0
    if mt.get("kicker"):
        ksz = max(18, int(h * 0.05))
        ktop = _kicker(img, mt["kicker"], pad, ksz, t) + ksz
    if portrait:
        cw = w - pad * 2
        ch = int(min((h - pad * 2 - ktop - gap * (n - 1)) / n, h * 0.27))
        xs = [pad] * n
        total = ch * n + gap * (n - 1)
        y0 = ktop + pad + max(0, (h - pad * 2 - ktop - total) / 2)
        ys = [y0 + i * (ch + gap) for i in range(n)]
    else:
        cw = int((w - pad * 2 - gap * (n - 1)) / n)
        ch = int(min(h - pad * 2 - ktop, h * 0.66))
        xs = [pad + i * (cw + gap) for i in range(n)]
        ys = [ktop + pad + max(0, (h - pad * 2 - ktop - ch) / 2)] * n
    share = (dur * 0.80 - 0.12) / n
    starts = [0.12 + i * share for i in range(n)]
    n_vis = sum(1 for s in starts if t >= s)
    for i, it in enumerate(items):
        p = clamp((t - starts[i]) / 0.42)
        if p <= 0:
            continue
        lit = (i == n_vis - 1)
        e = ease_out(p)
        sprite = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        sprite.alpha_composite(_card_sprite(cw, ch, lit))
        chip_s = int(min(ch * 0.30, cw * 0.30)) if not portrait else int(ch * 0.46)
        chip = icon_chip(chip_s, it.get("icon"), lit)
        ip = int(min(cw, ch) * 0.08)
        sprite.alpha_composite(chip, (ip + 4, ip + 4))
        # tag + label
        tag_sz = max(14, int(min(cw, ch) * (0.075 if not portrait else 0.11)))
        lab_sz_max = int(min(cw * 0.15, ch * (0.20 if not portrait else 0.26)))
        if portrait:
            tx = ip + chip_s + int(ip * 1.6)
            tw = cw - tx - ip * 1.6
            size, pos, bw, bh = fit_block(it["label"].split(), tw, ch - ip * 2 - tag_sz * 1.6, max(26, lab_sz_max), min_size=22, align="left", max_lines=3)
            ty = (ch - (tag_sz * 1.5 + bh)) / 2
        else:
            tx = ip + 4
            tw = cw - tx - ip * 1.2
            size, pos, bw, bh = fit_block(it["label"].split(), tw, ch - (ip * 2 + chip_s + tag_sz * 2.2), max(26, lab_sz_max), min_size=20, align="left", max_lines=4)
            ty = ch - ip - bh - tag_sz * 1.7
        mk = Image.new("L", (cw, ch), 0); md = ImageDraw.Draw(mk)
        tm = Image.new("L", (cw, ch), 0); td = ImageDraw.Draw(tm)
        if it.get("tag"):
            td.text((tx, ty), it["tag"], font=font(tag_sz, "semibold"), fill=255)
        f = font(size, "semibold")
        for wi, x, y, ww in pos:
            md.text((tx + x, ty + tag_sz * 1.55 + y), it["label"].split()[wi], font=f, fill=255 if lit or n_vis == n else 235)
        tint = AMBER if lit else GREY
        sprite.paste(tint + (255,), (0, 0), tm)
        sprite.paste(WHITE + (255,), (0, 0), mk)
        if lit:
            g, gp = _glow_sprite(cw, ch)
            _put(img, g, xs[i] - gp, ys[i] + (1 - e) * 30 - gp, e * (0.75 + 0.25 * math.sin(t * 3.0)))
        sc = 0.94 + 0.06 * ease_back(p)
        if sc != 1.0:
            sprite = sprite.resize((max(1, int(cw * sc)), max(1, int(ch * sc))), Image.BILINEAR)
        _put(img, sprite, xs[i] + (cw - sprite.width) / 2, ys[i] + (ch - sprite.height) / 2 + (1 - e) * 30, e)
    return img


def _r_stack(mt, w, h, t, dur):
    img = card_bg(w, h).copy()
    pad = int(min(w, h) * 0.085)
    items = mt["items"]
    n = len(items)
    ksz = max(20, int(h * (0.062 if w >= h else 0.04)))
    kb = _kicker(img, mt["kicker"], pad, ksz, t) if mt.get("kicker") else 0
    row_h = min((h - pad * 2 - kb - ksz * 0.8) / n, h * 0.17)
    size = int(min(row_h * 0.62, h * 0.092 if w >= h else h * 0.05))
    chip_s = int(row_h * 0.62)
    top = pad + kb + ksz * 0.9 + max(0, (h - pad * 2 - kb - ksz * 0.9 - row_h * n) / 2)
    share = (dur * 0.80 - 0.15) / n
    f = font(size, "semibold")
    dim = ease_out(clamp((t - dur * 0.80) / 0.35)) * 0.55                        # once all are said they fade back: the next beat says what it IS about
    for i, it in enumerate(items):
        s0 = 0.15 + i * share
        p = clamp((t - s0) / 0.40)
        if p <= 0:
            continue
        e = ease_out(p)
        y = top + i * row_h + (1 - e) * 22
        a = e * (1.0 - dim) if i == n - 1 or dim == 0 else e * (1.0 - dim)
        lit = (t < s0 + share * 0.9) and dim == 0
        chip = icon_chip(chip_s, it.get("icon"), lit)
        _put(img, chip, pad, y + (row_h - chip_s) / 2, a)
        m = Image.new("L", img.size, 0)
        ImageDraw.Draw(m).text((pad + chip_s + int(chip_s * 0.45), y + (row_h - size * 1.2) / 2), it["label"], font=f, fill=int(255 * a))
        _paste(img, WHITE, m)
    return img


STYLES = dict(words=_r_words, cards=_r_cards, stack=_r_stack, statement=_r_statement)


def render(mt, w, h, t, dur):
    """The card (RGBA, rounded, w x h) `t` seconds after the beat started."""
    fn = STYLES.get(mt.get("style"), _r_words)
    return fn(mt, int(w), int(h), max(0.0, float(t)), max(0.6, float(dur)))
