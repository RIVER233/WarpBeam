"""Small, host-owned knowledge records. Verification confers no trust or access."""
import hashlib
import json
import re

from . import access, audit, inplace, ranges, report
from .contracts import SourceError, identity
from .contracts.evidence import Reference
from .store import SourceStore

PACK = "pack_asset"
AUDIT = "audit_asset"
LIMIT = 48 * 1024
MAX_INT = 2**53 - 1
_ID = {"type": "string", "pattern": "^" + report.ID + "$"}
_NUMBER = {"type": "integer", "minimum": 1, "maximum": MAX_INT}
_HASH = audit.FIELDS["sha256"]
_TEXT = {"type": "string", "minLength": 1}
_LINK = {"id": _ID, "revision": _NUMBER, "sha256": _HASH}


def _record(fields, *optional):
    return {"type": "object", "properties": fields, "additionalProperties": False,
            "required": [key for key in fields if key not in optional]}


def _array(item, minimum=1):
    return {"type": "array", "items": item, "minItems": minimum, "maxItems": audit.LIMIT}


_OBJECT = _record({
    "object": _record({"domain": _TEXT, "doc_id": _TEXT, "revision": _NUMBER, "sha256": _HASH,
                       "size": dict(_NUMBER, minimum=0),
                       "media_type": {"type": "string", "pattern": "^" + inplace.MEDIA_TYPE + "$"}}),
    "selector": _record({"type": {"const": "FragmentSelector"}, "value": _TEXT}),
}, "selector")
_CLAIM = _record({
    "id": _ID, "text": _TEXT, "by": _TEXT, "condition": _TEXT, "unit": _TEXT, "opposes": _ID,
    "requires": dict(_array({"type": "integer", "minimum": 0, "maximum": audit.LIMIT - 1}, 0), uniqueItems=True),
    "depends_on": dict(_array(_ID), uniqueItems=True),
}, "condition", "unit", "opposes", "depends_on")
_DERIVED = _record({
    "inputs": dict(_array({"type": "integer", "minimum": 0, "maximum": audit.LIMIT - 1}), uniqueItems=True),
    "activity": _TEXT, "recipe_sha256": _HASH,
}, "recipe_sha256")
_RESOURCE = _record({
    "ordinal": dict(_NUMBER, minimum=0), "asset_type": _TEXT, "metadata_sha256": _HASH,
    "page": _NUMBER, "provider": _TEXT, "media_sha256": _HASH,
}, "page", "provider", "media_sha256")
_CITATION = dict(audit._ITEMS["items"], properties={**audit.FIELDS, "resource": _RESOURCE, "derived": _DERIVED})
_OBJECT["properties"]["derived"] = _DERIVED
_ANCHOR = _record({**audit.ANCHOR_ITEM["properties"], "derived": _DERIVED}, "derived")
_CONTENT = {"id": _ID, "items": _array({"oneOf": [_CITATION, _OBJECT, _ANCHOR]}), "claims": _array(_CLAIM)}
_SEALED = {**_CONTENT, **_LINK, "schema": {"enum": ["knowledge/1", "knowledge/2", "knowledge/3"]},
           "previous": {"oneOf": [_HASH, {"type": "null"}]}}
SEALED_SCHEMA = _record(_SEALED)
HOSTED_SCHEMA = _record(dict(_SEALED, items=_array({"oneOf": [_CITATION, _ANCHOR]})))
SCHEMAS = (
    dict(name=PACK, description="Use {anchor: anchor/1} from locate_evidence for knowledge/3. "
         "Keep get_resource.asset_item for resources. Add "
         "derived {inputs: [source indexes], activity: method} to an output item. Give zero-based indexes "
         "and/or claim dependencies. Use opposes "
         "for objections and parent {id, revision, sha256} to revise. No source file reads, saving or approval. "
         "Save privately and call audit_asset separately.",
         inputSchema=_record({**_CONTENT, "parent": _record(_LINK)}, "parent"),
         annotations=audit.SCHEMA["annotations"]),
    dict(name=AUDIT, description="Check knowledge/1, /2 or /3 against this reader's sources. Returns issues, "
         "current indexes and transitive review IDs. For knowledge/2 and /3, basis maps claim IDs to all input indexes. "
         "May stream full local objects up to object_mib. "
         "Derivations, selectors and claims are unverified. No network or writes.",
         inputSchema=SEALED_SCHEMA,
         annotations=audit.SCHEMA["annotations"]),
)


def _require(ok, code="invalid_asset"):
    if not ok:
        raise SourceError(code)


def _string(value, pattern=None):
    return isinstance(value, str) and value.strip() and (not pattern or re.fullmatch(pattern, value))


