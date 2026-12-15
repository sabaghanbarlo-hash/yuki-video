#!/usr/bin/env python3
"""Upload a rendered video to YouTube with the official YouTube Data API (resumable upload).

    python publish_youtube.py output/video.mp4 stories/script.txt

Env (repository secrets): YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN
Optional: PRIVACY (private|unlisted|public, default private), RESULT_JSON (where to write {"id","url"}).
"""
import json, os, re, sys, time, urllib.error, urllib.parse, urllib.request

mp4, script = sys.argv[1], sys.argv[2]
PRIVACY = "private"  # hard-wired: every upload is private, whatever PRIVACY/privacy input says
IS_SHORT = os.environ.get("FORMAT", "long").strip().lower() == "short"
need = [k for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN") if not os.environ.get(k)]
if need:
    sys.exit("Missing repository secret(s): " + ", ".join(need))


def post_form(url, data):
    for attempt in range(7):                                   # Google sometimes answers 5xx for a moment: wait and ask again
        r = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(), method="POST")
        try:
            return json.load(urllib.request.urlopen(r, timeout=60))
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors='replace')[:300]
            if e.code >= 500 or e.code == 429:
                print(f"Google answered {e.code} ({body.strip()[:80]}), trying again in {15 * (attempt + 1)} s ...", flush=True)
                time.sleep(15 * (attempt + 1))
                continue
            sys.exit(f"Google refused the login ({e.code}): {body}\n"
                     "If it says invalid_grant, the refresh token expired or was revoked: make a new one (see README).")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            print(f"Network problem ({e}), trying again ...", flush=True)
            time.sleep(15 * (attempt + 1))
    sys.exit("Google did not answer after several tries (their side). Run the upload again in a few minutes.")


tok = post_form("https://oauth2.googleapis.com/token",
                {"client_id": os.environ["YT_CLIENT_ID"], "client_secret": os.environ["YT_CLIENT_SECRET"],
                 "refresh_token": os.environ["YT_REFRESH_TOKEN"], "grant_type": "refresh_token"})
AUTH = {"Authorization": "Bearer " + tok["access_token"]}

# ---------------------------------------------------------------- metadata
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lab.script import parse
from lab import knowledge as K
_text = open(script, encoding="utf-8").read()
title, _scenes = parse(_text)
first = _scenes[0].sentences[0].text if _scenes and _scenes[0].sentences else ""
topic = K.topic_of(_text) or "psychology"
def _hook_title(t, n=90):                                       # no "# Title" line: use the opening sentence, not the file name
    t = re.sub(r"\s+", " ", t or "").strip().rstrip(".!")
    if len(t) > n:
        t = t[:n].rsplit(" ", 1)[0].rstrip(",;:- ") + "..."
    return t
title = (title or _hook_title(first) or os.path.splitext(os.path.basename(script))[0].replace("-", " ").title())[:100]
side = os.path.splitext(script)[0] + ".desc"
if os.path.exists(side) and open(side, encoding="utf-8").read().strip():
    desc = open(side, encoding="utf-8").read().strip()
else:
    desc = ((first or "")[:220].rstrip() + "\n\n" if first else "") + \
        "Yuki's Mind Lab: psychology, philosophy and science explained simply, for the overthinkers.\n\n#psychology #philosophy #selfimprovement"
TAGS = {"space": "space", "earth": "earth science", "ocean": "ocean", "weather": "weather", "volcano": "volcano", "ice": "ice", "desert": "desert", "nature": "nature",
        "body": "human body", "brain": "brain", "micro": "biology", "physics": "physics", "tech": "technology", "city": "cities", "history": "history", "disaster": "disasters"}
def _stamp(sec):
    sec = int(sec)
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _chapter_label(sc):
    """The scene's heading, or (if it has none) the start of what is said in it, cut to a short readable label."""
    t = re.sub(r"\s+", " ", sc.get("heading") or "").strip()
    if not t:
        t = re.split(r"(?<=[.!?])\s", re.sub(r"\s+", " ", sc.get("text") or "").strip())[0]
    t = t.strip(" .,;:-")
    if len(t) > 60:
        t = t[:60].rsplit(" ", 1)[0].rstrip(",;:- ") + "..."
    return (t[:1].upper() + t[1:]) if t else ""


