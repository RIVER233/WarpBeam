# First-use walkthrough · 0.1.0rc1

[Archive · 历史资料](../README.md#archive) · [Setup](../setup.md) · [常见问题](../faq.zh-CN.md)

The numbers below describe an earlier build. For the current first run see [the report example](../guides/reports.md).

This walkthrough runs offline from an installed wheel alone, outside any Git
checkout. All documents are fictional. Commands use `--pretty` for readable
UTF-8 terminal output; omit `--pretty` for compact single-line JSON in scripts.

## Option A · One-command walkthrough (wheel-only, < 0.2 s)

Verify installation and run the complete revision, withdrawal and ranking story
in a disposable temporary home without touching `WARPBEAM_HOME`:

```sh
warpbeam --version
warpbeam --pretty doctor
warpbeam --pretty demo --walkthrough
```

Measured local run on Linux (CPython 3.13, SQLite 3.51, basic wheel):

- Wheel install (offline `--no-index --no-deps`): ~0.4 s
- `warpbeam --pretty demo --walkthrough`: **163.9 ms** total
  - `init`: 16.2 ms — indexes fictional corpus, finds `EF-204` (`42 MPa`)
  - `replace`: 2.7 ms — applies rev 2 (`46 MPa`), confirms rev 1 ref returns exact `409 stale` without replacement text
  - `withdraw`: 2.7 ms — applies rev 3 tombstone, confirms `EF-204` returns 0 hits while `混凝土` still resolves `EF-2040` (`58 MPa`)
  - `ranking`: 138.6 ms — runs 6-mode paired comparison (`9` answerable, `3` unanswerable, `0` false hits)

Excerpt of the `steps` and `ranking.regression_example` fields:

```json
{
  "schema": "walkthrough/1",
  "version": "0.1.0rc1",
  "steps": [
    {
      "step": "init",
      "doc_id": "EF-204",
      "revision": 1,
      "text": "Fictional report EF-204. Specimen strength: 42 MPa."
    },
    {
      "step": "replace",
      "doc_id": "EF-204",
      "revision": 2,
      "text": "Fictional report EF-204. Specimen strength: 46 MPa.",
      "previous_ref_resolve": {
        "http_status": 409,
        "schema": "resolve/1",
        "status": "stale"
      }
    },
    {
      "step": "withdraw",
      "ef204_hits": 0,
      "previous_ref_resolve": {
        "http_status": 409,
        "schema": "resolve/1",
        "status": "stale"
      },
      "remaining_han_hit": {
        "doc_id": "EF-2040",
        "revision": 1,
        "snippet": "虚构试验 EF-2040，混凝土试件抗压强度为 58 MPa。"
      }
    }
  ],
  "ranking": {
    "regression_example": {
      "id": "han",
      "query": "混凝土",
      "gold_doc": "EF-2040",
      "lexical_rank": 1,
      "h2_rank": 2,
      "h2_top_doc": "FX-7",
      "h2_recall10": 1.0,
      "lexical_ndcg10": 1.0,
      "h2_ndcg10": 0.6309297535714575
    }
  }
}
```

Why this matters: under `h2`, `h3` and `semantic`, skipping FTS5 on the Chinese
query `"混凝土"` lets an English `concrete` passage (`FX-7`) outrank the
Chinese specimen (`EF-2040`). `Recall@10` stays `1.000`, hiding the drop from
rank 1 to rank 2 (`nDCG@10` drops from `1.000` to `0.631`). See
[ADR 004](../decisions/004-ranking.md).

## Option B · Step-by-step interactive replay (wheel-only)

Export the wheel-bundled `source/1` manifests and content-addressed objects
into a fresh directory, then drive each state transition manually:

```sh
export WARPBEAM_HOME="$(mktemp -d)"
DEMO_FILES="$(mktemp -d)"

warpbeam --pretty demo --export "$DEMO_FILES"
warpbeam --pretty demo
ref=$(warpbeam search "EF-204" | python -c 'import json,sys; print(json.load(sys.stdin)["results"][0]["ref"])')
warpbeam --pretty resolve "$ref"

# Replace revision 1 (42 MPa) with revision 2 (46 MPa)
warpbeam --pretty ingest "$DEMO_FILES/2-upsert.json"
warpbeam --pretty search "EF-204"
warpbeam --pretty resolve "$ref"   # exit 5, 409 stale, no 46 MPa text leaked

# Withdraw revision 3; EF-204 disappears while EF-2040 remains searchable
warpbeam --pretty source apply "$DEMO_FILES/3-withdraw.json"
warpbeam --pretty search "EF-204"  # empty results
warpbeam --pretty search "混凝土"   # readable UTF-8 Chinese snippet for EF-2040
```

## Act 3 · Scoped agent grants and competing proposals

Demonstrate document-scoped isolation, owner review and conflict resolution in
one terminal (requires loopback `127.0.0.1` only):

```sh
export WARPBEAM_HOME="$(mktemp -d)"
warpbeam demo >/dev/null

# Issue two manager grants restricted strictly to EF-204 (no direct writes)
TOKEN_A=$(warpbeam access grant curator-a --domain lab --role manager --doc EF-204 |
  python -c 'import json,sys; print(json.load(sys.stdin)["token"])')
TOKEN_B=$(warpbeam access grant curator-b --domain lab --role manager --doc EF-204 |
  python -c 'import json,sys; print(json.load(sys.stdin)["token"])')

# Start loopback HTTP on an ephemeral port
warpbeam serve --port 0 >"$WARPBEAM_HOME/server.json" &
SERVER_PID=$!
sleep 0.2
PORT=$(python -c 'import json,os; print(json.load(open(os.environ["WARPBEAM_HOME"]+"/server.json"))["port"])')

# Both managers submit proposals for revision 1 in sequence; both enter the review queue (HTTP 202)
REQ_A=$(printf 'Authorization: Bearer %s\n' "$TOKEN_A" | curl -s -H @- --noproxy '*' \
  -H 'Content-Type: application/json' \
  -d '{"doc_id":"EF-204","expected_revision":1,"text":"Fictional report EF-204. Specimen strength: 45 MPa.\n"}' \
  "http://127.0.0.1:$PORT/v1/update" | python -c 'import json,sys; print(json.load(sys.stdin)["id"])')
REQ_B=$(printf 'Authorization: Bearer %s\n' "$TOKEN_B" | curl -s -H @- --noproxy '*' \
  -H 'Content-Type: application/json' \
  -d '{"doc_id":"EF-204","expected_revision":1}' \
  "http://127.0.0.1:$PORT/v1/withdraw" | python -c 'import json,sys; print(json.load(sys.stdin)["id"])')

# Owner inspects queue, approves A; B automatically transitions to conflict
warpbeam --pretty access pending
warpbeam --pretty access approve "$REQ_A"
warpbeam --pretty access approve "$REQ_B"   # exit 5, {"error": "conflict"}
warpbeam --pretty access audit

kill "$SERVER_PID" 2>/dev/null || true
```

## Bring your own local file

The owner accepts manifests from trusted producers through the
closed `source/1` manifest contract. To ingest your own local `.txt` (or `.pdf`
when installed with `.[pdf]`), hash the file into `objects/<sha256>` and write
a manifest:

```sh
python - "$MY_FILE" <<'PY'
import hashlib, json, pathlib, sys
src = pathlib.Path(sys.argv[1])
data = src.read_bytes()
sha = hashlib.sha256(data).hexdigest()
stage = pathlib.Path("staged")
(stage / "objects").mkdir(parents=True, exist_ok=True)
(stage / "objects" / sha).write_bytes(data)
media = "application/pdf" if src.suffix.lower() == ".pdf" else "text/plain"
manifest = {"schema": "source/1", "source_id": "notes", "doc_id": src.stem,
            "revision": 1, "operation": "upsert", "media_type": media, "sha256": sha}
(stage / "event.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
PY
warpbeam --pretty ingest staged/event.json
```

See [source contract](../reference/source.md) for revision ordering and withdrawal rules.
