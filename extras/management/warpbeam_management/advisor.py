"""Read-only host adapter. Only the two-field request crosses the bot boundary."""
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from datetime import datetime

from warpbeam import WarpBeamError, access, assets
from warpbeam.contracts import identity, unique_keys
from warpbeam.store import SourceStore

from .catalog import Catalog, Target, fingerprint
from .impact import review_output
from .observe import previous_complete
from .recovery import directory, load, regular, require


def _read(path, limit=8192):
    path = Path(path)
    require(path.is_absolute() and regular(path) and path.resolve() == path, "invalid_file")
    with path.open("rb") as file:
        data = file.read(limit + 1)
    require(len(data) <= limit, "too_large")
    return data


def _json(path, limit=8192):
    return json.loads(_read(path, limit), object_pairs_hook=unique_keys)


def _permit(policy, subject, host, action, ref):
    cfg = _json(policy, 65536)
    require(cfg["schema"] == "advisor-policy/1" and cfg["enabled"] is True
            and cfg["subject"] == identity(subject) and cfg["host"] == identity(host)
            and type(cfg["expires"]) is int and time.time() < cfg["expires"], "denied")
    item = cfg["resources"][identity(ref)]
    base = "status" if item["kind"] == "operation" else "report"
    require(type(item["epoch"]) is int and item["epoch"] > 0
            and isinstance(item["actions"], list) and base in item["actions"]
            and action in (base, "explain", "plan") and action in item["actions"], "denied")
    return item, cfg["expires"]


def _observation(cat, entry, target):
    # Never call observe(), which would write a new catalog entry.
    with cat._db() as db:
        row = cat._checked(db, entry["binding"], target, "observe")
        require(row["epoch"] == entry["epoch"] and row["scope"] == entry["scope"], "denied")
        last = db.execute("""SELECT seq,coverage,seen,size,fingerprint FROM observation
            WHERE binding=? ORDER BY seq DESC LIMIT 1""", (entry["binding"],)).fetchone()
        if not last:
            return dict(status="unknown")
        prior = previous_complete(db, entry["binding"], last["seq"])
    seen = datetime.fromisoformat(last["seen"])
    require(seen.tzinfo is not None, "invalid_time")
    if last["coverage"] != "complete":
        return dict(status="unknown", observed_at=int(seen.timestamp()))
    size = last["size"]
    require(type(size) is int and size >= 0, "invalid_size")
    changed = last["fingerprint"] != prior[0] if prior else None
    return dict(status="changed" if changed else "observed", observed_at=int(seen.timestamp()),
                comparison=changed, bytes=size, measure="schema" if row["kind"] == "sqlite" else "bytes")


def _reader(entry, target, subject, token):
    with SourceStore(target.path, readonly=True).connect() as db:
        db.execute("BEGIN")
        grant = access.authorize(db, token)
        require(grant["role"] == "reader" and grant["id"] == entry["grant"]
                and grant["domain"] == entry["scope"] and db.execute(
                    "SELECT 1 FROM grants WHERE id=? AND agent=?", (grant["id"], subject)).fetchone(),
                "denied")


def _review(cat, entry, target, token):
    asset = assets.loads(_read(entry["asset"], assets.LIMIT))
    result = review_output(cat, entry["binding"], target, token, entry["run"], asset,
                           transform=entry["transform"], extractions=entry["extractions"])
    require(result["status"] in ("current", "needs_review"), "denied")
    return dict(status=result["status"], affected_claims=len(result["review_claims"]),
                rule_changes=len(result["rule_claims"]), evidence_current=result["evidence_status"] == "current",
                unchecked=bool(result["unchecked_selectors"] or result["unchecked_derivations"]))


def _operation(entry, op):
    # Owner-supplied handoff. Never enumerate siblings, contact restic, or retry a write.
    require(re.fullmatch("[a-f0-9]{32}", op), "denied")
    manifest = Path(entry["manifest"])
    require(manifest.is_absolute() and manifest.resolve() == manifest, "invalid_file")
    meta = load(manifest, entry["pin"])
    require(meta["schema"] == "recovery/1" and meta["operation"] == op and type(meta["epoch"]) is int
            and meta["binding"] == entry["binding"] and meta["epoch"] == entry["epoch"]
            and meta["domain"] == entry["scope"], "denied")
    folder = Path(entry["journal"]) / op
    require(folder.is_absolute() and directory(folder), "denied")
    intent = _json(folder / "intent.json")
    require(set(intent) == {"operation", "pin", "size"} and intent["operation"] == op
            and intent["pin"] == entry["pin"]
            and type(intent["size"]) is int and intent["size"] > 0, "denied")
    receipt, failure = folder / "receipt.json", folder / "failure.json"
    state = "pending"
    if os.path.lexists(failure):
        failure_row = _json(failure)
        if os.path.lexists(receipt):
            state = "conflict"
        elif failure_row.get("error") == "incomplete_snapshot":
            state = "incomplete"
    elif os.path.lexists(receipt) and entry.get("receipt_digest"):
        data = load(receipt, entry["receipt_digest"])
        require(data == dict(intent, snapshot=data["snapshot"])
                and re.fullmatch("[a-f0-9]{64}", data["snapshot"]), "denied")
        state = "receipt_seen"
    return dict(status=state, intent_seen=True, restore_verified=None, retry=False)


