"""Scoped ranges, revision pins, unique locations and actual stdio replay."""
import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from warpbeam import (WarpBeam, StaleEvidenceError, UnauthorizedError, ValidationError,
                      WarpBeamError, ingestion, mcp, papers, ranges, text_projection)
from warpbeam.contracts import Event
from warpbeam.service import MAX_FRAME, Service
from warpbeam.store import SourceStore, apply_locked

Q = "实验条件保持不变"
BODY = "甲"*920 + Q + "乙"*572


def digest(text):
    return sha256(text.encode()).hexdigest()


def pins(page):
    return {k:page[k] for k in ("snapshot_id", "representation_id")}


class Ranges(unittest.TestCase):
    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home = Path(t.name)
        self.wb = WarpBeam(self.home)
        self.wb.ingest_text("lab", "a", 1, BODY)
        self.grant = self.wb.grant("reader", "lab")
        self.wb.enable_graph(self.grant["id"])
        self.reader = self.enterContext(self.wb.reader(self.grant["token"]))
        hit = self.reader.search(Q)["results"][0]
        self.a, self.b = [p["ref"] for p in self.reader.read(hit["ref"])["passages"]]
        self.edge = dict(doc_id="a", revision=1, subject="A", relation="uses", object="B", quote=Q)

    def replace(self, body, rev):
        self.wb.ingest_text("lab", "a", rev, body)
        self.edge["revision"] = rev
        return self.reader.search(Q)["results"][0]["ref"]

    def test_continuous(self):
        self.assertEqual(self.reader.read_continuous(self.b)["start"], 872)
        for i,n in enumerate((999,1000,1001,8001), 2):
            text = ("一"*n + Q + "😀e\u0301 \r\n\t\n z  ")
            normalized = text.replace("\r\n", "\n")
            ref = self.replace(text, i)
            for limit in (1 if n == 999 else 7, 999, 8000):
                page = self.reader.read_continuous(ref, start=0, limit=limit)
                chunks = []
                while True:
                    chunks.append(page["text"])
                    self.assertEqual(page["text"], normalized[page["start"]:page["end"]])
                    if page["next_start"] is None:
                        break
                    self.assertGreater(page["next_start"], page["start"])
                    page = self.reader.read_continuous(ref, next_start=page["next_start"], limit=limit,
                                                       **pins(page))
                self.assertEqual("".join(chunks), normalized)

    def test_anchors_and_graph(self):
        first = self.reader.locate_evidence(self.a, quote=Q)
        second = self.reader.locate_evidence(self.b, start=48, end=56, sha256=digest(Q))
        self.assertEqual(first, second)
        self.assertEqual(first["anchor"]["start"], 920)
        self.assertEqual(first["citation"]["ref"], self.a)
        self.assertEqual(self.reader.resolve_anchor(first["anchor"])["text"], Q)
        canvas = self.reader.preview_relations([self.edge, self.edge])
        self.assertEqual(len(canvas["links"]), 1)
        self.assertEqual(canvas["issues"], [dict(index=1,reason="duplicate")])
        self.assertEqual(canvas["evidence"]["E1"]["source_ref"], self.a)
        cross = BODY[830:1100]
        result = self.reader.locate_evidence(self.b, scope="document", quote=cross, snapshot_id=first["snapshot_id"],
                                               representation_id=first["anchor"]["representation_id"])
        self.assertIsNone(result["citation"])
        self.assertEqual(self.reader.resolve_anchor(result["anchor"])["text"], cross)
        self.assertFalse(self.reader.preview_relations([dict(self.edge, quote=cross)])["links"])

    def test_true_repeats_and_later_matches(self):
        for i,text in enumerate([BODY[:1000]+"\n\n"+BODY[872:], BODY+"\n\n"+Q, Q+Q], 2):
            ref = self.replace(text,i)
            view = self.reader.read_continuous(ref,start=0)
            with self.assertRaisesRegex(ValidationError, "ambiguous_quote"):
                self.reader.locate_evidence(ref,quote=Q,scope="document",**pins(view))
            loc = self.reader.locate_evidence(ref,quote=Q,scope="document",start=text.rindex(Q),**pins(view))
            self.assertEqual(loc["anchor"]["start"], text.rindex(Q))
            self.assertEqual(self.reader.preview_relations([self.edge])["issues"][0]["reason"], "ambiguous_quote")
        ref = self.replace("Z"*9 + Q, 5)
        self.assertEqual(self.reader.preview_relations([dict(self.edge, quote="Z"*8)])["issues"][0]["reason"],
                         "ambiguous_quote")

    def test_pins_and_scope(self):
        page = self.reader.read_continuous(self.a,limit=16)
        anchor = self.reader.locate_evidence(self.a,quote=Q)["anchor"]
        self.wb.ingest_text("lab", "other", 1, "visible change")
        with self.assertRaisesRegex(StaleEvidenceError, "snapshot_changed"):
            self.reader.read_continuous(self.a,next_start=16,**pins(page))
        self.assertEqual(self.reader.resolve_anchor(anchor)["text"], Q)
        with self.assertRaisesRegex(StaleEvidenceError, "representation_changed"):
            self.reader.resolve_anchor(dict(anchor,representation_id="a"*64))
        with self.assertRaises(ValidationError):
            self.reader.resolve_anchor(dict(anchor,quote_sha256="f"*64))
        other = self.wb.grant("peer","lab",documents=["other"])
        with self.wb.reader(other["token"]) as peer:
            with self.assertRaises(UnauthorizedError):
                peer.resolve_anchor(anchor)
            with self.assertRaises(UnauthorizedError):
                peer.read_continuous(self.a)
        self.wb.withdraw("lab","a",2)
        self.wb.ingest_text("lab","a",3,BODY)
        with self.assertRaises(StaleEvidenceError):
            self.reader.resolve_anchor(anchor)
        self.wb.revoke(self.grant["id"])
        with self.assertRaises(UnauthorizedError):
            self.reader.read_continuous(self.b)

    def test_invalid_inputs(self):
        for args in [dict(start=True),dict(limit=0),dict(limit=8001),dict(start=99999),dict(next_start=1)]:
            with self.assertRaises(ValidationError):
                self.reader.read_continuous(self.a,**args)
        for args in [dict(quote=" "),dict(start=0,end=1),dict(quote=Q, scope="document"),
                     dict(quote=Q,sha256="0"*64),dict(start=0,end=2000,sha256=digest(Q))]:
            with self.assertRaises(ValidationError):
                self.reader.locate_evidence(self.a,**args)

    def test_read_cache_and_independence(self):
        with patch.object(text_projection,"load_text", wraps=text_projection.load_text) as load:
            for n in range(100):
                self.reader.read_continuous(self.a,start=n,limit=5)
            self.assertEqual(load.call_count, 1)
        anchor = self.reader.locate_evidence(self.b,quote=Q)["anchor"]
        with SourceStore(self.home).connect() as db:
            db.execute("DELETE FROM window_spans")
            db.execute("DELETE FROM passages")
        self.assertEqual(self.reader.resolve_anchor(anchor)["text"], Q)
        with SourceStore(self.home).connect() as db:
            db.execute("UPDATE text_blocks SET body='changed'")
        with self.assertRaises(WarpBeamError):
            self.reader.resolve_anchor(anchor)

    def test_old_read_stale_bounds_and_unmapped(self):
        with SourceStore(self.home).connect() as db:
            db.execute("UPDATE passage_ranges SET first_id=last_id")
            text_projection.clear(db, ("lab","a"))
        self.assertEqual(self.reader.read(self.b)["passages"][0]["ref"], self.a)
        with self.assertRaisesRegex(ValidationError,"unmapped"):
            self.reader.read_continuous(self.a)
        self.assertEqual(self.reader.preview_relations([self.edge])["issues"][0]["reason"], "ambiguous_quote")

    def test_pages_and_repeated_header(self):
        table = "|header label|b|\n|--|--|\n"+"|aa|bb|\n"*400
        parts = ingestion.extract_from_markdown_pages([(1,table),(2,""),(3,Q)])
        event = Event("source/1","lab","a","upsert",2,"application/pdf",digest("stub"))
        with SourceStore(self.home).connect() as db:
            db.execute("BEGIN IMMEDIATE")
            apply_locked(db,event,lambda:b"stub",prepared=parts)
        ref = self.reader.search("header")["results"][0]["ref"]
        page = self.reader.read_continuous(ref,start=0,limit=8000)
        self.assertEqual(page["text"], table+"\f\f"+Q)
        self.assertTrue(any(g["kind"]=="blank" for g in page["gaps"]))
        with self.assertRaisesRegex(ValidationError,"unmapped"):
            self.reader.locate_evidence(ref,quote="|\n\f\f"+Q,start=len(table)-2,scope="document",**pins(page))
        graph = self.reader.preview_relations([dict(self.edge,revision=2,quote="header label")])
        self.assertEqual(len(graph["links"]),1)

    def test_preview(self):
        result = papers.inspect(dict(format="txt",body=base64.b64encode(BODY.encode()).decode()))
        self.assertEqual(result["preview"],BODY)

    def test_stdio_and_default_tools(self):
        page = self.reader.read_continuous(self.a, start=0)
        loc = self.reader.locate_evidence(self.a,quote=Q)
        requests = [(ranges.READ,dict(ref=self.a,start=0)),(ranges.LOCATE,dict(ref=self.a,quote=Q)),
                    (ranges.RESOLVE,dict(anchor=loc["anchor"]))]
        frames = [dict(id=1,method="initialize",params=dict(protocolVersion=mcp.VERSION,capabilities={},
                  clientInfo=dict(name="test",version="1"))),dict(method="notifications/initialized"),
                  dict(id=2,method="tools/list")]
        frames.extend(dict(id=i,method="tools/call",params=dict(name=n,arguments=a))
                      for i,(n,a) in enumerate(requests,3))
        payload = "".join(json.dumps(dict(x,jsonrpc="2.0"))+"\n" for x in frames)
        for flags in [[],["--continuous"]]:
            proc = subprocess.run([sys.executable,"-B","-m","warpbeam.cli","--home",str(self.home),"mcp",*flags],
                                  input=payload.encode(),capture_output=True,check=True,timeout=20,
                                  env=dict(os.environ,WARPBEAM_TOKEN=self.grant["token"]))
            replies = [json.loads(line) for line in proc.stdout.splitlines()]
            tools = {t["name"] for t in replies[1]["result"]["tools"]}
            if flags:
                self.assertTrue(set(ranges.NAMES) <= tools)
                self.assertEqual([r["result"]["structuredContent"] for r in replies[2:]],
                                 [page,loc,self.reader.resolve_anchor(loc["anchor"])])
            else:
                self.assertFalse(set(ranges.NAMES) & tools)
                self.assertTrue(all("error" in r for r in replies[2:]))

    def test_oversize_mcp_page(self):
        ref = self.replace(Q+"😀"*9000,2)
        with Service(self.home) as service:
            session = mcp.Session(service, self.grant["token"], continuous=True)
            session.phase = "ready"
            reply = session.dispatch(dict(jsonrpc="2.0",id=1,method="tools/call",
                params=dict(name=ranges.READ,arguments=dict(ref=ref,start=0,limit=8000))))
            self.assertLessEqual(len(mcp.encode_reply(reply))+1,MAX_FRAME)
            page = reply["result"]["structuredContent"]
            self.assertEqual(page["next_start"], len(page["text"]))
