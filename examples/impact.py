"""Run from a trusted checkout with python examples/impact.py. No install required."""
from collections import Counter
from itertools import product
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from warpbeam import report, report_demo as demo
from warpbeam.lab_demo import _publish
from warpbeam.store import SourceStore


def evaluate():
    groups = [dict(id="c" + str(mask), requires=[i for i in range(3) if mask & (1 << i)])
              for mask in range(1, 8)]
    counts = Counter()
    scores = {name: dict(missed=0, unnecessary=0) for name in ("whole_report", "content", "audit_report")}
    states = {}
    for state in product("012", repeat=3):  # original, withdrawn, restored
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            grant = demo.setup(home)
            items = demo.anchors(home)
            for doc, action in zip(demo.NOTES, state):
                if action != "0":
                    demo.withdraw(home, doc)
                if action == "2":
                    _publish(home, doc, demo.NOTES[doc])
            current = SourceStore(home).search("Canopy", domain="lab")["results"]
            same = {hit["doc_id"] for hit in current if hit["snippet"] == demo.NOTES[hit["doc_id"]]}
            changed = {i for i, action in enumerate(state) if action != "0"}
            result = report.check(home, grant["token"], dict(items=items, claims=groups))
            review = {r["id"] for r in result["review"]}
            for row in groups:
                expected = bool(changed.intersection(row["requires"]))
                counts["stale" if expected else "valid"] += 1
                checks = dict(whole_report=bool(changed),
                              content=any(list(demo.NOTES)[i] not in same for i in row["requires"]),
                              audit_report=row["id"] in review)
                for name, flagged in checks.items():
                    if flagged != expected:
                        scores[name]["missed" if expected else "unnecessary"] += 1
            view = report.check(home, grant["token"], dict(items=items, claims=demo.CLAIMS))
            states["".join(state)] = [r["id"] for r in view["review"]]
    return dict(synthetic=True, scenarios=len(states), counts=counts, scores=scores), states


if __name__ == "__main__":
    result, states = evaluate()
    print(json.dumps(result, indent=2))
    if any(result["scores"]["audit_report"].values()):
        raise SystemExit("unexpected impact result")
    if sys.argv[1:] == ["--check-page"]:
        page = (Path(__file__).resolve().parents[1] / "docs/playground.html").read_text("utf-8")
        if json.dumps(states, separators=(",", ":")) != page.split("const results = ")[1].split(";")[0]:
            raise SystemExit("replay differs from the local page")
        print("Verified all 27 recorded page states.")
