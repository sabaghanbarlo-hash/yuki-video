"""Pictures of the character (or person, creature, object) a line is about, so that a line about Zuko shows Zuko and not just any scene of his show.

Candidates come from the film's fan wiki, Wikipedia and (checked only) the film's scenes on TMDB.  With GEMINI_API_KEY a vision model looks at
them and keeps the ones that really show the character, best first.  Without it only wiki pictures whose file name names the character are used.
Nothing here fails a video: no picture means the beat is drawn instead of showing somebody else.
"""
import base64, io, json, re, urllib.parse
from pathlib import Path

from PIL import Image

from . import brain as B, media as M

SKIP = re.compile(r"logo|icon|toy|statue|cosplay|poster|cover|comic|concept|sketch|lego|funko|game|card|symbol|signature|\bmap\b|figure|merch|svg|gif|ogg|webm", re.I)
GROUP = re.compile(r"\band\b|\bvs\b|\bwith\b|&|,|confront", re.I)


def _api(host, **q):
    q.update(format="json", action="query")
    url = f"https://{host}{'' if 'fandom' in host else '/w'}/api.php?" + urllib.parse.urlencode(q)
    data, _ = M._get(url, timeout=25, tries=2)
    return json.loads(data).get("query") or {}


def _words(name):
    return [w for w in re.findall(r"[a-z0-9]+", name.lower()) if len(w) > 2 and w not in ("the", "mrs", "doctor", "lord")]


def _slugs(title, hint):
    t = title.lower()
    short = t.split(":")[0]
    first = re.sub(r"[^a-z0-9]", "", (re.sub(r"^the\s+", "", short).split() or [""])[0])
    tail = re.sub(r"[^a-z0-9]", "", t.split(":", 1)[1]) if ":" in t else ""
    out = [hint or "", re.sub(r"[^a-z0-9]", "", short), re.sub(r"[^a-z0-9]", "", re.sub(r"^the\s+", "", short)), re.sub(r"[^a-z0-9]+", "-", t).strip("-"), first, tail]
    return [s for i, s in enumerate(out) if re.fullmatch(r"[a-z0-9-]{3,60}", s) and s not in out[:i]]


def _wiki_urls(subject, title, hint):
    want = _words(subject)
    for slug in _slugs(title, hint):
        host = f"{slug}.fandom.com"
        try:
            pages = list(_api(host, titles=subject, redirects=1, prop="images|pageimages", imlimit=200, piprop="name").get("pages", {}).values())
            pg = pages[0] if pages else {}
            main = "File:" + pg["pageimage"].replace("_", " ") if pg.get("pageimage") else None
            files = [i["title"] for i in pg.get("images", [])]
            named = [f for f in files if any(w in f.lower() for w in want) and not SKIP.search(f) and not GROUP.search(f)]
            if main and not SKIP.search(main):
                named = [main] + [f for f in named if f != main]
            if not named:
                continue
            info = _api(host, titles="|".join(named[:12]), prop="imageinfo", iiprop="url|size", iiurlwidth=1280).get("pages", {})
            by = {p.get("title"): (p.get("imageinfo") or [{}])[0] for p in info.values()}
            urls = [by[f].get("thumburl") or by[f].get("url") for f in named[:12] if by.get(f, {}).get("width", 0) >= 300]
            if urls:
                return urls
        except Exception as e:
            M.log(f"wiki {slug}: {type(e).__name__} {e}")
    return []


def _wikipedia_url(subject, title):
    try:
        pages = _api("en.wikipedia.org", generator="search", gsrsearch=f"{subject} {title} character", gsrlimit=3,
                     prop="pageimages", piprop="original", pilicense="any").get("pages", {})
        for p in sorted(pages.values(), key=lambda p: p.get("index", 9)):
            src = (p.get("original") or {}).get("source", "")
            if src and not SKIP.search(src.rsplit("/", 1)[-1]) and any(w in p.get("title", "").lower() for w in _words(subject)):
                return [src]
    except Exception as e:
        M.log(f"wikipedia {subject!r}: {type(e).__name__} {e}")
    return []


def _look(subject, title, paths):
    """-> indices of the pictures that really show the subject, best first; None when no vision model answers."""
    prov = B._provider()
    if not prov or prov["kind"] != "gemini":
        return None
    parts = [dict(text=f"Each numbered picture is a candidate for a video line about {subject} from {title}. Keep only pictures where {subject} is clearly "
                       f"the main figure (never another character on their own). Prefer frames from the film or series itself over fan art, comics, toys or "
                       f"cosplay, and sharp wide pictures over tiny ones. Answer with JSON only: {{\"best\":[numbers, best first]}}. Use [] if none shows {subject}.")]
    for i, p in enumerate(paths):
        im = Image.open(p).convert("RGB")
        im.thumbnail((320, 320))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=80)
        parts += [dict(text=f"Picture {i}:"), dict(inlineData=dict(mimeType="image/jpeg", data=base64.b64encode(buf.getvalue()).decode()))]
    body = dict(contents=[dict(role="user", parts=parts)], generationConfig=dict(temperature=0.1, responseMimeType="application/json"))
    last = None
    for model in prov["models"][:3]:
        for wait in (8, 25):
            try:
                data = B._post(prov["url"].format(model=model), {"x-goog-api-key": prov["key"]}, body)
                txt = "".join(x.get("text", "") for x in data["candidates"][0]["content"]["parts"])
                best = json.loads(re.sub(r"^```(?:json)?|```$", "", txt.strip(), flags=re.M))["best"]
                return [int(i) for i in best if 0 <= int(i) < len(paths)]
            except Exception as e:
                last = getattr(e, "code", type(e).__name__)
                if last in (400, 404):
                    break
                import time
                time.sleep(wait)
    M.log(f"vision check not available ({last})")
    return None


def pictures(subject, title, cache, wiki=None, scenes=(), n=10):
    """-> up to n picture paths showing `subject` from `title`."""
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    key = re.sub(r"[^a-z0-9]+", "-", f"{subject}-{title}".lower())[:80]
    paths = []
    for i, url in enumerate(_wiki_urls(subject, title, wiki) + _wikipedia_url(subject, title)):
        p = cache / f"who-{key}-{i}.jpg"
        try:
            if not p.exists():
                data, _ = M._get(url, timeout=40, tries=2)
                M._as_image(data, 300).save(p, quality=90)
            paths.append(str(p))
        except Exception as e:
            M.log(f"picture of {subject!r}: {type(e).__name__}")
    allc = paths[:8] + [s for s in scenes][:6]              # a few good candidates: fewer pictures = a much faster check
    if not allc:
        return []
    best = _look(subject, title, allc)
    return [allc[i] for i in best][:n] if best is not None else paths[:n]