def _chapters(mp4_path):
    """YouTube chapters ('0:00 Intro' ...) from the plan.json the renderer writes next to the video.
    YouTube only turns them into chapters if the first is 0:00, there are at least 3, and each lasts 10 s or more."""
    try:
        plan = json.load(open(os.path.splitext(mp4_path)[0] + ".plan.json", encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    out = []
    for sc in plan.get("scenes", []):
        if sc.get("kind") in ("title", "outro"):                  # the title card (first seconds) and the outro stay inside the neighbouring chapter
            continue
        label = _chapter_label(sc)
        if not label:
            continue
        t0 = 0 if not out else float(sc.get("t0", 0))
        if out and t0 - out[-1][0] < 10:                          # too short to be its own chapter: leave it inside the previous one
            continue
        out.append((t0, label))
    if len(out) >= 2 and float(plan["scenes"][-1].get("t1", 0)) - out[-1][0] < 10:   # a last chapter under 10 s breaks the rule too
        out.pop()
    if len(out) < 3:
        return ""
    return "Chapters:\n" + "\n".join(f"{_stamp(t)} {label}" for t, label in out)


if not IS_SHORT:                                                # long videos get timestamps in the description (chapters)
    _ch = _chapters(mp4)
    if _ch:
        desc = desc.rstrip() + "\n\n" + _ch
        print("Chapters added to the description:\n" + _ch, flush=True)

_cred = os.path.splitext(mp4)[0] + ".credits.txt"
if _cred and os.path.exists(_cred):
    desc = desc + "\n\n" + open(_cred, encoding="utf-8").read().strip()
if IS_SHORT:                                                    # a short vertical video that says #Shorts is filed under Shorts
    title = (title[:90].rstrip() + " #Shorts")[:100]
    if "#shorts" not in desc.lower():
        desc = desc.rstrip() + " #Shorts"
# Optional scheduled publishing: PUBLISH_AT (RFC 3339, e.g. 2026-12-18T13:00:00Z). The video stays private until then.
_pa = None
_PA_RAW = os.environ.get("PUBLISH_AT", "").strip()
if _PA_RAW:
    import datetime as _dt
    try:
        _t = _dt.datetime.fromisoformat(_PA_RAW.replace("Z", "+00:00"))
        if _t.tzinfo is None:
            _t = _t.replace(tzinfo=_dt.timezone.utc)
        if _t > _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(minutes=10):
            _pa = _t.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        else:
            print("PUBLISH_AT is already in the past: the video stays private, publish it by hand.", flush=True)
    except ValueError:
        print("PUBLISH_AT not understood (" + _PA_RAW + "): the video stays private.", flush=True)
meta = {"snippet": {"title": title, "description": desc[:4900], "categoryId": "27",
                    "tags": list(dict.fromkeys(["psychology", "philosophy", "science", "self improvement", "mental health", "explained", "animation",
                                                TAGS.get(topic, "psychology"), "Yuki's Mind Lab"] + (["shorts", "youtube shorts"] if IS_SHORT else [])))},
        "status": {"privacyStatus": PRIVACY, "selfDeclaredMadeForKids": False}}
if _pa:
    meta["status"]["publishAt"] = _pa
size = os.path.getsize(mp4)
print(f"Title: {title}\nPrivacy: {PRIVACY}" + (f" (scheduled for {_pa})" if _pa else "") + f"\nFile: {mp4} ({size / 1e6:.1f} MB)", flush=True)

# ---------------------------------------------------------------- resumable upload
r = urllib.request.Request(
    "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
    data=json.dumps(meta).encode(), method="POST",
    headers={**AUTH, "Content-Type": "application/json; charset=UTF-8",
             "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)})
try:
    loc = urllib.request.urlopen(r, timeout=60).headers["Location"]
except urllib.error.HTTPError as e:
    sys.exit(f"YouTube refused to start the upload ({e.code}): {e.read().decode(errors='replace')[:400]}")
print("Upload session opened. Sending video...", flush=True)

vid, body = None, {}
for attempt in range(4):
    try:
        put = urllib.request.Request(loc, method="PUT", data=open(mp4, "rb"),
                                     headers={"Content-Type": "video/mp4", "Content-Length": str(size)})
        body = json.load(urllib.request.urlopen(put, timeout=3600))
        vid = body.get("id")
        break
    except urllib.error.HTTPError as e:
        print("YouTube said:", e.code, e.read().decode(errors="replace")[:300], flush=True)
        if e.code < 500:
            break
    except Exception as e:
        print("upload attempt failed:", e, flush=True)
    time.sleep(10 * (attempt + 1))
if not vid:
    sys.exit("The upload did not go through. The video is still in this run's artifacts.")

# ---------------------------------------------------------------- confirm
# The upload answer itself says what YouTube stored. (The upload-only permission cannot look videos up
# afterwards, so a lookup is only a bonus and its errors are ignored.)
st = body.get("status", {})
state = st.get("uploadStatus") or "uploaded"
priv = st.get("privacyStatus") or PRIVACY
if state in ("failed", "rejected", "deleted"):
    sys.exit(f"YouTube rejected the video (state: {state}, reason: {st.get('rejectionReason') or st.get('failureReason')}).")
class _Items(list):
    pass
items = [{"status": {"uploadStatus": state, "privacyStatus": priv}}]
url = f"https://youtu.be/{vid}"
print("PUBLISHED:", url, f"({state}, {items[0]['status'].get('privacyStatus')})")

# ---------------------------------------------------------------- thumbnail (best effort)
thumb = os.environ.get("THUMBNAIL") or (sys.argv[3] if len(sys.argv) > 3 else None)
thumb_state = "none"
if thumb and os.path.exists(thumb):
    ctype = "image/png" if thumb.lower().endswith(".png") else "image/jpeg"
    for attempt in range(3):
        try:
            tr = urllib.request.Request(
                f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={vid}&uploadType=media",
                data=open(thumb, "rb").read(), method="POST", headers={**AUTH, "Content-Type": ctype})
            urllib.request.urlopen(tr, timeout=120).read()
            thumb_state = "set"; print("Thumbnail set.", flush=True); break
        except urllib.error.HTTPError as e:
            thumb_state = f"failed {e.code}"
            print("Thumbnail not set:", e.code, e.read().decode(errors="replace")[:300], flush=True)
            if e.code < 500: break
        except Exception as e:
            thumb_state = f"failed {e}"; print("Thumbnail error:", e, flush=True)
        time.sleep(5)
out = os.environ.get("RESULT_JSON")
if out:
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    json.dump({"id": vid, "url": url, "title": title, "privacy": items[0]["status"].get("privacyStatus", PRIVACY), "thumbnail": thumb_state}, open(out, "w"))
