"""Synthetic external artifacts, two local hosts, no media decoder or network."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from warpbeam import WarpBeam, assets, inplace


def host(root):
    root.mkdir()
    wb = WarpBeam(root / "state")
    files = {"paper": ("application/pdf", b"source paper"),
             "blocks": ("application/json", b'[{"type":"table","text":"12 ms"}]'),
             "video": ("video/mp4", b"original recording"),
             "frame": ("image/png", b"decoded frame"),
             "crop": ("image/png", b"measurement region"),
             "table": (None, b"Measurement 12 ms.")}
    for doc, (mime, body) in files.items():
        file = root / (doc if mime else doc + ".md")
        file.write_bytes(body)
        inplace.bind(wb.home, "lab", doc, 1, root, file.name, media_type=mime)
    return wb.reader(wb.grant("analyst", "lab", documents=list(files), in_place=True)["token"])


def replay(root):
    author, peer = host(root / "a"), host(root / "b")
    pins = {p["doc_id"]: p for p in author.describe()["registered_objects"]}
    ref = author.search("Measurement")["results"][0]["ref"]
    span = author.resolve_evidence([dict(ref=ref, quote="12 ms")])["results"][0]["citation"]
    items = [
        dict(object=pins["paper"]),
        dict(object=pins["blocks"], derived=dict(inputs=[0], activity="MinerU export")),
        dict(**span, derived=dict(inputs=[1], activity="render table")),
        dict(object=pins["video"], selector=dict(type="FragmentSelector", value="t=10,15")),
        dict(object=pins["frame"], derived=dict(inputs=[3], activity="decode frame at 12 s"),
             selector=dict(type="FragmentSelector", value="xywh=10,20,80,90")),
        dict(object=pins["crop"], derived=dict(inputs=[4], activity="crop")),
    ]
    claims = [dict(id="reading", text="12 ms", by="A", requires=[2]),
              dict(id="comparison", text="Consistent with video", by="A", requires=[5], depends_on=["reading"])]
    first = author.pack_asset(dict(id="run", items=items, claims=claims))
    received = assets.loads(assets.dumps(first))
    assert peer.audit_asset(received)["current"] == list(range(6))
    (root / "b" / "video").write_bytes(b"replacement recording")
    impact = peer.audit_asset(received)
    assert impact["review"] == [dict(id="comparison", indexes=[3])]
    draft = assets.revise(received)
    draft["claims"][1]["text"] = "Comparison pending another frame"
    next_record = peer.pack_asset(draft)
    assets.verify(next_record, parent=received)
    assert peer.audit_asset(next_record)["status"] == "needs_review"
    return impact


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        print(json.dumps(replay(Path(tmp)), indent=2))
