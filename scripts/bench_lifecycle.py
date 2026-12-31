"""Recheck pinned reports after real document changes. Offline unless --download."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from lifecycle_cases import HERE, compact, controls, load, prose, schemas, sha, units
from reproduce import fingerprint
from warpbeam import WarpBeam, __version__


def expected(case):
    """Fixed template truth tables, independent of the submitted graph and SDK."""
    touched = {doc for doc, _ in case.events}
    contract = {c["id"] for c in case.claims if c["requires"]
                and case.evidence[c["requires"][0]][0] in touched}
    impact = set(case.changed)
    for labels in (contract, impact):
        if case.track in ("schema", "units"):
            if labels - {"peer"}:
                labels.add("local")
            if labels:
                labels.add("joint")
        elif case.track == "prose":
            if labels:
                labels.add("summary")
        elif "trial" in labels or ("limit" in labels and (labels is impact or not case.omitted)):
            labels.update(("fit", "summary"))
    return contract, impact


def replay(case):
    """Start from complete, confirmed anchors. The SDK never sees the expected labels."""
    with TemporaryDirectory() as home:
        wb = WarpBeam(home)
        revisions = {}
        for doc, text in case.original.items():
            revisions[doc] = 1
            wb.ingest_text("lab", doc, 1, text)
        grant = wb.grant("bench", "lab", documents=list(revisions))
        with wb.reader(grant["token"]) as reader:
            pins, items = {}, []
            for doc, quote, _ in case.evidence:
                if doc not in pins:
                    ref = reader.get_resource(doc_id=doc, ordinal=0)["ref"]
                    view = reader.read_continuous(ref, start=0)
                    pins[doc] = ref, view["representation_id"]
                ref, rid = pins[doc]
                hit = reader.locate_evidence(ref, scope="document", quote=quote, representation_id=rid)
                if reader.resolve_anchor(hit["anchor"])["text"] != quote:
                    raise ValueError("anchor readback failed")
                items.append(dict(anchor=hit["anchor"]))
            before = reader.audit_report(items, case.claims)
            if before["schema"] != "report/2" or before["status"] != "current" or before["review"]:
                raise ValueError("invalid initial audit")
            for doc, text in case.events:
                revisions[doc] += 1
                if text is None:
                    wb.withdraw("lab", doc, revisions[doc])
                else:
                    wb.ingest_text("lab", doc, revisions[doc], text)
            after = reader.audit_report(items, case.claims)
            if after["report_sha256"] != before["report_sha256"]:
                raise ValueError("report changed during replay")
            return after


def context_changed(original, current, quote, field):
    """Schema-aware full field diff or whitespace-insensitive paragraph match."""
    if current is None:
        return True
    if field is not None:
        prefix = "Field " + field + " "
        old, new = [s.split("\n\n") for s in (original, current)]
        line = next(row for row in old if row.startswith(prefix))
        def required(lines):
            return field in json.loads(lines[1].removeprefix("Required "))
        return line not in new or required(old) != required(new)
    pos = original.index(quote)
    left = original.rfind("\n\n", 0, pos)
    right = original.find("\n\n", pos + len(quote))
    span = original[left + 2 if left >= 0 else 0:right if right >= 0 else None]
    return " ".join(span.split()) not in " ".join(current.split())


def baselines(case):
    # Standalone revision journal and recursive SQL. Every method sees exactly
    # the same submitted edges. The label source and SDK are not consulted.
    db = sqlite3.connect(":memory:")
    try:
        db.executescript("""
            CREATE TABLE journal(seq INTEGER PRIMARY KEY, doc TEXT, body TEXT);
            CREATE TABLE pin(idx INTEGER PRIMARY KEY, doc TEXT, seq INTEGER, quote TEXT, field TEXT);
            CREATE TABLE edge(child TEXT, parent TEXT);
            CREATE TABLE direct(id TEXT, idx INTEGER);
        """)
        db.executemany("INSERT INTO journal(doc,body) VALUES(?,?)", case.original.items())
        for i, (doc, quote, field) in enumerate(case.evidence):
            db.execute("INSERT INTO pin SELECT ?,doc,seq,?,? FROM journal WHERE doc=?", (i, quote, field, doc))
        for row in case.claims:
            db.executemany("INSERT INTO direct VALUES(?,?)", [(row["id"], i) for i in row["requires"]])
            db.executemany("INSERT INTO edge VALUES(?,?)", [(row["id"], p) for p in row.get("depends_on", [])])
        db.executemany("INSERT INTO journal(doc,body) VALUES(?,?)", case.events)
        db.create_function("changed", 4, context_changed)
        rows = list(db.execute("""
            WITH RECURSIVE basis(id,idx) AS (
                SELECT * FROM direct UNION SELECT child,idx FROM edge JOIN basis ON parent=id
            )
            SELECT id, max(p.seq != n.seq), max(o.body IS NOT n.body),
                   max(coalesce(instr(n.body,p.quote),0)=0), max(changed(o.body,n.body,p.quote,p.field))
            FROM basis JOIN pin p USING(idx) JOIN journal o ON o.seq=p.seq
                JOIN journal n ON n.seq=(SELECT max(seq) FROM journal WHERE doc=p.doc)
            GROUP BY id
        """))
        names = ["sqlite_revision", "document_bytes", "literal", "context"]
        policies = {name: {r[0] for r in rows if r[i]} for i, name in enumerate(names, 1)}
        policies["whole"] = {c["id"] for c in case.claims} if case.events else set()
        return policies
    finally:
        db.close()


def evaluate(case):
    contract, impact = expected(case)
    predictions = baselines(case)
    result = replay(case)
    predictions["warpbeam"] = {r["id"] for r in result["review"]}
    touched = {doc for doc, _ in case.events}
    issues = [{"index": i, "status": "stale"} for i, (doc, _, _) in enumerate(case.evidence)
              if doc in touched]
    if (result["status"] != ("needs_review" if issues else "current")
            or sorted(result["issues"], key=lambda r: r["index"]) != issues):
        raise ValueError("unexpected evidence status")
    ids = [c["id"] for c in case.claims]
    if len(ids) != len(set(ids)) or any(s - set(ids) for s in [contract, impact, *predictions.values()]):
        raise ValueError("invalid claim IDs")
    # Preserve claim-level outcomes compactly, in manifest order.
    def bits(values):
        return "".join("1" if k in values else "0" for k in ids)
    return dict(track=case.track, family=case.family, case=case.key,
                report_sha256=result["report_sha256"], ids=ids,
                direct=bits({c["id"] for c in case.claims if c["requires"]}),
                contract=bits(contract), impact=bits(impact),
                predicted={k: bits(v) for k, v in predictions.items()})


def ratio(n, d):
    return round(n / d, 6) if d else None


def score(rows, label, policy, direct=False):
    counts = Counter()
    exact = 0
    for row in rows:
        pairs = [(a, b) for a, b, mask in zip(row[label], row["predicted"][policy], row["direct"], strict=True)
                 if not direct or mask == "1"]
        counts.update(pairs)
        exact += all(a == b for a, b in pairs)
    tp, fp, fn, tn = [counts[tuple(k)] for k in ("11", "01", "10", "00")]
    return dict(tp=tp, fp=fp, fn=fn, tn=tn, precision=ratio(tp, tp+fp),
                recall=ratio(tp, tp+fn), flagged=tp+fp, exact_reports=exact)


def summarize(rows):
    result = {}
    for track in sorted({r["track"] for r in rows}):
        group = [r for r in rows if r["track"] == track]
        metrics = {k: {p: score(group, label, p, direct) for p in group[0]["predicted"]}
                   for k, label, direct in [("contract", "contract", False),
                                             ("impact", "impact", False),
                                             ("direct_impact", "impact", True)]}
        result[track] = dict(families=len({r["family"] for r in group}), reports=len(group),
                             claims=sum(len(r["ids"]) for r in group), **metrics)
    return result


def run(cases):
    traces = []
    for case in cases:
        try:
            traces.append(evaluate(case))
        except Exception as exc:
            raise RuntimeError(f"failed case {case.key}") from exc
    hashes = {name: sha((HERE / name).read_bytes().replace(b"\r\n", b"\n"))
              for name in ("bench_lifecycle.py", "lifecycle_cases.py", "lifecycle_sources.json",
                           "lifecycle_prose.json", "reproduce.py")}
    return dict(schema="lifecycle/1", warpbeam=__version__, source_sha256=fingerprint(),
                inputs=hashes, summary=summarize(traces), traces=traces)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / "study/lifecycle")
    parser.add_argument("--download", action="store_true", help="fetch missing pinned public sources")
    parser.add_argument("--controls-only", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--verify", type=Path, help="compare with a saved JSON run including fingerprints")
    args = parser.parse_args()
    cases = list(controls())
    if not args.controls_only:
        data = load(args.cache, args.download)
        cases.extend(prose(data))
        for case in schemas(data):
            cases.extend((case, units(case)))
    result = run(cases)
    if args.verify and json.loads(args.verify.read_bytes()) != result:
        raise SystemExit("benchmark mismatch")
    if args.output:
        summary = {k: v for k, v in result.items() if k != "traces"}
        body = json.dumps(summary, indent=2)[:-2] + ',\n  "traces": [\n'
        body += ",\n".join("    " + compact(row) for row in result["traces"])
        args.output.write_bytes((body + "\n  ]\n}\n").encode())
    for track, group in result["summary"].items():
        print(track, group["reports"], group["claims"])
        for name, stats in group["impact"].items():
            print(name, stats)


if __name__ == "__main__":
    main()
