"""End-to-end synthetic procedure revision. No external accounts or writes to user homes."""
from pathlib import Path
from tempfile import TemporaryDirectory

from . import access, editions, publication, report
from .contracts import SourceError
from .lab_demo import _publish
from .store import SourceStore

OLD = ["# All offices", "§1 Review the log quarterly.", "§2 File the log in Amber.",
       "§3 Keep the local index.", "§4 Record the review date.", "# All branches",
       "§5 Notify the branch lead.", "§6 Use the legacy stamp.", "§7 Archive receipts."]
NEW = ["# All offices", "§1 Review the log monthly.", "§2 File the log in Amber.",
       "§9 Record the review date.", "§3 Keep the local index.", "# Coastal branches",
       "§5 Notify the branch lead.", "§7 Archive receipts.", "§8 Archive receipts."]


def references(home, doc):
    store = SourceStore(home)
    hit = next(r for r in store.search("log")["results"] if r["doc_id"] == doc)
    return [row["ref"] for row in store.read(hit["ref"], limit=20)["passages"]]


def setup(home):
    publication.manage(home, "lab")
    _publish(home, "manual", "\n\n".join(OLD))
    _publish(home, "appendix", "Appendix. Store a separate log backup.")
    refs = references(home, "manual")
    items = [{"ref": refs[i]} for i in (1, 2, 3, 4, 6, 7, 8)]
    items.append({"ref": references(home, "appendix")[0]})
    claims = [dict(id=name, requires=[i]) for i, name in enumerate(
        ("interval", "filing", "index", "date", "notice", "stamp", "receipt", "backup"))]
    claims.append(dict(id="schedule", requires=[0, 7]))
    grant = access.grant(home, "reader", "lab", documents=["manual", "appendix"])
    request = dict(name="operations", reviewer="fixture", published="2025-01-01",
                   report=dict(items=items, claims=claims))
    project = editions.run(home, "pin", request)["project"]
    return project, grant, request


def select(home, project):
    _publish(home, "manual", "\n\n".join(NEW))
    plan = dict(project=project, expected=1, reviewer="fixture", relation="revision",
                published="2026-01-01", effective_from="2026-02-01", effective_until=None,
                target=references(home, "manual")[1], scope=list(range(7)))
    editions.run(home, "select", plan)
    return plan


def run():
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        project, grant, request = setup(home)
        args = dict(project=project, as_of="2026-02-01")
        before = editions.compare(home, grant["token"], args)
        select(home, project)
        result = editions.compare(home, grant["token"], args)
        changes = [row["change"] for row in result["items"]]
        if before["review"] or changes != ["changed", "identical", "moved", "renumbered", "context",
                                           "unmatched", "ambiguous", "none"]:
            raise SourceError("invalid_demo")
        editions.run(home, "review", dict(args, reviewer="fixture", ticket=result["ticket"],
                                         claim="interval", decision="revise"), grant["token"])
        history = editions.run(home, "history", {"project": project})
        stale = report.check(home, grant["token"], request["report"])["issues"]
        if len(stale) != 7 or history["events"][0]["data"]["report"] != request["report"]:
            raise SourceError("invalid_demo")
        return dict(schema="edition-demo/1", synthetic=True, steps=[r["action"] for r in history["events"]],
                    changes=changes, review=result["review"], unaffected=["backup"],
                    stale_citations=len(stale), citations_rebound=7-len(stale))
