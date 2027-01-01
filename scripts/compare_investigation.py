"""Merge paired benchmark runs, rejecting changed samples and baseline rankings."""
import json
from pathlib import Path
import sys

from bench_investigation import ROOT, digest, score

PINS = json.loads((ROOT / "scripts/investigation_baseline.json").read_bytes())


def compare(name, folder):
    def read(tag):
        return json.loads((folder / f"{name}-{tag}.json").read_bytes())

    old, new = read("old"), read("new")
    if digest(json.dumps(old["rows"], sort_keys=True).encode()) != PINS[name]:
        raise ValueError(f"baseline drift in {name}")
    rows = []
    for a, b in zip(old["rows"], new["rows"], strict=True):
        left, right = a.pop("results"), b.pop("results")
        if a != b or left.keys() & right.keys():
            raise ValueError(f"unpaired results in {name}")
        rows.append(dict(**a, results={**left, **right}))
    summary = score(rows)
    if name == "raw5":
        summary["common"] = score([r for r in rows if r["id"] != "email_dmarc"])
    return dict(old=old["source"], new=new["source"], summary=summary,
                median_ms={**old["median_ms"], **new["median_ms"]}, rows=rows)


def report(folder):
    runs = {name: compare(name, folder) for name in PINS}
    if len({(r["old"], r["new"]) for r in runs.values()}) != 1:
        raise ValueError("mixed source fingerprints")
    # One JSON line per case makes diffs readable. Do not redistribute source text.
    lines = []
    for name, run in runs.items():
        rows = run.pop("rows")
        head = json.dumps(run, sort_keys=True, indent=2).removesuffix("\n}")
        body = ",\n".join("    " + json.dumps(r, sort_keys=True, separators=(",", ":")) for r in rows)
        lines.append(f'"{name}": {head},\n  "rows": [\n{body}\n  ]\n}}')
    return "{\n" + ",\n".join(lines) + "\n}\n"


if __name__ == "__main__":
    sys.stdout.write(report(Path(sys.argv[1])))
