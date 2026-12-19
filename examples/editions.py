"""Regenerate the three synthetic, offline edition views from a trusted checkout."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from warpbeam import access, edition_demo as demo, editions
from warpbeam.lab_demo import _publish
from warpbeam.store import SourceStore


def states(home):
    project, _, pin = demo.setup(home)
    legacy = editions.run(home, "pin", dict(pin, name="legacy"))["project"]
    _publish(home, "manual-2026", "\n\n".join(demo.NEW))
    grant = access.grant(home, "reader-next", "lab", documents=["manual","appendix","manual-2026"])
    selected = dict(project=project, expected=1, reviewer="fixture", relation="supersedes",
                    published="2026-01-01", effective_from="2026-02-01", effective_until=None,
                    target=demo.references(home, "manual-2026")[1], scope=list(range(7)))
    editions.run(home, "select", selected)
    store = SourceStore(home)
    old = [store.resolve(row["ref"])["text"] for row in pin["report"]["items"]]
    views = []
    for case, day in ((project,"2026-02-01"), (project,"2026-01-31"), (legacy,"2026-02-01")):
        args = dict(project=case, as_of=day)
        result = editions.compare(home, grant["token"], args)
        rows = []
        for item in result["items"]:
            new = store.resolve(item["candidate"])["text"] if "candidate" in item else None
            rows.append(dict(change=item["change"], new=new))
        views.append(dict(day=day, window=result["applicability"], rows=rows, review=result["review"]))
    return dict(old=old, claims=pin["report"]["claims"], views=views)


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        data = states(Path(tmp))
    assert len(data["claims"]) == 9
    assert [v["window"] for v in data["views"]] == ["active", "upcoming", "pinned"]
    print(json.dumps(data, ensure_ascii=False))