def _validate_item(item):
    _require(isinstance(item, dict))
    item = dict(item)
    item.pop("derived", None)
    if "anchor" in item:
        _require(audit.valid_citation(item))
        _require(max(item["anchor"][k] for k in ("revision", "end")) <= MAX_INT)
        return
    if "ref" in item:
        if "resource" in item:
            pin = item.pop("resource")
            _require(isinstance(pin, dict) and pin.keys() <= _RESOURCE["properties"].keys()
                     and type(pin.get("ordinal")) is int and 0 <= pin["ordinal"] <= MAX_INT
                     and type(pin.get("page", 1)) is int and 1 <= pin.get("page", 1) <= MAX_INT
                     and _string(pin.get("metadata_sha256"), "[a-f0-9]{64}"))
            identity(pin.get("asset_type"))
            if "provider" in pin:
                identity(pin["provider"])
            if "media_sha256" in pin:
                _require(_string(pin["media_sha256"], "[a-f0-9]{64}"))
        _require(audit._valid(item) and item.get("end", 0) <= MAX_INT)
        ranges.source_pin(item)
        return
    _require(item.keys() in ({"object"}, {"object", "selector"}))
    pin = item["object"]
    inplace.validate_pin(pin)
    _require(max(pin["size"], pin["revision"]) <= MAX_INT)
    if "selector" in item:
        sel = item["selector"]
        _require(isinstance(sel, dict) and sel.keys() == {"type", "value"}
                 and sel["type"] == "FragmentSelector" and _string(sel["value"]))


def _indexes(indexes, size):
    _require(isinstance(indexes, list) and len(indexes) <= size
             and all(type(i) is int and 0 <= i < size for i in indexes)
             and len(set(indexes)) == len(indexes))


def _schema(items):
    _require(isinstance(items, list) and all(isinstance(item, dict) for item in items))
    if any("anchor" in item for item in items):
        return "knowledge/3"
    if any("derived" in item or "resource" in item for item in items):
        return "knowledge/2"
    return "knowledge/1"


def _dependencies(asset):
    items, claims = asset["items"], asset["claims"]
    for rows in (items, claims):
        _require(isinstance(rows, list) and 1 <= len(rows) <= audit.LIMIT)
    inputs = {}
    for i, item in enumerate(items):
        _validate_item(item)
        inputs[i] = []
        if "derived" in item:
            step = item["derived"]
            _require(isinstance(step, dict) and step.keys() <= _DERIVED["properties"].keys()
                     and _string(step.get("activity")) and step.get("inputs"))
            if "recipe_sha256" in step:
                _require(_string(step["recipe_sha256"], "[a-f0-9]{64}"))
            _indexes(step["inputs"], len(items))
            inputs[i] = step["inputs"]
    ancestors = {}
    for i in report.dependency_order(inputs):
        ancestors[i] = {i}
        for parent in inputs[i]:
            ancestors[i].update(ancestors[parent])
    for row in claims:
        _require(isinstance(row, dict) and row.keys() <= _CLAIM["properties"].keys()
                 and all(_string(row.get(k)) for k in ("text", "by"))
                 and all(_string(row[k]) for k in ("condition", "unit") if k in row))
    basis = report.claim_basis(claims, len(items), ancestors=ancestors, error="invalid_asset")
    for row in claims:
        if "opposes" in row:
            target = row["opposes"]
            _require(_string(target, report.ID) and target in basis and target != row["id"])
    return ancestors, basis


def _bytes(value):
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    except (TypeError, ValueError, RecursionError):
        raise SourceError("invalid_asset") from None
    _require(len(raw) <= LIMIT, "asset_too_large")
    return raw


def _validate(asset):
    _require(isinstance(asset, dict) and asset.keys() == {*_CONTENT, *_LINK, "schema", "previous"}
             and asset["schema"] == _schema(asset["items"]) and _string(asset["id"], report.ID)
             and type(asset["revision"]) is int and 1 <= asset["revision"] <= MAX_INT)
    _require(asset["previous"] is None if asset["revision"] == 1 else _string(asset["previous"], "[a-f0-9]{64}"))
    _bytes(asset)
    order = _dependencies(asset)
    payload = {k: v for k, v in asset.items() if k != "sha256"}
    _require(asset["sha256"] == hashlib.sha256(_bytes(payload)).hexdigest(), "asset_mismatch")
    return order


def dumps(asset):
    """Return the verified knowledge record as compact UTF-8 JSON."""
    _validate(asset)
    return _bytes(asset)


def loads(raw):
    """Read one UTF-8 record, rejecting duplicate fields before integrity checks."""
    return _decode(raw)[0]


def _decode(raw):
    from .service import decode, MAX_FRAME

    _require(isinstance(raw, bytes) and len(raw) <= MAX_FRAME)
    try:
        asset = decode(raw)
    except (ValueError, RecursionError):
        raise SourceError("invalid_asset") from None
    return asset, _validate(asset)


def link(asset):
    """Verify a local record and return its portable revision pointer."""
    _validate(asset)
    return {key: asset[key] for key in _LINK}


def revise(asset):
    """Return an independent draft linked to a verified predecessor."""
    parent = link(asset)
    copy = json.loads(_bytes(asset))
    return dict(parent=parent, **{k: copy[k] for k in _CONTENT})


