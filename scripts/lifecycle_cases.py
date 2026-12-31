"""Frozen real-document sources, claim definitions and separately labelled controls."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
SOURCES = json.loads((HERE / "lifecycle_sources.json").read_bytes())
PROSE = json.loads((HERE / "lifecycle_prose.json").read_bytes())


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load(cache, download=False):
    """Use only exact bytes. No network by default, including after a hash mismatch."""
    data = {}
    for name, spec in SOURCES.items():
        path = cache / name
        fetch = download and not path.exists()
        if fetch:
            with urlopen(spec["url"], timeout=60) as response:
                raw = response.read(10_000_001)
        elif path.is_file():
            raw = path.read_bytes()
        else:
            raise FileNotFoundError(f"{name} missing. Use --download once or supply --cache.")
        if sha(raw) != spec["sha256"]:
            raise ValueError(f"source mismatch: {name}")
        if fetch:
            cache.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as f:
                f.write(raw)
        data[name] = raw.decode("utf-8")
    return data


@dataclass(frozen=True)
class Case:
    track: str
    family: str
    key: str
    original: dict       # document -> full text
    events: list         # ordered (document, replacement or None for withdrawal)
    evidence: list       # (document, exact quote, optional schema field key)
    claims: list         # declared report/2 graph
    changed: set         # independently labelled direct claim IDs
    omitted: bool = False


def direct(name, i):
    return dict(id=name, requires=[i])


def derived(name, *parents):
    return dict(id=name, requires=[], depends_on=list(parents))


def compact(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def render(schema):
    """Lossless definition projection with explicit indexes for two set claims."""
    props = schema["properties"]
    lines = ["Fields " + compact(sorted(props)), "Required " + compact(sorted(schema.get("required", []))),
             "Other " + compact({k: v for k, v in schema.items() if k != "properties"})]
    lines += ["Field " + k + " " + compact(props[k]) for k in sorted(props)]
    return "\n\n".join(lines)


def declaration(obj, key):
    # This proposition concerns the local declaration, including extensions and
    # required membership. No transitive $ref expansion or runtime inference.
    if key not in obj["properties"]:
        return None
    attributes = obj["properties"][key].copy()
    attributes.pop("description", None)
    return attributes, key in obj.get("required", [])


def schemas(data):
    versions = sorted(k for k in data if k.endswith(".json"))
    for a, b in zip(versions, versions[1:]):
        old, new = [json.loads(data[k])["definitions"] for k in (a, b)]
        keys = sorted(k for k in old.keys() & new.keys() if k.startswith("io.k8s.api.")
                      and ".v1." in k and len(old[k].get("properties", {})) >= 2)
        stable = [k for k in keys if old[k] == new[k]]
        for j, k in enumerate(k for k in keys if old[k] != new[k]):
            x, y = old[k], new[k]
            peer = stable[j % len(stable)]
            docs = dict(main=render(x), peer=render(old[peer]))
            lines = docs["main"].split("\n\n")
            evidence = [("main", lines[0], None), ("main", lines[1], None)]
            claims = [direct("fields", 0), direct("required", 1)]
            changed = set()
            if x["properties"].keys() != y["properties"].keys():
                changed.add("fields")
            if set(x.get("required", [])) != set(y.get("required", [])):
                changed.add("required")
            for i, field in enumerate(sorted(x["properties"])):
                name = f"p{i}"
                claims.append(direct(name, len(evidence)))
                evidence.append(("main", lines[i+3][:4096], field))
                if declaration(x, field) != declaration(y, field):
                    changed.add(name)
            claims.append(direct("peer", len(evidence)))
            evidence.append(("peer", docs["peer"].split("\n\n")[0], None))
            claims.extend([derived("local", *(c["id"] for c in claims[:-1])),
                           derived("joint", "local", "peer")])
            yield Case("schema", k, f"{a[:-5]}_{b[:-5]}/{k}/{peer}", docs,
                       [("main", render(y))], evidence, claims, changed)


def units(case):
    """Experimental owner-side projection. Never transfer a parent approval.

    Create each unit at t0. Only issue a new revision for changed unit bytes.
    Include the required flag, since the field object's own bytes omit it.
    """
    def project(text):
        fields, required, _, *lines = text.split("\n\n")
        flags = set(json.loads(required.removeprefix("Required ")))
        parts = {"fields": fields, "required": required}
        for line in lines:
            key = line.split(" ", 2)[1]
            parts["field/" + key] = line + "\nRequired membership " + str(key in flags)
        return parts

    old = project(case.original["main"])
    new = project(case.events[0][1])
    original, events, evidence = {}, [], []
    for index, (doc, quote, field) in enumerate(case.evidence):
        if doc == "peer":
            original[doc] = case.original[doc]
        else:
            name = "field/" + field if field is not None else ("fields", "required")[index]
            doc = "unit" + sha(name.encode())[:24]
            original[doc] = old[name]
            if old[name] != new.get(name):
                events.append((doc, new.get(name)))
        evidence.append((doc, quote, None))
    return Case("units", case.family, case.key, original, events, evidence, case.claims, case.changed)


def prose(data):
    for name, labels in PROSE.items():
        a, b = [data[f"v{v}.0-{name}.rst"] for v in ("3.10", "3.14")]
        evidence, claims, changed = [], [], set()
        for i, (start, before, after, affected, _) in enumerate(labels):
            if a.count(start) != 1 or b.count(start) != 1:
                raise ValueError(f"ambiguous directive: {name}/{i}")
            pos = a.index(start)
            end = a.index("\n", a.index(before, pos) + len(before))
            new_pos = b.index(start)
            if after not in " ".join(b[new_pos:new_pos+3200].split()) or end-pos > 4096:
                raise ValueError(f"check witnesses: {name}/{i}")
            evidence.append(("main", a[pos:end], None))
            claims.append(direct(f"p{i}", i))
            if affected:
                changed.add(f"p{i}")
        claims.append(derived("summary", *(c["id"] for c in claims)))
        yield Case("prose", name, name, dict(main=a), [("main", b)], evidence, claims, changed)


def controls():
    spec = "延迟上限 5 ms。\n\n功耗上限 10 W。"
    docs = dict(main=spec, trial="实测延迟 4 ms。", note="试验编号 A。")
    evidence = [("main", "延迟上限 5 ms。", None), ("main", "功耗上限 10 W。", None),
                ("trial", "实测延迟 4 ms。", None)]
    revised = spec.replace("5 ms", "3 ms")
    for key, events, changed in [
        ("noop", [], []),
        ("unrelated", [("note", "试验编号 B。")], []),
        ("moved", [("main", "功耗上限 10 W。\n\n延迟上限 5 ms。")], []),
        ("new_revision", [("main", spec)], []),
        ("number", [("main", revised)], ["limit"]),
        ("exception", [("main", spec + "\n\n例外：本次试验改用 3 ms 延迟上限。")], ["limit"]),
        ("withdraw", [("main", None)], ["limit", "power"]),
        ("restore", [("main", None), ("main", spec)], []),
        ("both", [("main", revised), ("trial", "实测延迟 6 ms。")], ["limit", "trial"]),
        ("missing_edge", [("main", revised)], ["limit"]),
    ]:
        omitted = key == "missing_edge"
        claims = [direct("limit", 0), direct("power", 1), direct("trial", 2),
                  derived("fit", "trial") if omitted else derived("fit", "limit", "trial"),
                  derived("summary", "fit", "trial")]
        yield Case("omission" if omitted else "control", "lab", key, docs, events,
                   evidence, claims, set(changed), omitted)
