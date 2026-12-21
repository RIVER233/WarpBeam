"""Follow two private citations across a move, an edit and a new reader session."""
import json
from pathlib import Path
import tempfile

from warpbeam import WarpBeam, inplace
from warpbeam.interop import SourceMap


def demo(folder):
    root = folder / "notes"
    root.mkdir()
    wb = WarpBeam(folder / "state")
    for doc, body in (("rule", "Trial limit is 5 ms."), ("log", "Trial observed 4 ms.")):
        (root / f"{doc}.md").write_text(body, encoding="utf-8")
        inplace.bind(wb.home, "site", doc, 1, root, f"{doc}.md")

    def session():
        grant = wb.grant("analyst", "site", documents=["rule", "log"], in_place=True)
        return wb.reader(grant["token"])

    reader = session()
    search = reader.search("Trial")
    refs = {r["doc_id"]: r["ref"] for r in search["results"]}
    items = [dict(ref=refs["rule"], quote="5 ms"), dict(ref=refs["log"], quote="4 ms")]
    result = reader.resolve_evidence(items, snapshot_id=search["snapshot_id"])
    citations = [r["citation"] for r in result["results"]]
    claims = [dict(id="within_limit", requires=[0, 1]), dict(id="measurement", requires=[1])]
    manifest = folder / "dependencies.json"
    manifest.write_text(json.dumps(dict(items=citations, claims=claims)), encoding="utf-8")

    moved = (root / "rule.md").rename(root / "limit.md")
    inplace.bind(wb.home, "site", "rule", 1, root, moved.name)
    other = session()
    sources = SourceMap("private/build1", result["snapshot_id"], [("unit17", [citations[0]])])
    hit = sources.resolve(other, "private/build1", ["unit17"])["results"][0]
    assert hit["evidence"][0]["text"] == "5 ms"

    moved.write_text("Trial limit is 3 ms.", encoding="utf-8")
    saved = json.loads(manifest.read_text(encoding="utf-8"))
    impact = other.audit_report(**saved)
    assert impact["review"] == [dict(id="within_limit", indexes=[0])]
    assert other.resolve_evidence([citations[1]])["results"][0]["text"] == "4 ms"
    inplace.bind(wb.home, "site", "rule", 2, root, moved.name)
    assert other.audit_report(**saved)["status"] == "needs_review"
    return dict(after_move=hit["status"], after_edit=impact["review"], remaining="measurement")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        print(json.dumps(demo(Path(folder)), indent=2))
