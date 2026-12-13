"""References: real pictures (and your own clips) of the things the narrator names.

When the script talks about a film, a series, a person or a painting, the video can show the real thing next to Yuki so the audience knows what
is meant, the way the reference video shows a scene of the show or a portrait of the author.

    [movie: Inception]  [series: Better Call Saul]  [person: Ursula K. Le Guin]  [painting: The Starry Night]  [photo: Stanford prison experiment]
    [clip: file:jaws.mp4 @30]      <- a clip of YOUR OWN in media/clips/, starting at second 30 (plays muted under the narration)

Cues are optional: the director also spots "in the movie Inception", "the series Better Call Saul", "psychologist Daniel Kahneman",
"the painting The Starry Night" ... in the words themselves, and an LLM art director (lab/brain.py, optional) can name references too.
Every candidate is checked against the web database before it is used, so a wrong guess just means no reference (the lab draws the picture as before).

Where pictures come from (all through the normal internet access of the GitHub runner; each step falls back to the next):
    films / series   TMDB (free key in the repository secret TMDB_API_KEY): up to 4 text-free scenes ("backdrops") of the title
                     -> else the film's picture on Wikipedia
    people           the portrait on Wikipedia / Wikimedia Commons (free licences only), TMDB profile photo for actors and directors
    paintings, places, things   Wikimedia Commons (CC0 / public domain / CC BY / CC BY-SA)
    clips            your own files in media/clips/ (a file whose name shares words with the title is used by itself; or name it with [clip: file:...])
Real footage of recent films cannot be downloaded legally by a script, so a film shows as a few of its scenes with a slow film-look move and a
title tag; drop your own clip into media/clips/ to show moving footage.  Credits (and the TMDB notice) are added to <video>.credits.txt.
Nothing here fails a video: no key, no network, no match -> the beat is drawn by the lab as before.
"""
import hashlib, json, os, re, shutil, subprocess, urllib.parse
from pathlib import Path

from PIL import Image

from . import media as M

TMDB_API = "https://api.themoviedb.org/3"
TMDB_IMG = "https://image.tmdb.org/t/p/"
TMDB_NOTICE = "This product uses the TMDB API but is not endorsed or certified by TMDB. Film and series pictures belong to their owners."
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm", ".mkv")

FILM_WORD = r"(?i:movie|film|show|series|sitcom|anime|miniseries|documentary|cartoon|trilogy|saga|sequel|episode)"
CAP = r"[A-Z0-9][\w'’:\-&.!]*"
TITLE = rf"{CAP}(?:\s+(?:of|the|a|an|and|in|on|to|for|at|vs\.?|&|{CAP})){{0,6}}"
NAME = r"[A-Z][a-z]+(?:[-'’][A-Z][a-z]+)?(?:\s+(?:[A-Z]\.|van|von|de|da|di|der|la|le|bin|ibn|al|el))?(?:\s+[A-Z][a-z]+(?:[-'’][A-Z][a-z]+)?){1,2}"
JOB = r"(?i:Dr\.?|Prof(?:essor)?\.?|psychologist|philosopher|neuroscientist|scientist|physicist|economist|author|writer|novelist|poet|painter|artist|stoic|emperor|inventor|mathematician|biologist|astronaut|director|researcher|therapist|psychiatrist|historian|sociologist|chemist|entrepreneur|founder|comedian|actor|actress|singer)"

BAD_TITLES = {"the", "a", "an", "it", "this", "that", "these", "those", "i", "you", "he", "she", "we", "they", "there", "here", "when", "what", "why", "how", "yes", "no", "and", "but", "so", "one", "two"}
NOT_NAMES = re.compile(r"^(?:the|this|that|these|those|one|every|some|many|most|all|your|our|their|his|her)\b", re.I)


# ------------------------------------------------------------------ 1. spotting references in the words
def _clean_title(t):
    t = t.strip(" .,:;!?\"“”'’-")
    t = re.sub(r"\s+(?:and|but|where|which|that|when|who|is|was|with|has|had|did|does|for|in|on|at|to|of)$", "", t, flags=re.I).strip(" ,.")
    if not t or t.lower() in BAD_TITLES or len(t) > 50 or len(t) < 2:
        return None
    return t


