"""Quick check, no voice and no rendering: which character each part of a script is about and which pictures were chosen."""
import collections, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lab import pipeline as P


class A:
    media = "drawn"


plan = P.build_plan(Path(sys.argv[1]).read_text(encoding="utf-8"), seed=0, force_style="collage")
P.prepare_media(plan, A(), Path(".work/check"), "check.mp4")
shots = [s for sc in plan["scenes"] for s in sc["shots"]]
print("kinds", dict(collections.Counter(s["kind"] for s in shots)))
for (title, n) in collections.Counter(s["ref"]["title"] for s in shots if s["kind"] == "ref").items():
    print("on screen:", title, n)
