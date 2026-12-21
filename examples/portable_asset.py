"""Replay a private record under a second grant. Synthetic files only."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from warpbeam import WarpBeam, assets, inplace


def host(root, filename):
    root.mkdir()
    wb = WarpBeam(root / "state")
    (root / filename).write_bytes(b"synthetic figure, version one")
    (root / "notes.md").write_text("Figure measurement 12 ms. Instrument error 3 ms.", encoding="utf8")
    inplace.bind(wb.home, "lab", "figure", 1, root, filename, media_type="image/png")
    inplace.bind(wb.home, "lab", "notes", 1, root, "notes.md")
    grant = wb.grant("analyst", "lab", documents=["figure", "notes"], in_place=True)
    return wb.reader(grant["token"])


def replay(root):
    author = host(root / "left", "a.png")
    peer = host(root / "right", "b.png")
    ref = author.search("measurement")["results"][0]["ref"]
    evidence = author.resolve_evidence([{"ref": ref, "quote": q} for q in ("12 ms", "3 ms")])
    measurement, error = [r["citation"] for r in evidence["results"]]
    figure = dict(object=author.describe()["registered_objects"][0],
                  selector=dict(type="FragmentSelector", value="xywh=10,10,90,40"))
    draft = dict(id="timing", items=[measurement, figure, error], claims=[
        dict(id="value", by="A", text="Measured 12", unit="ms", condition="trial 1", requires=[0, 1]),
        dict(id="verdict", by="A", text="Above 10 ms", requires=[], depends_on=["value"]),
        dict(id="error", by="B", text="Error could explain the excess", requires=[2], opposes="verdict"),
    ])
    record = author.pack_asset(draft)
    external_node = {"knowledge_sha256": record["sha256"]}
    with (root / record["sha256"]).open("xb") as out:
        out.write(assets.dumps(record))
    key = external_node["knowledge_sha256"]
    received = assets.loads((root / key).read_bytes())
    assert assets.verify(received) == key
    assert peer.audit_asset(received)["current"] == [0, 1, 2]
    (root / "right" / "b.png").write_bytes(b"synthetic replacement")
    impact = peer.audit_asset(received)
    assert impact["current"] == [0, 2]
    assert [c["id"] for c in impact["review"]] == ["value", "verdict"]
    revised = assets.revise(received)
    revised["claims"][1]["text"] = "Threshold crossing is uncertain"
    second = peer.pack_asset(revised)
    assets.verify(second, parent=received)
    assert peer.audit_asset(second)["status"] == "needs_review"
    return {"revision": second["revision"], "impact": impact}


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        print(json.dumps(replay(Path(tmp)), indent=2))