def fill_on():
    """The three-way mix (the default): drawn animation, animated text and film scenes all through the video. Repository variable YUKI_FILM_FILL=off goes back."""
    return (os.environ.get("YUKI_FILM_FILL") or "on").strip().lower() not in ("off", "0", "no", "false")


LEAD_WORDS = {"take", "meet", "consider", "imagine", "think", "like", "even", "then", "remember", "watch", "specifically", "also", "look", "enter", "or", "so", "now", "see", "when", "just"}


def characters(plan, cache_dir, deadline):
    """Works out who each beat is about (shot["who"]) and fetches pictures of them -> {(film title, name): [paths]}."""
    import time
    from . import characters as CH
    shots = [sh for sc in plan["scenes"] if sc.get("style") == "collage" for sh in sc["shots"]]
    films, hints = {}, {}
    for sh in shots:
        r = sh.get("ref")
        if sh.get("kind") != "ref" or not r or r.get("rtype", r.get("type")) not in ("movie", "tv"):
            continue
        films.setdefault(r["title"], r)
        name = r.get("subject")
        if not name:                                                  # no art director: "Zuko from Avatar", "Terence Fletcher from Whiplash"
            m = re.search(rf"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)\s+from\s+(?:[Tt]he\s+)?{re.escape(re.sub(r'^The ', '', r['title']).split()[0].rstrip(':'))}", sh.get("text", ""))
            name = m.group(1) if m else None
            if name:
                w = name.split()
                if w[0].lower() in LEAD_WORDS or w[0].lower() in BAD_TITLES:
                    w = w[1:]
                name = " ".join(w) or None
        if name:
            sh["named_who"] = name
            hints.setdefault((r["title"], name), r.get("wiki"))
    # carry the character through the lines that follow ("he", "his story") until another one, or another film, comes up
    title, who, quiet = None, None, 0
    for sh in shots:
        r = sh.get("ref") if sh.get("kind") == "ref" else None
        if r and r.get("title") in films and r["title"] != title:
            title, who = r["title"], None
        said = [(t, n) for t, n in hints if re.search(rf"\b{re.escape(n.split()[-1])}\b", sh.get("text", ""))]
        if sh.get("named_who") and title:
            who = sh["named_who"]
        elif said:
            title, who = said[0]
        quiet = 0 if (sh.get("named_who") or said) else quiet + 1
        if quiet > 8:                                                 # nobody has mentioned them for a while: stop showing them
            who = None
        sh["who"] = (title, who) if who else None
    pics = {}
    from concurrent.futures import ThreadPoolExecutor

    def one(item):
        (t, name), wiki = item
        if time.time() > deadline:
            return (t, name), []
        try:
            got = CH.pictures(name, t, cache_dir, wiki, films[t].get("paths") or [])
        except Exception as e:
            M.log(f"character {name!r}: {type(e).__name__} {e}")
            got = []
        M.log(f"character {name!r} ({t}): {len(got)} pictures")
        return (t, name), got

    with ThreadPoolExecutor(4) as ex:                                 # four at a time
        pics = dict(ex.map(one, list(hints.items())))
    return pics