EXPLAIN = {
    "unknown": "缺少完整观测，不能据此判定为空库或已删除。",
    "observed": "仅描述已保存的完整观测。没有对照时不推断变化，结构相同也不能证明业务行相同。",
    "changed": "最近两次完整观测的指纹不同，需由所有者核对变化范围。",
    "current": "登记报告的证据与规则检查通过，未核验项仍需人工确认。",
    "needs_review": "登记报告有待复核项。规则影响与证据是否仍有效分别列出。",
    "pending": "操作结果未获独立回执证明。只按原操作号核对，禁止重发。",
    "incomplete": "备份器报告部分失败。保留原操作号，不能据此恢复。",
    "conflict": "失败记录与成功回执并存，暂停并核对原始记录。",
    "receipt_seen": "已核对独立回执。组件完整性和可恢复性仍需单独验证。",
}


def _render(action, ref, entry, expires, facts, subject, host):
    state = facts["status"]
    result = dict(schema="advisor/1", kind=entry["kind"], epoch=entry["epoch"], **facts)
    if action in ("explain", "plan"):
        result["explanation"] = EXPLAIN[state]
    if action == "plan":
        goal, acceptance = {
            "observation": ("compare_observations", "complete_same_scope"),
            "review": ("review_report", "recheck_claims_and_rules"),
            "operation": ("reconcile_original", "independent_receipt"),
        }[entry["kind"]]
        if state == "receipt_seen":
            goal, acceptance = "verify_copy", "isolated_drill_required"
        if entry["kind"] == "review" and "retention" in entry:
            hold = entry["retention"]
            require(type(hold["until"]) is int and type(hold["writer_active"]) is bool, "denied")
            if hold["until"] <= expires:
                goal, acceptance = "preserve_inputs", "confirm_native_hold_or_verified_copy"
                result["retention"] = "writer_conflict" if hold["writer_active"] else "expiry_risk"
                result["explanation"] = "报告仍引用将到期的输入。请核对写入者与保留措施，禁止自动清理。"
        result["plan"] = dict(id=fingerprint(["advisor/1", subject, host, ref, entry, expires, facts]), goal=goal, expires=expires,
                              target="selected_reference", risk="L1", changes=[], executable=False,
                              budget_items=1, on_failure="stop_and_review", acceptance=acceptance)
    return result


def answer(request, *, policy, subject, host, token=None):
    """Trusted host only. Never forward the policy, token or raw operator records to a bot."""
    try:
        require(type(request) is dict and set(request) == {"action", "ref"}, "denied")
        action, ref = request["action"], request["ref"]
        entry, expires = _permit(policy, subject, host, action, ref)
        kind = entry["kind"]
        if kind == "operation":
            facts = _operation(entry, ref)
        else:
            require(kind in ("observation", "review"), "denied")
            require(Path(entry["catalog"]).is_absolute() and Path(entry["path"]).is_absolute(), "invalid_file")
            cat, target = Catalog(entry["catalog"]), Target(entry["path"], entry["instance"])
            if kind == "observation":
                facts = _observation(cat, entry, target)
            else:
                checked = cat.check(entry["binding"], target, "review")
                require(checked["epoch"] == entry["epoch"] and checked["scope"] == entry["scope"], "denied")
                _reader(entry, target, subject, token)
                facts = _review(cat, entry, target, token)
        result = _render(action, ref, entry, expires, facts, subject, host)
        if kind == "operation":
            require(_operation(entry, ref) == facts, "changed")
        else:
            cat.check(entry["binding"], target, "observe" if kind == "observation" else "review")
            if kind == "review":
                _reader(entry, target, subject, token)
        require(_permit(policy, subject, host, action, ref) == (entry, expires), "denied")
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError,
            sqlite3.Error, WarpBeamError):
        return {"status": "unavailable"}


def main():
    # One invocation, one request. No caller-selected flags, paths or principals.
    if sys.argv[1:] == ["--help"]:
        print('Send one JSON request on stdin: {"action":"report|explain|plan|status","ref":"alias"}')
        return 0
    result = {"status": "unavailable"}
    try:
        data = sys.stdin.buffer.read(1025) if len(sys.argv) == 1 else b""
        if len(data) <= 1024:
            result = answer(json.loads(data, object_pairs_hook=unique_keys),
                            policy=os.environ["WARPBEAM_ADVISOR_POLICY"],
                            subject=os.environ["WARPBEAM_ADVISOR_SUBJECT"],
                            host=os.environ["WARPBEAM_ADVISOR_HOST"], token=os.environ.get("WARPBEAM_TOKEN"))
    except (OSError, ValueError, KeyError, RecursionError):
        pass
    print(json.dumps(result, ensure_ascii=True))
    return 2 if result["status"] == "unavailable" else 0


if __name__ == "__main__":
    sys.exit(main())
