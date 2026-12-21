"""One private host, two sessions. A saved interpretation always needs live evidence."""
from pathlib import Path
from tempfile import TemporaryDirectory

from warpbeam import WarpBeam, assets


def recall(reader, path, keyword):
    record = assets.loads(path.read_bytes())
    audit = reader.audit_asset(record)
    if audit["status"] != "current":
        return audit, []
    return audit, [claim for claim in record["claims"] if keyword.casefold() in claim["text"].casefold()]


def demo(root):
    wb = WarpBeam(root / "library")
    wb.ingest_text("lab", "spec", 1, "Limit 5 ms.")
    wb.ingest_text("lab", "trial", 1, "Observed 4 ms.")
    grant = wb.grant("first", "lab", documents=["spec", "trial"])
    reader = wb.reader(grant["token"])
    hits = reader.search_passages(["Limit", "Observed"], mode="bm25", limit=1)["results"]
    spans = reader.resolve_evidence([dict(ref=row["bm25"][0]["ref"], quote=q)
                                    for row, q in zip(hits, ("5 ms", "4 ms"), strict=True)])
    saved = reader.pack_asset(dict(id="latency", items=[r["citation"] for r in spans["results"]], claims=[
        dict(id="limit", text="The limit is 5", unit="ms", by="lab", requires=[0]),
        dict(id="fit", text="Within latency limit", condition="trial A", by="lab", requires=[1],
             depends_on=["limit"]),
        dict(id="objection", text="Only one trial", by="reviewer", requires=[1], opposes="fit")]))
    path = root / "private-record.json"
    path.write_bytes(assets.dumps(saved))
    wb.revoke(grant["id"])

    reopened = WarpBeam(root / "library")
    grant = reopened.grant("second", "lab", documents=["spec", "trial"])
    reader = reopened.reader(grant["token"])
    assert recall(reader, path, "latency")[1][0]["id"] == "fit"
    reopened.ingest_text("lab", "spec", 2, "Limit 3 ms.")
    audit, hits = recall(reader, path, "latency")
    assert not hits and audit["current"] == [1]
    assert {row["id"] for row in audit["review"]} == {"limit", "fit"}
    reopened.revoke(grant["id"])
    return audit


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        print(demo(Path(tmp)))
