"""Two sessions, one explicitly shared evidence notebook, no model or network."""
from pathlib import Path
from tempfile import TemporaryDirectory

from warpbeam import WarpBeam, assets


def demo(root):
    wb = WarpBeam(root / "library")
    wb.ingest_text("lab", "spec", 1, "Limit 5 ms.")
    wb.ingest_text("lab", "trial", 1, "Observed 4 ms.")
    scope = dict(documents=["spec", "trial"], memory="project")
    grant = wb.grant("first", "lab", memory_write=True, **scope)
    reader = wb.reader(grant["token"])
    hits = reader.search_passages(["Limit", "Observed"], mode="bm25", limit=1)["results"]
    spans = reader.resolve_evidence([dict(ref=row["bm25"][0]["ref"], quote=q)
                                    for row, q in zip(hits, ("5 ms", "4 ms"), strict=True)])
    saved = reader.pack_asset(dict(id="latency", items=[r["citation"] for r in spans["results"]], claims=[
        dict(id="limit", text="The limit is 5", unit="ms", by="lab", requires=[0]),
        dict(id="fit", text="Within latency limit", condition="trial A", by="lab", requires=[1],
             depends_on=["limit"]),
        dict(id="objection", text="Only one trial", by="reviewer", requires=[1], opposes="fit")]))
    receipt = reader.save_memory(saved)
    assert receipt["status"] == "saved"
    wb.revoke(grant["id"])

    reopened = WarpBeam(root / "library")
    grant = reopened.grant("second", "lab", memory_write=True, **scope)
    reader = reopened.reader(grant["token"])
    hit, = reader.search_memory("latency")["items"]
    result = reader.read_memory(hit["id"], revision=hit["revision"])
    assert result["latest"] and result["asset"] == saved

    draft = assets.revise(result["asset"])
    draft["claims"][1]["condition"] = "trial A, indoor"
    link = reader.save_memory(reader.pack_asset(draft))["link"]
    assert link["revision"] == 2

    reopened.ingest_text("lab", "spec", 2, "Limit 3 ms.")
    result = reader.read_memory(link["id"])
    audit = result["audit"]
    assert "asset" not in result and audit["current"] == [1]
    assert {row["id"] for row in audit["review"]} == {"limit", "fit"}
    reader.withdraw_memory(**link)
    assert not reader.search_memory("latency")["items"]
    reopened.revoke(grant["id"])
    return audit


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        print(demo(Path(tmp)))
