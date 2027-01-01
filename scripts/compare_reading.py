"""Recount paired full-text budget runs and reject unpaired inputs."""
import json
from pathlib import Path
import sys

from bench_reading import digest, score


def pair(folder, name, pin):
    def read(which):
        return json.loads((folder / f"{name}-{which}.json").read_bytes())

    old, new = read("old"), read("new")
    if digest(old["rows"]) != pin:
        raise ValueError("old trace mismatch")
    rows = []
    for a, b in zip(old["rows"], new["rows"], strict=True):
        left, right = a.pop("methods"), b.pop("methods")
        if a != b or left.keys() & right.keys():
            raise ValueError("unpaired cases")
        for field in ("docs", "paths"):
            if not left["docs13"][field] == right["linked7"][field] == right["linked9"][field]:
                raise ValueError("reading budget changed legacy ranking")
            if right["adaptive7"][field] != right["adaptive9"][field]:
                raise ValueError("reading budget changed adaptive ranking")
        if right["adaptive9"]["signal"] != "aligned":
            if right["adaptive9"]["docs"] != left["text"]["docs"] or right["adaptive9"]["paths"]:
                raise ValueError("fallback drift")
        rows.append(dict(**a, methods={**left, **right}))
    scores = {role: {k: score(rows, role, k) for k in rows[0]["methods"]} for role in ("seed", "control")}
    return dict(old=old["source"], new=new["source"], scores=scores, rows=rows)


def report(folder):
    pins = json.loads(Path(__file__).with_name("reading_baseline.json").read_bytes())
    lines = []
    for name, pin in pins.items():
        data = pair(folder, name, pin)
        rows = data.pop("rows")
        head = json.dumps(data, sort_keys=True, indent=2).removesuffix("\n}")
        body = ",\n".join("    " + json.dumps(r, sort_keys=True, separators=(",", ":")) for r in rows)
        lines.append(f'"{name}": {head},\n  "rows": [\n{body}\n  ]\n}}')
    return "{\n" + ",\n".join(lines) + "\n}\n"


if __name__ == "__main__":
    sys.stdout.write(report(Path(sys.argv[1])))