def fill(plan, pics=None):
    """A mix of three things, in about equal shares: Yuki's own drawn animation, animated text, and film scenes (or your own clips).
    A film you name in the script always shows. No kind comes twice in a row unless the script asks for it."""
    from . import motion_text as MT
    shots = [sh for sc in plan["scenes"] if sc.get("style") == "collage" for sh in sc["shots"]]

    def film(sh):
        r = sh.get("ref")
        if sh.get("kind") != "ref" or not r:
            return None
        return r if r.get("clip") or (r.get("kind") == "stills" and r.get("paths")) else None

    cur = next((film(s) for s in shots if film(s)), None)           # beats before the first film borrow the first film
    count = dict(anim=0, film=0, text=0)
    films = {r["title"]: r for r in (film(s) for s in shots) if r}
    pics = pics or {}
    used, prev, shown = {}, None, 0
    for sh in shots:
        own = film(sh)
        if own:
            cur = own
        card, pick = None, None
        who = sh.get("who")
        mine = None                                                 # what this beat may show on screen
        if who:
            base = films.get(who[0])
            mine = {**base, "paths": pics[who], "kind": "stills", "clip": None} if base and pics.get(who) else None
        else:
            mine = cur
        kind = sh.get("kind")
        named = kind == "ref" and sh.get("ref") and sh["ref"].get("source") != "llm"
        if named:
            pick = "film"
        elif kind in ("stat", "text"):                               # number cards and title words are already text animation
            pick = "text"
        elif kind == "icons":
            pick = "anim"
        else:
            if MT.motion_on():
                card = sh.get("mt") if kind == "kinetic" else (MT.plan(sh["text"]) or MT.plan(sh["text"], forced="words"))
            can = [c for c, ok in (("anim", True), ("film", mine is not None), ("text", card is not None)) if ok and c != prev]
            pick = min(can or ["anim"], key=lambda c: count[c])                  # whichever is furthest behind
        count[pick] += 1
        prev = pick

        if pick == "film":
            if named and not own:                                    # a portrait or a painting you named: leave it as it is
                continue
            src = mine if who else cur
            if src is not None and who and used.get((src["title"], who[1]), 0) >= 3 * len(src["paths"]):
                src = None                                           # we only have one or two of them: do not repeat them for ever
            if src is None:                                          # about a character we have no picture of: draw it, never show someone else
                count["film"] -= 1; count["anim"] += 1; prev = "anim"
                sh.update(kind="media", ref=None, mt=None, layout="full", treat="frame")
                continue
            k = (src["title"], who[1] if who else None)
            i = used.get(k, 0)
            used[k] = i + 1
            if src.get("clip"):                                      # your own footage: carry on through it
                ref = {**src, "clip": dict(src["clip"], start=src["clip"].get("start", 0) + 4 * i)}
            else:
                ref = {**src, "paths": [src["paths"][i % len(src["paths"])]]}
            if who:
                ref["title"] = f"{who[1]}  ·  {src['title']}"
                ref["tag"] = ""
            shown += 1
            sh.update(ref=ref, kind="ref", layout="fullbleed" if shown % 3 == 0 else "full", treat="frame", enter="fade")
        elif pick == "text" and card is not None:
            sh.update(kind="kinetic", mt=card, ref=None, layout="mid" if count["text"] % 2 else "full", enter="pop")
        elif pick == "anim" and kind != "icons":
            layout = sh.get("layout")
            if kind != "media":
                layout = "mid" if count["anim"] % 3 == 0 else "full"
            sh.update(kind="media", ref=None, mt=None, layout=layout, treat=("frame", "color", "blob")[count["anim"] % 3])
    M.log(f"mix: {count['anim']} drawn animation, {count['text']} animated text, {count['film']} film beats ({len({k[0] for k in used})} titles)")
    return plan


