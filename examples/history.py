"""Deliver a synthetic claim, revise its source, then recover the publication."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from warpbeam import WarpBeam, assets, history, intake_queue, publication, source_history, vault


def run(root):
    home, base, delta, recovered = (root / name for name in ("lab", "base", "delta", "recovered"))
    path = root / "trial.txt"
    publication.manage(home, "trial")

    def publish(text):
        path.write_text(text, encoding="utf8")
        row, = intake_queue.stage(home, "trial", [path], kind="note")["items"]
        intake_queue.decide(home, row["id"], "approve", row["plan"])
        return publication.publish(home, row["id"])

    publish("Run one measured 23 ms at room temperature.")
    wb = WarpBeam(home)
    reader = wb.reader(wb.grant("author", "trial")["token"])
    ref = reader.search("measured")["results"][0]["ref"]
    cite = reader.resolve_evidence([dict(ref=ref, quote="23 ms")])["results"][0]["citation"]
    asset = reader.pack_asset(dict(id="latency", items=[cite], claims=[
        dict(id="duration", text="23", unit="ms", condition="room temperature", by="author", requires=[0])]))
    (root / "claim.json").write_bytes(assets.dumps(asset))
    source_history.enable(home, "trial")
    vault.transfer(home, "backup", base)
    pin = history.delivery(base, asset)["pin"]

    revision = publish("Run one measured 32 ms at room temperature after correction.")
    review = history.delivery(base, asset, home=home, pin=pin)
    assert review["status"] == "needs_review"
    assert review["current"]["audit"]["review"] == [dict(id="duration", indexes=[0])]
    batch = source_history.export(home, "trial", base, delta)
    result = source_history.replay(base, delta, recovered, batch["sha256"])
    assert publication.receipt(recovered, revision["id"]) == revision
    copy = WarpBeam(recovered)
    peer = copy.reader(copy.grant("test", "trial")["token"])
    assert peer.search("correction")["results"][0]["ref"] == reader.search("correction")["results"][0]["ref"]
    return dict(delivery=review["status"], affected=review["current"]["audit"]["review"], recovery=result)


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp)), indent=2))
