"""Recompute real public edition comparisons (HTTP RFC 9110 & BERT v1->v2) in SQLite."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from warpbeam import access, editions
from warpbeam.contracts import Event
from warpbeam.store import SourceStore

# Public excerpts:
# - BERT arXiv:1810.04805 v1 & v2 abstracts (arXiv CC0 1.0 metadata dedication).
# - IETF RFC 9110, RFC 7231, RFC 7230, RFC 3864 excerpts (IETF Trust / ISOC, BCP 78).
BERT_V1 = [
    "We introduce a new language representation model called BERT, which stands for Bidirectional Encoder Representations from Transformers.",
    "Unlike recent language representation models, BERT is designed to pre-train deep bidirectional representations by jointly conditioning on both left and right context in all layers.",
    "As a result, the pre-trained BERT representations can be fine-tuned with just one additional output layer to create state-of-the-art models for a wide range of tasks, such as question answering and language inference, without substantial task-specific architecture modifications.",
    "BERT is conceptually simple and empirically powerful.",
    "It obtains new state-of-the-art results on eleven natural language processing tasks, including pushing the GLUE benchmark to 80.4% (7.6% absolute improvement), MultiNLI accuracy to 86.7 (5.6% absolute improvement) and the SQuAD v1.1 question answering Test F1 to 93.2 (1.5% absolute improvement), outperforming human performance by 2.0%.",
]

BERT_V2 = [
    "We introduce a new language representation model called BERT, which stands for Bidirectional Encoder Representations from Transformers.",
    "Unlike recent language representation models, BERT is designed to pre-train deep bidirectional representations from unlabeled text by jointly conditioning on both left and right context in all layers.",
    "As a result, the pre-trained BERT model can be fine-tuned with just one additional output layer to create state-of-the-art models for a wide range of tasks, such as question answering and language inference, without substantial task-specific architecture modifications.",
    "BERT is conceptually simple and empirically powerful.",
    "It obtains new state-of-the-art results on eleven natural language processing tasks, including pushing the GLUE score to 80.5% (7.7% point absolute improvement), MultiNLI accuracy to 86.7% (4.6% absolute improvement), SQuAD v1.1 question answering Test F1 to 93.2 (1.5 point absolute improvement) and SQuAD v2.0 Test F1 to 83.1 (5.1 point absolute improvement).",
]

RFC_9110 = [
    "This document updates RFC 3864 and obsoletes RFCs 2818, 7231, 7232, 7233, 7235, 7538, 7615, 7694, and portions of 7230.",
    'The "Content-Type" header field indicates the media type of the associated representation: either the representation enclosed in the message content or the selected representation, as determined by the message semantics. The indicated media type defines both the data format and how that data is intended to be processed by a recipient, within the scope of the received message semantics, after any content codings indicated by Content-Encoding are decoded.',
    'The GET method requests transfer of a current selected representation for the target resource. A successful response reflects the quality of "sameness" identified by the target URI (Section 1.2.2 of [URI]). Hence, retrieving identifiable information via HTTP is usually performed by making a GET request on an identifier associated with the potential for providing that information in a 200 (OK) response.',
    "The HEAD method is identical to GET except that the server MUST NOT send content in the response. HEAD is used to obtain metadata about the selected representation without transferring its representation data, often for the sake of testing hypertext links or finding recent modifications.",
    "A server MAY send a Content-Length header field in a response to a HEAD request (Section 9.3.2); a server MUST NOT send Content-Length in such a response unless its field value equals the decimal number of octets that would have been sent in the content of a response if the same request had used the GET method.",
    "The POST method requests that the target resource process the representation enclosed in the request according to the resource's own specific semantics. For example, POST is used for the following functions (among others):",
]

RFC_7231 = [
    'The "Content-Type" header field indicates the media type of the associated representation: either the representation enclosed in the message payload or the selected representation, as determined by the message semantics. The indicated media type defines both the data format and how that data is intended to be processed by a recipient, within the scope of the received message semantics, after any content codings indicated by Content-Encoding are decoded.',
    "The GET method requests transfer of a current selected representation for the target resource. GET is the primary mechanism of information retrieval and the focus of almost all performance optimizations. Hence, when people speak of retrieving some identifiable information via HTTP, they are generally referring to making a GET request.",
    "The HEAD method is identical to GET except that the server MUST NOT send a message body in the response (i.e., the response terminates at the end of the header section). The server SHOULD send the same header fields in response to a HEAD request as it would have sent if the request had been a GET, except that the payload header fields (Section 3.3) MAY be omitted. This method can be used for obtaining metadata about the selected representation without transferring the representation data and is often used for testing hypertext links for validity, accessibility, and recent modification.",
    "The POST method requests that the target resource process the representation enclosed in the request according to the resource's own specific semantics. For example, POST is used for the following functions (among others):",
]

RFC_7230 = [
    "request-line = method SP request-target SP HTTP-version CRLF",
    "A server MAY send a Content-Length header field in a response to a HEAD request (Section 4.3.2 of [RFC7231]); a server MUST NOT send Content-Length in such a response unless its field-value equals the decimal number of octets that would have been sent in the payload body of a response if the same request had used the GET method.",
]

RFC_3864 = [
    'o A Permanent Message Header Field Registry, intended for headers defined in IETF standards-track documents, those that have achieved a comparable level of community review, or are generally recognized to be in widespread use. The assignment policy for such registration is "Specification Required", as defined by RFC 2434 [3], where the specification must be published in an RFC (standards-track, experimental, informational or historic), or as an "Open Standard" in the sense of RFC 2026, section 7 [1].',
    'o A Provisional Message Header Field Repository, intended for any header field proposed by any developer, without making any claim about its usefulness or the quality of its definition. The policy for recording these is "Private Use", per RFC 2434 [3].',
]


def _ingest(home, doc_id, revision, paragraphs):
    store = SourceStore(home)
    objects = home / "objects"
    objects.mkdir(exist_ok=True)
    raw = "\n\n".join(paragraphs).encode("utf-8")
    digest = sha256(raw).hexdigest()
    (objects / digest).write_bytes(raw)
    event = {
        "schema": "source/1",
        "source_id": "public",
        "doc_id": doc_id,
        "revision": revision,
        "operation": "upsert",
        "media_type": "text/plain",
        "sha256": digest,
    }
    res = store.ingest(Event.parse(event), objects)
    assert res == "applied", res
    return store


def _refs(store, doc_id, query, count):
    hit = next(r["ref"] for r in store.search(query, limit=50)["results"] if r["doc_id"] == doc_id)
    passages = store.read(hit, limit=20)["passages"]
    assert len(passages) == count
    return [p["ref"] for p in passages]


def _run_case(home, store, token, name, old_refs, claim_ids, relation, target, scope, published_old, published_new):
    manifest = {
        "items": [{"ref": r} for r in old_refs],
        "claims": [{"id": cid, "requires": [idx]} for idx, cid in enumerate(claim_ids)],
    }
    project = editions.run(
        home,
        "pin",
        {"name": name, "reviewer": "owner", "published": published_old, "report": manifest},
    )["project"]
    editions.run(
        home,
        "select",
        {
            "project": project,
            "expected": 1,
            "reviewer": "owner",
            "relation": relation,
            "target": target,
            "scope": scope,
            "published": published_new,
            "effective_from": published_new,
            "effective_until": None,
        },
    )
    compared = editions.compare(home, token, {"project": project, "as_of": "2026-01-01"})
    review_map = {r["id"]: r["priority"] for r in compared["review"]}
    rows = []
    for idx, item in enumerate(compared["items"]):
        cid = claim_ids[idx]
        candidate_text = store.resolve(item["candidate"])["text"] if "candidate" in item else None
        rows.append(
            {
                "id": cid,
                "relation": relation,
                "priority": review_map.get(cid, "ok"),
                "change": item["change"],
                "numbers_changed": bool(item.get("numbers_changed")),
                "new": candidate_text,
            }
        )
    return rows


def states(home):
    # Track 1: HTTP RFC 9110 vs RFC 7231 / RFC 7230 / RFC 3864
    store = _ingest(home, "rfc9110", 1, RFC_9110)
    _ingest(home, "rfc7231", 1, RFC_7231)
    _ingest(home, "rfc7230", 1, RFC_7230)
    _ingest(home, "rfc3864", 1, RFC_3864)
    basis = _refs(store, "rfc9110", "obsoletes 7231 7230", len(RFC_9110))[0]
    grant_rfc = access.grant(home, "rfc-reader", "public", documents=["rfc9110", "rfc7231", "rfc7230", "rfc3864"])

    r7231_refs = _refs(store, "rfc7231", "Content-Type", len(RFC_7231))
    r7230_refs = _refs(store, "rfc7230", "request-line", len(RFC_7230))
    r3864_refs = _refs(store, "rfc3864", "Registry", len(RFC_3864))

    rfc_rows = []
    rfc_old = []
    for old_texts, refs, ids, rel, scope, pub in (
        (RFC_7231, r7231_refs, ["rfc7231-content-type", "rfc7231-get", "rfc7231-head", "rfc7231-post"], "supersedes", [0, 1, 2, 3], "2014-06-30"),
        (RFC_7230, r7230_refs, ["rfc7230-request-line", "rfc7230-head-length"], "partial", [1], "2014-06-30"),
        (RFC_3864, r3864_refs, ["rfc3864-permanent", "rfc3864-provisional"], "updates", [0, 1], "2004-09-30"),
    ):
        rfc_old.extend(old_texts)
        rfc_rows.extend(
            _run_case(home, store, grant_rfc["token"], rel, refs, ids, rel, basis, scope, pub, "2022-06-30")
        )

    # Track 2: BERT arXiv:1810.04805 v1 -> v2
    _ingest(home, "bert-1810.04805", 1, BERT_V1)
    grant_bert = access.grant(home, "bert-reader", "public", documents=["bert-1810.04805"])
    bert_v1_refs = _refs(store, "bert-1810.04805", "BERT", len(BERT_V1))
    manifest_bert = {
        "items": [{"ref": r} for r in bert_v1_refs],
        "claims": [{"id": f"bert-s{i}", "requires": [i]} for i in range(len(BERT_V1))],
    }
    bert_project = editions.run(
        home,
        "pin",
        {"name": "bert", "reviewer": "owner", "published": "2018-10-11", "report": manifest_bert},
    )["project"]
    _ingest(home, "bert-1810.04805", 2, BERT_V2)
    bert_v2_target = _refs(store, "bert-1810.04805", "GLUE", len(BERT_V2))[4]
    editions.run(
        home,
        "select",
        {
            "project": bert_project,
            "expected": 1,
            "reviewer": "owner",
            "relation": "revision",
            "target": bert_v2_target,
            "scope": list(range(len(BERT_V1))),
            "published": "2019-05-24",
            "effective_from": "2019-05-24",
            "effective_until": None,
        },
    )
    bert_cmp = editions.compare(home, grant_bert["token"], {"project": bert_project, "as_of": "2026-01-01"})
    bert_review = {r["id"]: r["priority"] for r in bert_cmp["review"]}
    bert_rows = []
    for idx, item in enumerate(bert_cmp["items"]):
        cid = f"bert-s{idx}"
        cand = store.resolve(item["candidate"])["text"] if "candidate" in item else None
        bert_rows.append(
            {
                "id": cid,
                "relation": "revision",
                "priority": bert_review.get(cid, "ok"),
                "change": item["change"],
                "numbers_changed": bool(item.get("numbers_changed")),
                "new": cand,
            }
        )

    return {
        "tracks": [
            {"id": "rfc9110", "old": rfc_old, "rows": rfc_rows},
            {"id": "bert", "old": list(BERT_V1), "rows": bert_rows},
        ]
    }


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        data = states(Path(tmp))
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    page = ROOT / "docs/showcase.html"
    if "--check-page" in sys.argv or "--refresh" in sys.argv:
        before, rest = page.read_text(encoding="utf8").split("const fixture = ", 1)
        stored, after = rest.split(";\n", 1)
        if "--refresh" in sys.argv:
            page.write_text(before + "const fixture = " + encoded + ";\n" + after, encoding="utf8")
        elif encoded != stored:
            raise SystemExit("docs/showcase.html is stale; run python3 examples/public_editions.py --refresh")
    rfc = data["tracks"][0]["rows"]
    bert = data["tracks"][1]["rows"]
    assert [r["change"] for r in rfc] == ["changed", "changed", "changed", "moved", "none", "changed", "unmatched", "unmatched"]
    assert [r["change"] for r in bert] == ["identical", "changed", "changed", "identical", "changed"]
    assert [i for i, r in enumerate(bert) if r["numbers_changed"]] == [4]
    print("Verified HTTP RFC 9110 (8 claims) and BERT arXiv:1810.04805 v1->v2 (5 claims) in SQLite.")