def detect(txt, get=lambda k: None, hint_refs=None):
    """-> dict(type=movie|tv|person|art|photo|clip, query, year, source) or None.  `get(key)` reads the beat's cues."""
    def mk(typ, q, year=None, **kw):
        q = _clean_title(q) if typ != "clip" else q
        return dict(type=typ, query=q, year=year, source=kw.pop("source", "words"), **kw) if q else None

    # cues first: the writer knows best
    cl = get("clip")
    if cl:
        m = re.match(r"\s*(?:file:)?\s*([^@]+?)\s*(?:@\s*([\d.]+))?\s*$", cl)
        if m:
            return dict(type="clip", query=m.group(1).strip(), file=m.group(1).strip(), start=float(m.group(2) or 0), year=None, source="cue")
    for key, typ in (("movie", "movie"), ("film", "movie"), ("series", "tv"), ("anime", "tv"), ("tv", "tv"), ("person", "person"), ("photo", "photo"),
                     ("painting", "art"), ("art", "art"), ("artwork", "art"), ("ref", "auto")):
        v = get(key)
        if v:
            year = None
            m = re.search(r"[|(,]\s*(\d{4})\)?\s*$", v)
            if m:
                year = int(m.group(1)); v = v[:m.start()].strip()
            return mk(typ, v, year, source="cue")
    for r in (hint_refs or []):                                                  # the optional LLM art director
        if isinstance(r, dict) and r.get("query"):
            d = mk(r.get("type") if r.get("type") in ("movie", "tv", "person", "art", "photo") else "photo", r["query"], r.get("year"), source="llm")
            if d:
                d.update({k: r[k] for k in ("subject", "wiki") if r.get(k)})
                return d
    # then the words themselves
    for rx in (rf'(?:the\s+)?{FILM_WORD}\s+(?:called\s+|titled\s+|named\s+)?["“]([^"”]{{2,50}})["”]',
               rf'["“]([^"”]{{2,50}})["”]\s*\(?(\d{{4}})?\)?\s*{FILM_WORD}\b'):
        m = re.search(rx, txt)
        if m:
            kind = "tv" if re.search(r"(?i)series|show|sitcom|anime|miniseries|episode", txt[max(0, m.start() - 2):m.end() + 12]) else "movie"
            d = mk(kind, m.group(1), int(m.group(2)) if m.lastindex and m.lastindex > 1 and m.group(2) else None)
            if d:
                return d
    for rx in (rf"(?i:the\s+)?(?:{FILM_WORD})\s+(?:called\s+|titled\s+|named\s+)?({TITLE})",
               rf"\b(?i:scene|ending|moment|twist|plot|line|character|characters|finale)\s+(?i:in|from|of)\s+(?:(?i:the\s+)?(?:{FILM_WORD})\s+)?({TITLE})",
               rf"({TITLE})\s*\((\d{{4}})\)"):
        m = re.search(rx, txt)
        if m and (m.group(1) and m.group(1)[0].isupper() or m.group(1)[:1].isdigit()):
            title = m.group(1)
            if NOT_NAMES.match(title) and len(title.split()) == 1:
                continue
            kind = "tv" if re.search(r"(?i)\b(series|show|sitcom|anime|miniseries|episode|season)\b", txt) else "movie"
            d = mk(kind, title, int(m.group(2)) if m.lastindex and m.lastindex > 1 and m.group(2) else None)
            if d:
                return d
    for rx in (rf"{JOB}\s+({NAME})", rf"(?i:according to|studies? by|experiment by|researcher|work of)\s+({NAME})"):
        m = re.search(rx, txt)
        if m and not NOT_NAMES.match(m.group(1)):
            d = mk("person", m.group(1))
            if d:
                return d
    m = re.search(rf'(?i:painting|painted|artwork|sculpture|mural)\s+(?:(?i:called|titled|named)\s+)?["“]?({TITLE})["”]?', txt)
    if m and m.group(1)[:1].isupper():
        d = mk("art", m.group(1))
        if d:
            return d
    # a title named the way people actually talk, not "the movie X": "Zuko from Avatar: The Last Airbender", "in Star Wars",
    # "John Carpenter's The Thing" (keep only the part after 's), "that's where Whiplash comes in", "talk about The Incredibles"
    for rx in (rf"'s\s+({TITLE})(?=[\s,.!?:;]|$)",
               rf"\bfrom\s+({TITLE})(?=[\s,.!?:;]|$)",
               rf"\bin\s+({TITLE})(?=[\s,.!?:;]|$)",
               rf"(?i:talk(?:ing)? about|think of|turn to|consider|explore|take)\s+({TITLE})\b",
               rf"({TITLE})\s+comes?\s+in\b"):
        m = re.search(rx, txt)
        if m:
            title = m.group(1)
            if (NOT_NAMES.match(title) and len(title.split()) == 1) or title.lower() in BAD_TITLES or len(title.split()) > 8:
                continue
            kind = "tv" if re.search(r"(?i)\b(series|show|sitcom|anime|miniseries|episode|season|cartoon)\b", txt) else "movie"
            d = mk(kind, title)
            if d:
                return d
    return None


# ------------------------------------------------------------------ 2. the web databases
def _json(url, headers=None, timeout=25):
    data, _ = M._get(url, timeout=timeout, tries=2, headers=headers)
    return json.loads(data.decode("utf-8", "replace"))


def _norm(s):
    return re.sub(r"[^a-z0-9 ]", "", s.lower().replace("&", "and").replace("’", "'")).replace("'", "")


def _sim(a, b):
    ta = set(_norm(a).split()) - {"the", "a", "an"}
    tb = set(_norm(b).split()) - {"the", "a", "an"}
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(len(ta), len(tb))


