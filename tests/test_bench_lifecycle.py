"""No network or model weights required for the lifecycle runner's regressions."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

paths = sys.path[:]
try:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import bench_lifecycle as bench
    import lifecycle_cases as corpus
finally:
    sys.path[:] = paths


class Lifecycle(unittest.TestCase):
    def test_published_scores_and_pairing(self):
        saved = json.loads((bench.ROOT / "docs/benchmarks/lifecycle.json").read_bytes())
        rows = saved["traces"]
        self.assertEqual(bench.summarize(rows), saved["summary"])
        self.assertEqual(len({(r["track"], r["case"]) for r in rows}), len(rows))
        for row in rows:
            for flags in [row["direct"], row["impact"], row["contract"], *row["predicted"].values()]:
                self.assertEqual(len(flags), len(row["ids"]))
                self.assertFalse(set(flags) - {"0", "1"})
        def pairs(track):
            return {r["case"]: (r["ids"], r["impact"]) for r in rows if r["track"] == track}
        self.assertEqual(len(pairs("schema")), 275)
        self.assertEqual(pairs("schema"), pairs("units"))

    def test_source_integrity_and_no_implicit_download(self):
        with TemporaryDirectory() as folder, patch.object(corpus, "urlopen") as remote:
            cache = Path(folder)
            with self.assertRaises(FileNotFoundError):
                corpus.load(cache)
            (cache / next(iter(corpus.SOURCES))).write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "mismatch"):
                corpus.load(cache, download=True)
            remote.assert_not_called()

    def test_contract_impact_and_omitted_dependency(self):
        rows = {case.key: bench.evaluate(case) for case in corpus.controls()}
        for row in rows.values():
            self.assertEqual(row["predicted"]["warpbeam"], row["contract"])
            self.assertEqual(row["predicted"]["sqlite_revision"], row["contract"])
        self.assertEqual(rows["restore"]["contract"], "11011")
        self.assertEqual(rows["restore"]["impact"], "00000")
        self.assertEqual(rows["restore"]["predicted"]["document_bytes"], "00000")
        self.assertEqual(rows["withdraw"]["impact"], "11011")
        self.assertEqual(rows["exception"]["predicted"]["context"], "00000")
        self.assertEqual(rows["missing_edge"]["impact"], "10011")
        self.assertEqual(rows["missing_edge"]["contract"], "11000")
        self.assertEqual(rows["unrelated"]["contract"], "00000")
        self.assertEqual(bench.score(list(rows.values()), "impact", "warpbeam")["fn"], 2)

    def test_schema_scope_and_sibling_dependency(self):
        def source(desc, required):
            obj = dict(properties={"fields": dict(type="string", description=desc),
                                   "x": dict(type="integer")}, required=required)
            stable = dict(properties=dict(a={}, b={}))
            return json.dumps(dict(definitions={"io.k8s.api.lab.v1.Test": obj,
                                                "io.k8s.api.lab.v1.Stable": stable}))
        case, = corpus.schemas({"a.json": source("v1", []), "b.json": source("v2", ["x"])})
        full = bench.evaluate(case)
        units = bench.evaluate(corpus.units(case))
        self.assertEqual(full["ids"], ["fields", "required", "p0", "p1", "peer", "local", "joint"])
        self.assertEqual(full["contract"], "1111011")
        self.assertEqual(full["impact"], "0101011")
        self.assertEqual(full["predicted"]["literal"], "0110011")
        self.assertEqual(full["predicted"]["context"], "0111011")
        self.assertEqual(units["impact"], full["impact"])
        self.assertEqual(units["predicted"]["warpbeam"], "0111011")
        self.assertEqual(units["predicted"]["sqlite_revision"], units["contract"])
        self.assertEqual(bench.score([full], "impact", "literal", direct=True)["fn"], 1)

    def test_undefined_precision_and_recall(self):
        row = bench.evaluate(next(corpus.controls()))
        result = bench.score([row], "impact", "warpbeam")
        self.assertIsNone(result["precision"])
        self.assertIsNone(result["recall"])
        self.assertEqual(result["exact_reports"], 1)
