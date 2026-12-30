"""Temporary recovery drills. No service activation or credentials in the result."""
from pathlib import Path
import tempfile
import time

from warpbeam import UnauthorizedError, WarpBeam, intake_queue, publication, vault
from warpbeam.contracts.evidence import Reference
from warpbeam.store import SourceStore, managed

from .authority import guard
from . import notebooks
from .indexes import ensure_fts
from .recovery import batch_status, load, regular, require, restore


def _withdraw(home, domain, event):
    doc = event["doc"]
    store = SourceStore(home)
    current = store.status(domain, doc)
    revision = event["revision"]
    require(type(revision) is int and current["sha256"] == event["sha256"]
            and current["operation"] == "upsert" and revision == current["revision"] + 1,
            "withdrawal_conflict")
    with store.connect() as db:
        controlled = managed(db, domain)
        paused = controlled and db.execute("SELECT epoch FROM import_domains WHERE domain=?",
                                           (domain,)).fetchone()[0] is None
    if controlled:
        # A fresh epoch in quarantine admits only the new withdrawal plan.
        if paused:
            publication.manage(home, domain)
        try:
            item = publication.withdraw(home, domain, doc)
            intake_queue.decide(home, item["id"], "approve", item["plan"])
            publication.publish(home, item["id"])
        finally:
            if paused:
                publication.manage(home, domain, paused=True)
    else:
        WarpBeam(home).withdraw(domain, doc, revision, sha256=current["sha256"])
    after = store.status(domain, doc)
    require(after["operation"] == "withdraw" and after["revision"] == revision
            and after["sha256"] == current["sha256"], "withdrawal_failed")


def _replay(home, meta, decisions):
    domain = meta["domain"]
    wb = WarpBeam(home)
    grants = {r["id"]: r for r in wb.list_grants()}
    require(all(r["revoked"] for r in grants.values()), "old_grants_active")
    seq = meta["watermark"]
    revoked, withdrawn = set(), set()
    for event in decisions["events"]:
        seq += 1
        require(type(event["seq"]) is int and event["seq"] == seq, "decision_gap")
        if event["action"] == "revoke":
            grant = grants.get(event["grant"])
            require(grant and grant["domain"] == domain, "unknown_grant")
            wb.revoke(grant["id"])
            revoked.add(grant["agent"])
        elif event["action"] == "withdraw":
            _withdraw(home, domain, event)
            withdrawn.add(event["doc"])
        else:
            require(False, "unsupported_decision")
    require(type(decisions["through"]) is int and seq == decisions["through"], "decision_gap")
    return revoked, withdrawn


def _denied(wb, token):
    try:
        with wb.reader(token) as reader:
            reader.describe()
    except UnauthorizedError:
        return
    require(False, "credential_accepted")


def _authorize(home, domain, approval, revoked, withdrawn, current):
    # Grant one referenced document only. A second document is the negative control.
    allowed, denied = (Reference.parse(approval[k]) for k in ("allow", "deny"))
    require(allowed.domain == denied.domain == domain and allowed.doc_id != denied.doc_id
            and allowed.doc_id not in withdrawn and approval["agent"] not in revoked,
            "approval_conflict")
    require(SourceStore(home).resolve(approval["allow"], domain=domain)["status"] == "ok",
            "approval_stale")
    require(SourceStore(home).resolve(approval["deny"], domain=domain)["status"] == "ok",
            "invalid_negative_control")
    current()
    wb = WarpBeam(home)
    grant = wb.grant(approval["agent"], domain, documents=[allowed.doc_id], ttl=60)
    try:
        current()
        with wb.reader(grant["token"]) as reader:
            result = reader.resolve_evidence([approval["allow"]])
            require(result["results"][0]["status"] == "ok", "positive_probe_failed")
            try:
                reader.resolve_evidence([approval["deny"]])
            except UnauthorizedError:
                pass
            else:
                require(False, "scope_leak")
    finally:
        wb.revoke(grant["id"])
    restarted = WarpBeam(home)
    _denied(restarted, grant["token"])
    require(all(g["revoked"] for g in restarted.list_grants()), "grant_cleanup_failed")