def _tmdb_get(path, **params):
    key = (os.environ.get("TMDB_API_KEY") or "").strip()
    tok = (os.environ.get("TMDB_READ_TOKEN") or "").strip()
    headers = {}
    if tok or key.startswith("eyJ"):                                   # the long "API Read Access Token" works as well as the short key
        headers["Authorization"] = "Bearer " + (tok or key)
    elif key:
        params["api_key"] = key
    else:
        raise LookupError("no TMDB key")
    q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    return _json(f"{TMDB_API}{path}?{q}", headers)


def tmdb_find(ref):
    """-> dict(kind, id, title, year, popularity) best match for a movie / series / person, or None."""
    typ, q, year = ref["type"], ref["query"], ref.get("year")
    ep = {"movie": "/search/movie", "tv": "/search/tv", "person": "/search/person"}.get(typ, "/search/multi")
    res = _tmdb_get(ep, query=q, include_adult="false", language="en-US", year=year if typ == "movie" and year else None).get("results", [])
    best, bs = None, 0.0
    for r in res[:10]:
        mt = r.get("media_type") or {"movie": "movie", "tv": "tv", "person": "person"}.get(typ)
        if mt not in ("movie", "tv", "person"):
            continue
        if typ in ("movie", "tv") and mt == "person":
            continue
        title = r.get("title") or r.get("name") or ""
        sc = _sim(q, title)
        if sc < 0.66:
            continue
        sc += min(0.3, (r.get("popularity") or 0) / 400.0)
        if sc > bs:
            best, bs = dict(kind=mt, id=r["id"], title=title, year=int((r.get("release_date") or r.get("first_air_date") or "0000")[:4] or 0) or None,
                            popularity=r.get("popularity") or 0), sc
    return best


def _download(url, path, min_w=500):
    data, _ = M._get(url, timeout=40, tries=2)
    im = M._as_image(data, min_w)
    im.save(path, quality=90)
    return im


