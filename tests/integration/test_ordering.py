import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

from warpbeam.contracts import Event, SourceError
from warpbeam.store import SourceStore

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


class OrderingTest(unittest.TestCase):
    def test_two_writers_cannot_lower_head(self):
        with tempfile.TemporaryDirectory() as td:
            store = SourceStore(Path(td))
            ready = Barrier(2)

            def writer(name):
                event = Event.load(EXAMPLES / name)
                ready.wait(timeout=5)
                try:
                    return store.apply(event, EXAMPLES / "objects")
                except SourceError as exc:
                    return str(exc)

            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = list(pool.map(writer, ["2-upsert.json", "3-withdraw.json"]))
            self.assertIn(outcomes, [["applied", "applied"], ["stale", "applied"]])
            with closing(sqlite3.connect(Path(td) / "sources.sqlite")) as db:
                event, payload = db.execute("SELECT event, payload FROM heads").fetchone()
                self.assertEqual(json.loads(event)["revision"], 3)
                self.assertIsNone(payload)