def drill(bundle, pin, *, decisions=None, head=None, authority=None, old_token=None,
          verify_parts=None, rebuild_index=None, rebuild_fts=False):
    """head() returns a fresh owner-supplied SHA256 of the external, complete decision file."""
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "quarantine"
        meta, rebuild = restore(bundle, pin, root)
        home = root / "library"
        outcome = dict(schema="drill/1", operation=meta["operation"], ready_for_service=False,
                       state="quarantined", rebuild_required=len(rebuild), captured=meta["captured"],
                       batch_status=batch_status(meta), business_verified=False,
                       old_token_checked=False, grant_tested=False, notebook_status="pending")
        if old_token is not None:
            _denied(WarpBeam(home), old_token)
            outcome["old_token_checked"] = True
        if decisions is None or head is None or authority is None:
            outcome["reason"] = "current_decisions_required"
            return outcome
        path = Path(decisions).absolute()
        require(not path.resolve().is_relative_to(Path(bundle).resolve()), "independent_decisions_required")
        anchor = head()
        journal = load(path, anchor)
        require(journal["schema"] in ("decisions/1", "decisions/2") and journal["pin"] == pin
                and type(journal["epoch"]) is int and type(journal["after"]) is int
                and journal["binding"] == meta["binding"] and journal["epoch"] == meta["epoch"]
                and journal["domain"] == meta["domain"] and journal["after"] == meta["watermark"],
                "wrong_decisions")

        check_authority = guard(authority, bundle, path, journal, anchor)

        def current():
            check_authority()
            require(type(journal["expires"]) is int and time.time() < journal["expires"]
                    and head() == anchor and vault.digest(path) == anchor, "decisions_stale")

        current()
        revoked, withdrawn = _replay(home, meta, journal)
        outcome.update(through=journal["through"], revoked_agents=len(revoked), withdrawals=len(withdrawn))
        if rebuild:
            if rebuild_index is None:
                outcome["reason"] = "rebuild_required"
                return outcome
            parts = root / "parts"
            for name in rebuild:
                rebuild_index(parts, name)
            rows = meta["components"]
            require({p.name for p in parts.iterdir()} == rows.keys(), "index_mismatch")
            for name, row in rows.items():
                file = parts / name
                require(regular(file) and file.stat().st_size == row["size"]
                        and vault.digest(file) == row["sha256"], "index_mismatch")
            outcome.update(rebuilt_indexes=len(rebuild), rebuild_required=0)
        if rebuild_fts:
            outcome["fts"] = ensure_fts(home, meta["domain"])
        if journal["schema"] == "decisions/2":
            current()
            count = notebooks.replay(home, journal, current)
            outcome.update(notebook_status="scope_verified", notebook_through=count)
        if verify_parts is not None:
            current()
            require(verify_parts(root / "parts") is True, "business_check_failed")
            outcome["business_verified"] = True
        outcome["generation"] = journal.get("generation", journal["through"])
        _authorize(home, meta["domain"], journal["approval"], revoked, withdrawn, current)
        vault.check(home / vault.DB)
        if (home / vault.QUEUE).exists():
            vault.check(home / vault.QUEUE)
        current()
        outcome.update(state="isolated_checks_passed", grant_tested=True,
                       elapsed_ms=round(1000 * (time.monotonic() - start)))
        return outcome


def rescue(repo, receipt, **options):
    """Run from a trusted independent receipt and local repository. No catalog or source required."""
    with tempfile.TemporaryDirectory() as tmp:
        repo.check()
        bundle = repo.fetch(receipt, Path(tmp) / "restore")
        result = drill(bundle, receipt["pin"], **options)
        return dict(result, repository_checked=True)
