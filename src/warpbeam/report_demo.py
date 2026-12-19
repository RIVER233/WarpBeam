"""Fictional field notes. All actions run against a private temporary directory."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from . import access, intake_queue, publication, report
from .contracts import SourceError
from .lab_demo import _publish
from .store import SourceStore

NOTES = {
    "north": "Canopy survey. North plaza was 2 C cooler under shade at noon.",
    "south": "Canopy survey. South plaza was 3 C cooler under shade at noon.",
    "rain": "Canopy survey. No rain was recorded that day.",
}
CLAIMS = [{"id": "north", "requires": [0]}, {"id": "south", "requires": [1]},
          {"id": "both", "requires": [0, 1]}, {"id": "dry", "requires": [2]}]


def setup(home):
    publication.manage(home, "lab")
    for doc, text in NOTES.items():
        _publish(home, doc, text)
    return access.grant(home, "demo", "lab", documents=list(NOTES))


def anchors(home):
    store = SourceStore(home)
    refs = {r["doc_id"]: r["ref"] for r in store.search("Canopy", domain="lab")["results"]}
    items = []
    for doc, text in NOTES.items():
        ref = refs[doc]
        if store.resolve(ref)["text"] != text:
            raise SourceError("invalid_demo")
        items.append(dict(ref=ref, start=0, end=len(text), sha256=sha256(text.encode()).hexdigest()))
    return items


def withdraw(home, doc):
    item = publication.withdraw(home, "lab", doc)
    intake_queue.decide(home, item["id"], "approve", item["plan"])
    publication.publish(home, item["id"])


def run():
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        grant = setup(home)
        manifest = dict(items=anchors(home), claims=CLAIMS)
        steps = []

        def record(event):
            result = report.check(home, grant["token"], manifest)
            steps.append(dict(event=event, review=[r["id"] for r in result["review"]],
                              current=len(CLAIMS) - len(result["review"])))

        record("cited")
        withdraw(home, "south")
        record("withdraw_south")
        _publish(home, "south", NOTES["south"])
        record("restore_same_bytes")
        # Simulate owner re-reading the synthetic passages before updating references.
        manifest["items"] = anchors(home)
        record("cite_new_revision")
        access.revoke(home, grant["id"])
        try:
            report.check(home, grant["token"], manifest)
        except SourceError as exc:
            if str(exc) != "unauthorized":
                raise
        else:
            raise SourceError("invalid_demo")
        return dict(schema="report-demo/1", synthetic=True, steps=steps, revoked=True)