def tmdb_pictures(hit, cache, n=4):
    """Scenes of a film / series (text-free backdrops) or the portrait of a person -> [paths]."""
    out = []
    if hit["kind"] in ("movie", "tv"):
        imgs = _tmdb_get(f"/{hit['kind']}/{hit['id']}/images", include_image_language="null,en")
        bd = [b for b in imgs.get("backdrops", []) if (b.get("width") or 0) >= 1200 and not b.get("iso_639_1")] or [b for b in imgs.get("backdrops", []) if (b.get("width") or 0) >= 1200]
        bd.sort(key=lambda b: (-(b.get("vote_average") or 0), -(b.get("width") or 0)))
        pick = bd[:max(n * 2, n)]
        step = max(1, len(pick) // n)
        for b in pick[::step][:n]:
            p = cache / f"tmdb-{hit['kind']}-{hit['id']}-{b['file_path'].strip('/').split('.')[0]}.jpg"
            if not p.exists():
                try:
                    _download(TMDB_IMG + "w1280" + b["file_path"], p, 900)
                except Exception as e:
                    M.log(f"tmdb picture failed: {type(e).__name__}")
                    continue
            out.append(str(p))
        if not out:                                                      # no scenes: the poster is better than nothing
            det = _tmdb_get(f"/{hit['kind']}/{hit['id']}", language="en-US")
            if det.get("poster_path"):
                p = cache / f"tmdb-{hit['kind']}-{hit['id']}-poster.jpg"
                if not p.exists():
                    _download(TMDB_IMG + "w780" + det["poster_path"], p, 300)
                out.append(str(p))
    else:
        imgs = _tmdb_get(f"/person/{hit['id']}/images")
        pr = sorted(imgs.get("profiles", []), key=lambda b: -(b.get("vote_average") or 0))[:1]
        for b in pr:
            p = cache / f"tmdb-person-{hit['id']}.jpg"
            if not p.exists():
                _download(TMDB_IMG + "w780" + b["file_path"], p, 300)
            out.append(str(p))
    return out


def _licensed_file(title, host="commons.wikimedia.org"):
    """Licence + author of a File: page, or None when it is not freely licensed."""
    q = urllib.parse.quote(title)
    j = _json(f"https://{host}/w/api.php?action=query&format=json&titles={q}&prop=imageinfo&iiprop=extmetadata|url|size&iiurlwidth=1280")
    for p in (j.get("query", {}).get("pages", {}) or {}).values():
        ii = (p.get("imageinfo") or [{}])[0]
        meta = ii.get("extmetadata", {})
        lic = (meta.get("LicenseShortName") or {}).get("value", "")
        if not M._licence_ok(lic):
            return None
        art = re.sub(r"<[^>]+>", "", (meta.get("Artist") or {}).get("value", "")).strip() or "unknown author"
        return dict(url=ii.get("thumburl") or ii.get("url"), credit=f"{title.replace('File:', '')} - {art[:60]} - {lic} - Wikimedia Commons", width=ii.get("width", 0))
    return None


def wiki_lookup(query, want="any"):
    """Wikipedia article for `query` -> dict(title, description, extract, image(file name or None), image_url, free(bool))  or None."""
    q = urllib.parse.quote(query)
    j = _json("https://en.wikipedia.org/w/api.php?action=query&format=json&generator=search&gsrlimit=5&gsrnamespace=0"
              f"&gsrsearch={q}&prop=pageimages|description|extracts&piprop=thumbnail|name&pithumbsize=1280&exintro=1&explaintext=1&exchars=260&exlimit=5")
    pages = sorted((j.get("query", {}).get("pages", {}) or {}).values(), key=lambda p: p.get("index", 99))
    for p in pages:
        title = p.get("title", "")
        desc = (p.get("description") or "") + " " + (p.get("extract") or "")
        if _sim(query, re.sub(r"\s*\(.*?\)", "", title)) < 0.6:
            continue
        if want == "person" and not re.search(r"\b(born|died|\d{4}\s*[–-]|american|british|french|german|italian|japanese|russian|psycholog|philosoph|scientist|physicist|author|writer|poet|artist|painter|actor|actress|director|economist|inventor|mathematician)", desc, re.I):
            continue
        if want == "film" and not re.search(r"\b(film|movie|series|television|sitcom|anime|miniseries|show)\b", desc, re.I):
            continue
        return dict(title=title, description=p.get("description") or "", extract=p.get("extract") or "", image=(p.get("pageimage") or None),
                    image_url=(p.get("thumbnail") or {}).get("source"))
    return None


def commons_pictures(query, n=1, min_w=700):
    """Freely licensed pictures from Wikimedia Commons whose title shares words with the query -> [(url, credit)]."""
    q = urllib.parse.quote(query)
    j = _json("https://commons.wikimedia.org/w/api.php?action=query&format=json&generator=search&gsrnamespace=6&gsrlimit=12"
              f"&gsrsearch={q}%20filetype:bitmap&prop=imageinfo&iiprop=url|extmetadata|size|mime&iiurlwidth=1280")
    pages = sorted((j.get("query", {}).get("pages", {}) or {}).values(), key=lambda p: p.get("index", 99))
    out = []
    qw = set(M.words_of(query))
    for p in pages:
        ii = (p.get("imageinfo") or [{}])[0]
        meta = ii.get("extmetadata", {})
        lic = (meta.get("LicenseShortName") or {}).get("value", "")
        title = p.get("title", "")
        if ii.get("mime") not in ("image/jpeg", "image/png") or ii.get("width", 0) < min_w or not M._licence_ok(lic) or M.BAD_WORDS.search(title):
            continue
        if qw and not (qw & set(M.words_of(re.sub(r"[-_.]+", " ", title)))):
            continue
        art = re.sub(r"<[^>]+>", "", (meta.get("Artist") or {}).get("value", "")).strip() or "unknown author"
        out.append((ii.get("thumburl") or ii.get("url"), f"{title.replace('File:', '')} - {art[:60]} - {lic} - Wikimedia Commons"))
        if len(out) >= n:
            break
    return out


# ------------------------------------------------------------------ 3. one reference -> files
def local_clip(ref, local_dir):
    """A clip of the writer's own in media/clips/ (named in a cue, or sharing words with the title) -> path or None."""
    d = Path(local_dir) / "clips"
    if not d.is_dir():
        return None
    files = [p for p in sorted(d.iterdir()) if p.suffix.lower() in VIDEO_EXT]
    want = (ref.get("file") or "").lower()
    for p in files:
        if want and p.name.lower() == want:
            return p
    if ref.get("type") == "clip" and want:
        for p in files:
            if want in p.name.lower():
                return p
    if ref["type"] in ("movie", "tv", "person", "art", "photo"):
        q = set(M.words_of(ref["query"]))
        best, bs = None, 0
        for p in files:
            sc = len(q & set(M.words_of(re.sub(r"[-_.]+", " ", p.stem))))
            if sc > bs:
                best, bs = p, sc
        if best is not None and bs >= max(1, min(2, len(q))):
            return best
    return None


def fetch(ref, cache_dir, local_dir):
    """-> dict(kind=stills|photo|clip, paths, title, tag, credit, clip=dict(path, start)) or None."""
    cache = Path(cache_dir); cache.mkdir(parents=True, exist_ok=True)
    key = hashlib.md5(f"ref2{'f' if fill_on() else ''}|{ref['type']}|{ref['query']}|{ref.get('year')}".encode()).hexdigest()[:16]
    meta = cache / f"ref-{key}.json"
    c = local_clip(ref, local_dir)
    if c is not None:                                                 # your own footage always wins
        title = ref["query"] if ref["type"] != "clip" else re.sub(r"[-_]+", " ", c.stem).title()
        return dict(kind="clip", paths=[], title=title, tag=ref.get("year") and str(ref["year"]) or "", credit="", clip=dict(path=str(c), start=float(ref.get("start") or 0)))
    if ref["type"] == "clip":
        M.log(f"clip {ref['query']!r} not found in media/clips/")
        return None
    if meta.exists():
        try:
            d = json.loads(meta.read_text())
            if all(Path(p).exists() for p in d["paths"]) and d["paths"]:
                return d
        except Exception:
            pass
    d = None
    for step in (_via_tmdb, _via_wikipedia, _via_commons):
        try:
            d = step(ref, cache)
        except LookupError:
            d = None
        except Exception as e:
            M.log(f"{step.__name__} failed for {ref['query']!r}: {type(e).__name__} {e}")
            d = None
        if d and d["paths"]:
            break
    if d and d["paths"]:
        try:
            meta.write_text(json.dumps(d))
        except Exception:
            pass
        return d
    return None


def _via_tmdb(ref, cache):
    if ref["type"] not in ("movie", "tv", "person", "auto"):
        raise LookupError("not for tmdb")
    hit = tmdb_find(ref)
    if not hit:
        raise LookupError("no match")
    paths = tmdb_pictures(hit, cache, (16 if fill_on() else 4) if hit["kind"] != "person" else 1)
    if not paths:
        raise LookupError("no pictures")
    tag = str(hit["year"]) if hit.get("year") and hit["kind"] != "person" else ""
    return dict(kind="photo" if hit["kind"] == "person" else "stills", paths=paths, title=hit["title"], tag=tag, credit=TMDB_NOTICE, notice="tmdb", clip=None, rtype=hit["kind"])


def _via_wikipedia(ref, cache):
    if ref["type"] not in ("movie", "tv", "person", "auto"):
        raise LookupError("not for wikipedia")
    want = "person" if ref["type"] == "person" else "film"
    q = ref["query"] + (" film" if ref["type"] == "movie" else " tv series" if ref["type"] == "tv" else "")
    info = wiki_lookup(q, want) or wiki_lookup(ref["query"], want)
    if not info or not info["image_url"]:
        raise LookupError("no article picture")
    credit = ""
    if want == "person":                                                # people: free licences only
        lf = _licensed_file("File:" + info["image"].replace("_", " "), "en.wikipedia.org") if info.get("image") else None
        if not lf:
            raise LookupError("portrait not freely licensed")
        url, credit = lf["url"], lf["credit"]
    else:                                                               # a film's picture is its poster / a still, used as a reference: credit it
        url, credit = info["image_url"], f"{info['title']} - picture via Wikipedia (rights belong to the film's owners)"
    p = cache / f"wiki-{hashlib.md5(url.encode()).hexdigest()[:12]}.jpg"
    if not p.exists():
        _download(url, p, 300)
    ytag = re.search(r"\b(1[89]\d\d|20\d\d)\b", info["description"] + " " + info["extract"][:120])
    return dict(kind="photo", paths=[str(p)], title=re.sub(r"\s*\(.*?\)$", "", info["title"]), tag=ytag.group(1) if (ytag and want == "film") else "", credit=credit, clip=None,
                rtype=ref["type"])


def _via_commons(ref, cache):
    if ref["type"] not in ("art", "photo", "person", "auto"):
        raise LookupError("not for commons")
    hits = commons_pictures(ref["query"], 1 if ref["type"] != "photo" else 2)
    if not hits:
        raise LookupError("no match")
    paths, credits = [], []
    for url, credit in hits:
        p = cache / f"commons-{hashlib.md5(url.encode()).hexdigest()[:12]}.jpg"
        if not p.exists():
            try:
                _download(url, p, 500)
            except Exception:
                continue
        paths.append(str(p)); credits.append(credit)
    if not paths:
        raise LookupError("download failed")
    return dict(kind="photo" if len(paths) == 1 else "stills", paths=paths, title=ref["query"], tag="", credit="; ".join(credits), clip=None, rtype=ref["type"])


# ------------------------------------------------------------------ 4. the whole plan
def prefetch(plan, cache_dir=".work/refs", local_dir="media", budget=None):
    """Fetch every reference shot's pictures before rendering.  A shot whose reference cannot be found goes back to being a normal drawn picture."""
    import time
    budget = budget or (900.0 if fill_on() else 240.0)
    t0 = time.time()
    credits, got, total = [], 0, 0
    seen = {}
    for sc in plan["scenes"]:
        for sh in sc["shots"]:
            ref = sh.get("ref")
            if not ref or sh.get("kind") != "ref":
                continue
            total += 1
            k = (ref["type"], ref["query"], ref.get("year"), ref.get("file"))
            if k in seen:
                res = seen[k]
            elif time.time() - t0 > budget:
                res = None
            else:
                try:
                    res = fetch(ref, cache_dir, local_dir)
                except Exception as e:
                    M.log(f"reference {ref['query']!r}: {type(e).__name__} {e}")
                    res = None
                seen[k] = res
            if res:
                sh["ref"] = {**ref, **res}
                got += 1
                if res.get("credit"):
                    credits.append(res["credit"])
                if res.get("notice") == "tmdb":
                    credits.append(TMDB_NOTICE)
                M.log(f"reference {ref['query']!r} -> {res['kind']} ({len(res['paths'])} pictures)")
            else:
                sh["kind"] = "media"                                       # fall back: the lab draws the beat as usual
                sh["ref"] = None
                M.log(f"reference {ref['query']!r}: nothing found - drawn instead")
    if total:
        M.log(f"{got}/{total} references found")
    plan["credits"] = sorted(set(plan.get("credits", []) + credits))
    if fill_on():
        try:
            fill(plan, characters(plan, cache_dir, time.time() + 1200))
        except Exception as e:
            import traceback
            M.log(f"mix skipped ({type(e).__name__}: {e}); the pictures found so far stay as they are")
            traceback.print_exc()
    return plan


def prepare_clips(plan, tmp, size_for=None):
    """After the timeline is known: cut each clip shot to the beat's length and dump its frames (24 fps JPEGs) so render workers can read any frame."""
    from . import fmt as FM
    n = 0
    for sc in plan["scenes"]:
        for sh in sc["shots"]:
            ref = sh.get("ref")
            if sh.get("kind") != "ref" or not ref or not ref.get("clip"):
                continue
            dur = max(0.5, sh["t1"] - sh["t0"])
            c = ref["clip"]
            d = Path(tmp) / "clips" / hashlib.md5(f"{c['path']}|{c['start']}|{dur:.2f}".encode()).hexdigest()[:12]
            if not (d / "00001.jpg").exists():
                d.mkdir(parents=True, exist_ok=True)
                w = 1280 if not FM.is_short() else 720
                try:
                    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(c["start"]), "-i", c["path"], "-t", f"{dur:.2f}", "-an", "-r", "24",
                                    "-vf", f"scale={w}:-2", "-q:v", "4", str(d / "%05d.jpg")], check=True, timeout=300)
                except Exception as e:
                    M.log(f"clip {c['path']}: {type(e).__name__} - drawn instead")
                    shutil.rmtree(d, ignore_errors=True)
                    sh["kind"] = "media"; sh["ref"] = None
                    continue
            frames = sorted(d.glob("*.jpg"))
            if not frames:
                sh["kind"] = "media"; sh["ref"] = None
                continue
            c["dir"] = str(d); c["n"] = len(frames); c["fps"] = 24
            n += 1
    if n:
        M.log(f"{n} clip(s) cut")