def verify(asset, *, parent=None):
    """Check integrity offline and optionally compare with a trusted predecessor."""
    _validate(asset)
    if parent is not None:
        prior = link(parent)
        _require(asset["id"] == prior["id"] and asset["revision"] == prior["revision"] + 1
                 and asset["previous"] == prior["sha256"], "parent_mismatch")
    return asset["sha256"]


def _pack(args):
    _require(isinstance(args, dict) and args.keys() in (_CONTENT.keys(), {*_CONTENT, "parent"}))
    record = dict(args)
    parent = record.pop("parent", None)
    revision, previous = 1, None
    if "parent" in args:
        _require(isinstance(parent, dict) and parent.keys() == _LINK.keys() and parent["id"] == record["id"]
                 and type(parent["revision"]) is int and 1 <= parent["revision"] < MAX_INT
                 and _string(parent["sha256"], "[a-f0-9]{64}"), "parent_mismatch")
        revision, previous = parent["revision"] + 1, parent["sha256"]
    record.update(schema=_schema(record["items"]), revision=revision, previous=previous)
    record["sha256"] = hashlib.sha256(_bytes(record)).hexdigest()
    return loads(_bytes(record))


def _scope(grant, items):
    _require(grant["role"] == "reader", "denied")
    docs, pins = set(), []
    for item in items:
        if "object" in item:
            _require(grant.get("in_place"), "denied")
            pin = item["object"]
            domain, doc = pin["domain"], pin["doc_id"]
            pins.append(pin)
        else:
            ref = ranges.source_pin(item)
            domain, doc = ref.domain, ref.doc_id
            docs.add(doc)
        _require(domain == grant["domain"], "denied")
        access.check_document(grant["documents"], doc)
    return pins, sorted(docs)


def _review(asset, order, states):
    ancestors, basis = order
    items = asset["items"]
    claims = [row["id"] for row in asset["claims"]]
    broken = {i for i, state in enumerate(states) if state != "current"}
    causes = {i: inputs & broken for i, inputs in ancestors.items()}
    affected = {key: broken.intersection(inputs) for key, inputs in basis.items()}
    result = dict(schema="asset-audit/1", sha256=asset["sha256"], status="needs_review" if broken else "current",
                  current=[i for i in range(len(items)) if not causes[i]],
                  issues=[dict(index=i, status=states[i]) for i in sorted(broken)],
                  review=[dict(id=k, indexes=sorted(affected[k])) for k in claims if affected[k]],
                  unchecked_selectors=[i for i, item in enumerate(items) if "selector" in item])
    if asset["schema"] in ("knowledge/2", "knowledge/3"):
        result.update(schema=asset["schema"].replace("knowledge/", "asset-audit/"),
                      basis=basis,
                      unchecked_derivations=[i for i, item in enumerate(items) if "derived" in item],
                      upstream_review=[dict(index=i, indexes=sorted(causes[i] - {i}))
                                       for i in range(len(items)) if causes[i] - {i}])
    return result


def _resource_pin(source, value):
    from .paper_tools import resource

    try:
        pin, _, _ = resource(source.db, Reference.parse(value), source.ordinals[value], source.pages[value])
        return pin
    except (ValueError, TypeError):
        return None


def run(home, token, action, args, *, session=None):
    _require(action in (PACK, AUDIT))
    asset = _pack(args) if action == PACK else json.loads(_bytes(args))
    connection = session._read_connection() if session is not None else SourceStore(home, readonly=True).connect()
    with connection as db:
        db.execute("BEGIN")
        grant = access.authorize(db, token, allow_files=True)
        if action == PACK:
            _scope(grant, asset["items"])
            return asset
        return _audit_validated(db, grant, asset, _validate(asset))


def _audit_validated(db, grant, asset, order):
    from .graph import _Snapshot

    pins, docs = _scope(grant, asset["items"])
    scoped = dict(grant, documents=docs) if grant.get("in_place") else grant
    with inplace.check_objects(db, grant, pins) as objects, access.read_view(db, scoped) as (view, _):
        return _check(_Snapshot(view), grant, asset, order, objects)


def check_hosted(source, grant, asset):
    order = _validate(asset)
    _scope(grant, asset["items"])
    return _check(source, grant, asset, order, ())


def _check(source, grant, asset, order, objects):
    domain = grant["domain"]
    pending = iter(objects)
    states, resources = [], {}
    anchors = ranges.anchor_states(source.db, asset["items"], grant_id=grant.get("id"))
    for i, item in enumerate(asset["items"]):
        if i in anchors:
            states.append("current" if anchors[i] == "ok" else anchors[i])
        elif "ref" in item:
            passage = audit.verified_passage(source, item["ref"], domain)
            status = audit.item_status(passage, item)
            if status == "ok" and "resource" in item:
                value = item["ref"]
                if value not in resources:
                    resources[value] = _resource_pin(source, value)
                if resources[value] is None:
                    status = "resource_unavailable"
                elif resources[value] != item["resource"]:
                    status = "resource_changed"
            states.append("current" if status == "ok" else status)
        else:
            states.append(next(pending))
    return _review(asset, order, states)
