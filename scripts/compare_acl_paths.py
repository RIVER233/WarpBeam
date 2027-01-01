"""Pair old and trial runs without redistributing source text."""
import json
from pathlib import Path
import sys

from bench_acl_paths import digest, score


def merge(folder, name, pin):
    def read(tag):
        return json.loads((folder / f"{name}-{tag}.json").read_bytes())

    old, new = read("old"), read("new")
    if digest(old["rows"]) != pin:
        raise ValueError("baseline drift")
    rows = []
    for a, b in zip(old["rows"], new["rows"], strict=True):
        left, right = a.pop("methods"), b.pop("methods")
        if a != b or left.keys() & right.keys():
            raise ValueError("unpaired cases")
        if left["zero"]["docs"] != right["text"]["docs"]:
            raise ValueError("text ranking drift")
        if right["text"]["paths"] != right["linked"]["paths"]:
            raise ValueError("document ranking influenced paths")
        rows.append(dict(**a, methods={**left, **right}))
    summary = {role: {m: score(rows, role, m) for m in rows[0]["methods"]} for role in ("seed", "control")}
    return dict(old=old["source"], new=new["source"], summary=summary,
                median_ms={**old["median_ms"], **new["median_ms"]}, rows=rows)


def report(folder):
    pins = json.loads(Path(__file__).with_name("acl_baseline.json").read_bytes())
    runs = {k: merge(folder, k, pin) for k, pin in pins.items()}
    if len({(r["old"], r["new"]) for r in runs.values()}) != 1:
        raise ValueError("mixed implementations")
    lines = []
    for name, run in runs.items():
        rows = run.pop("rows")
        header = json.dumps(run, sort_keys=True, indent=2).removesuffix("\n}")
        body = ",\n".join("    " + json.dumps(r, sort_keys=True, separators=(",", ":")) for r in rows)
        lines.append(f'"{name}": {header},\n  "rows": [\n{body}\n  ]\n}}')
    return "{\n" + ",\n".join(lines) + "\n}\n"


if __name__ == "__main__":
    sys.stdout.write(report(Path(sys.argv[1])))
