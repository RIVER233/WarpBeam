"""Trusted owner workbench. Existing research projects keep their own protocol."""
import base64
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import urllib.error
import urllib.request

from . import (
    __version__, access, passage_index, candidates, editions, graph, graph_tools,
    graph_view, parse_session, intake, paper_tools, parser_adapter, publication, retrieval, services_config,
)
from .contracts import Event, SourceError, identity
from .contracts.evidence import Reference
from .library_import import Inbox
from .graph_tools import node
from .store import SourceStore, apply_locked, managed


def tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def read_passages(db, domain, doc, offset=0):
    if type(offset) != int or not 0 <= offset <= 10000:
        raise SourceError("invalid_page")
    rows = db.execute("""SELECT h.event,p.chunk_id,p.page,p.body,p.ordinal,NULL
        FROM passages p JOIN heads h ON p.domain=h.source_id AND p.doc_id=h.doc_id
        AND p.revision=h.revision WHERE p.domain=? AND p.doc_id=? AND h.payload IS NOT NULL
        ORDER BY p.ordinal LIMIT 21 OFFSET ?""", (domain, identity(doc), offset))
    return retrieval.checked_hits(rows)


class Library:
    def __init__(self, home, domain, folder, scratch, demo=False):
        self.home, self.domain, self.demo = home, identity(domain), demo
        self.inbox = Inbox(home, domain, folder, scratch)
        self.encoder = None
        self.parsing = parse_session.ParseSession(self)
        self.store = SourceStore(home)

    def _ref(self, ref):
        item = Reference.parse(ref)
        if item.domain != self.domain:
            raise SourceError("denied")
        return item

    def _edge(self, db, key):
        if not db.execute("SELECT 1 FROM graph_links WHERE domain=? AND id=?",
                          (self.domain, key)).fetchone():
            raise SourceError("missing")
        return graph._inspect(graph._Snapshot(db), key)

    def state(self):
        with self.store.connect() as db:
            db.execute("BEGIN")
            names = tables(db)
            docs, links, notes, labels, pins, dismissed = [], [], [], {}, [], []
            has_assets_tbl = "passage_assets" in names
            counts = retrieval.passage_counts(db, self.domain)
            for doc, rev, raw_event in db.execute("""SELECT doc_id, revision, event FROM heads
                    WHERE source_id=? AND payload IS NOT NULL ORDER BY doc_id""", (self.domain,)):
                binding = intake.binding(db, self.domain, doc)
                meta = binding["metadata"] if binding else {}
                ev = json.loads(raw_event)
                media_type = ev.get("media_type", "text/plain")
                passages_count = counts.get(doc, 0)
                asset_counts = {"table": 0, "figure": 0, "formula": 0}
                if has_assets_tbl:
                    for atype, cnt in db.execute(
                        """SELECT asset_type, count(*) FROM passage_assets
                           WHERE domain=? AND doc_id=? AND revision=? GROUP BY asset_type""",
                        (self.domain, doc, rev),
                    ):
                        if atype in asset_counts:
                            asset_counts[atype] = cnt
                docs.append(dict(
                    id=doc,
                    title=meta.get("title") or meta.get("file") or doc,
                    rev=rev,
                    media_type=media_type,
                    passages_count=passages_count,
                    pending_ocr=media_type == "application/pdf" and passages_count == 0,
                    asset_counts=asset_counts,
                ))
            if "library_dismissed" in names:
                dismissed = [
                    r[0] for r in db.execute(
                        "SELECT key FROM library_dismissed WHERE domain=? ORDER BY key",
                        (self.domain,),
                    )
                ]
            if "library_labels" in names:
                labels = dict(db.execute("SELECT node,label FROM library_labels WHERE domain=?", (self.domain,)))
            if "graph_links" in names:
                for key, in db.execute("SELECT id FROM graph_links WHERE domain=? ORDER BY rowid DESC LIMIT 501",
                                       (self.domain,)):
                    links.append(self._edge(db, key))
            if "graph_notes" in names:
                states = {}
                for note, key, version in db.execute("""SELECT n.note,n.link,n.version FROM graph_notes n
                        JOIN graph_links g ON n.link=g.id WHERE g.domain=?""", (self.domain,)):
                    edge = self._edge(db, key)
                    item = states.setdefault(note, dict(name=note, current=True, links=[]))
                    item["links"].append(key)
                    if edge["status"] != "anchored" or len(edge["reviews"]) != version:
                        item["current"] = False
                notes = list(states.values())
                for note in notes:
                    edges = [self._edge(db, k) for k in note["links"]]
                    if note["current"] and len(edges)==2:
                        a, b = edges
                        if b["right"] == a["left"]:
                            a, b = b, a
                        if a["right"] == b["left"]:
                            note["title"] = " → ".join(labels.get(c,c) for c in
                                                        (a["left"], a["right"], b["right"]))
            if "library_pins" in names:
                for project, title in db.execute("SELECT project,title FROM library_pins WHERE domain=?",
                                                 (self.domain,)):
                    events = editions._log(db, project)
                    pin = events[0]["data"]
                    pins.append(dict(project=project, title=title, doc=editions._base(pin).doc_id,
                                     stale=retrieval._resolve(db, pin["report"]["items"][0]["ref"],
                                                              self.domain, "owner")["status"]!="ok",
                                     seq=len(events), reviews=[e["data"]["decision"] for e in events
                                                              if e["action"] == "review"]))
            proposals = paper_tools.list_inbox_proposals(db, self.domain)
            return dict(version=__version__, domain=self.domain, semantic=self.encoder is not None, demo=self.demo,
                        folder=bool(self.inbox.folder), capabilities=parser_adapter.capabilities(),
                        services=services_config.public_config(self.home),
                        docs=docs, links=links[:500], truncated=len(links)>500,
                        notes=notes, labels=labels, pins=pins, dismissed=dismissed, proposals=proposals)

    def document(self, doc_id):
        key = identity(doc_id)
        with self.store.connect() as db:
            db.execute("BEGIN")
            row = db.execute(
                "SELECT revision, event FROM heads WHERE source_id=? AND doc_id=? AND payload IS NOT NULL",
                (self.domain, key),
            ).fetchone()
            if not row:
                raise SourceError("missing")
            rev, raw_event = row
            ev = json.loads(raw_event)
            media_type = ev.get("media_type", "text/plain")
            raw_text = None
            if media_type in ("text/plain", "text/markdown"):
                prow = db.execute(
                    "SELECT payload FROM heads WHERE source_id=? AND doc_id=? AND revision=?",
                    (self.domain, key, rev),
                ).fetchone()
                if prow and prow[0] is not None:
                    raw_text = prow[0].decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
            binding = intake.binding(db, self.domain, key)
            meta = binding["metadata"] if binding else {}
            title = meta.get("title") or meta.get("file") or key
            parse_meta = parse_session.meta(db,self.domain,key)
            quality = parse_meta.get("quality") or (binding or {}).get("quality")
            asset_map = retrieval.read_assets(db, self.domain, key, rev)
            rows = db.execute(
                """SELECT p.ordinal, p.chunk_id, p.page, p.body
                   FROM passages p
                   WHERE p.domain=? AND p.doc_id=? AND p.revision=?
                   ORDER BY p.ordinal""",
                (self.domain, key, rev),
            ).fetchall()
            parsed_provider = ""
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='parsed_documents'").fetchone():
                prow = db.execute(
                    "SELECT provider FROM parsed_documents WHERE domain=? AND doc_id=? AND revision=?",
                    (self.domain, key, rev),
                ).fetchone()
                if prow:
                    parsed_provider = prow[0]
            has_media_keys = set()
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='parsed_media'").fetchone():
                has_media_keys = {
                    r[0] for r in db.execute(
                        "SELECT media_key FROM parsed_media WHERE domain=? AND doc_id=? AND revision=?",
                        (self.domain, key, rev),
                    )
                }
        # Route A: keep document() sub-20ms by never synchronously decoding full-PDF images.
        # Images are fetched strictly on-demand via `get_resource(ref=..., include_image=True)`.
        passages = []
        assets = []
        outline = []
        seen_sections = set()
        for ordinal, chunk_id, page, body in rows:
            ref = str(Reference(self.domain, key, rev, ev["sha256"], chunk_id))
            a = asset_map.get(ordinal, {})
            atype = a.get("asset_type", "text")
            alabel = a.get("asset_label", "")
            section = a.get("section", "")
            headers = a.get("headers", [])
            bbox = a.get("bbox")
            image_key = a.get("image_key", "")
            has_image = bool(
                (image_key and image_key in has_media_keys)
                or (atype == "figure" and media_type == "application/pdf" and page)
            )
            item = dict(
                ref=ref,
                ordinal=ordinal,
                page=page,
                text=body,
                asset_type=atype,
                asset_label=alabel,
                section=section,
                headers=headers,
                bbox=bbox,
                has_image=has_image,
            )
            passages.append(item)
            if section and section not in seen_sections:
                seen_sections.add(section)
                outline.append(dict(section=section, ordinal=ordinal, page=page, ref=ref))
            if atype in ("table", "figure", "formula"):
                assets.append(dict(item))
        page_count = max((p["page"] or 0 for p in passages), default=0) if media_type == "application/pdf" else 0
        return dict(
            id=key,
            title=title,
            rev=rev,
            media_type=media_type,
            parsed_provider=parsed_provider,
            page_count=quality["count"] if quality else page_count,
            quality=quality, parse_meta={k:v for k,v in parse_meta.items() if k!="quality"},
            sha256=ev["sha256"],
            raw_text=raw_text,
            raw_available=True,
            passages=passages,
            assets=assets,
            outline=outline,
            capabilities=parser_adapter.capabilities(),
        )

    def get_resource(self, p):
        """Owner on-demand single resource fetch (zero upfront image bloat)."""
        with self.store.connect() as db:
            db.execute("BEGIN")
            return paper_tools.get_resource_locked(db, self.domain, p)

    def _accept_evidence(self, db, data, author, left_label, right_label, kind, relation):
        """Recheck both exact anchors and persist the owner's decision atomically."""
        source = data["source_ref"]
        target = data.get("target_ref")
        if (target and self._ref(source).doc_id == self._ref(target).doc_id
                or not target and (data.get("target_doc") or data.get("target_quote"))):
            raise SourceError("invalid_arguments")
        snapshot = graph._Snapshot(db)

        def check(ref, side):
            parsed = self._ref(ref)
            if data.get(side + "_doc", parsed.doc_id) != parsed.doc_id:
                raise SourceError("invalid_arguments")
            body = snapshot.passage(ref)
            if body is None:
                raise SourceError("stale")
            quote = data.get(side + "_quote")
            paper_tools.require_quote(body, quote)
            return graph.Span(quote)

        source_span = check(source, "source")
        target_span = check(target, "target") if target else None
        left, right = node(left_label), node(right_label)
        link = graph.Link(
            left, right, kind, source, target or source, (source_span,), author,
            condition=data.get("condition", ""), relation=relation if target else "单段标注",
            target_quote=target_span,
        )
        uid = graph._propose(db, link)
        graph._review(db, uid, author, "accepted", 0)
        db.execute("""CREATE TABLE IF NOT EXISTS library_labels(
            domain TEXT,node TEXT,label TEXT,PRIMARY KEY(domain,node))""")
        for concept, label in ((left, left_label), (right, right_label)):
            db.execute("INSERT OR IGNORE INTO library_labels VALUES(?,?,?)",
                       (self.domain, concept, label))
        return uid

    def accept_proposal(self, p):
        pid = str(p.get("id") or "").strip()
        if not pid:
            raise SourceError("invalid_arguments")
        author = identity(p.get("author") or "owner")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            # Any failed check rolls the pending-to-accepted transition back.
            prop = paper_tools.set_proposal_status(db, self.domain, pid, "accepted")
            relation = prop["relation"]
            kind = relation if relation in ("cites", "estimates", "mentions") else "mentions"
            uid = self._accept_evidence(db, prop, author, prop["left_concept"],
                                        prop["right_concept"], kind, relation)
            return dict(id=uid, proposal_id=pid, status="accepted")

    def dismiss_proposal(self, pid):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            paper_tools.set_proposal_status(db, self.domain, str(pid or ""), "dismissed")
        return dict(ok=True)

    def issue_mcp_setup(self, p):
        """Issue a scoped --graph + --suggest reader grant and return ready-to-paste MCP client configs."""
        import sys
        agent = identity(p.get("agent") or "mcp-agent")
        ttl = max(300, min(86400, int(p.get("ttl", 86400))))
        g = access.grant(self.home, agent, self.domain, role="reader", ttl=ttl, suggest=True)
        graph_view.enable(self.home, g["id"])
        home_abs = str(Path(self.home).resolve())
        py_exe = sys.executable
        mcp_json = {
            "mcpServers": {
                "warpbeam": {
                    "command": py_exe,
                    "args": ["-m", "warpbeam.cli", "--home", home_abs, "mcp", "--graph", "--discovery"],
                    "env": {"WARPBEAM_TOKEN": g["token"]},
                }
            }
        }
        return dict(
            grant_id=g["id"],
            agent=agent,
            domain=self.domain,
            expires_in=ttl,
            home=home_abs,
            command=f'{py_exe} -m warpbeam.cli --home "{home_abs}" mcp --graph --discovery',
            token=g["token"],
            mcp_json=json.dumps(mcp_json, ensure_ascii=False, indent=2),
            tools=[
                "list_documents", "search", "discover_candidates",
                "investigate_evidence", "evidence_paths", "get_resource",
                "resolve", "read", "propose_finding", "audit_report", "audit_evidence",
            ],
        )

    def delete_impact(self, doc_id):
        """Read-only preview of what deleting (withdrawing) a document will affect."""
        key = identity(doc_id)
        with self.store.connect() as db:
            db.execute("BEGIN")
            old = intake.head(db, self.domain, key)
            if not old or old["operation"] != "upsert":
                raise SourceError("missing")
            base = intake.baseline(db, self.domain, key)
            binding = intake.binding(db, self.domain, key)
            meta = binding["metadata"] if binding else {}
            title = meta.get("title") or meta.get("file") or key
            pins = 0
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='library_pins'").fetchone():
                for project, in db.execute("SELECT project FROM library_pins WHERE domain=?", (self.domain,)):
                    ev0 = editions._log(db, project)[0]["data"]
                    if editions._base(ev0).doc_id == key:
                        pins += 1
        return dict(
            id=key,
            title=title,
            rev=old["revision"],
            links=base["impact"]["links"],
            notes=base["impact"]["notes"],
            pins=pins,
        )

    def delete_doc(self, doc_id):
        """Owner-confirmed document deletion (atomic withdraw preserving tombstone & audit trail)."""
        key = identity(doc_id)
        with self.store.connect() as db:
            db.execute("BEGIN")
            old = intake.head(db, self.domain, key)
            if not old or old["operation"] != "upsert":
                raise SourceError("missing")
            is_managed = bool(managed(db, self.domain))
            base = intake.baseline(db, self.domain, key)
            binding = intake.binding(db, self.domain, key)
            meta = binding["metadata"] if binding else {}
            title = meta.get("title") or meta.get("file") or key
        if is_managed:
            report = dict(
                domain=self.domain, doc_id=key, operation="withdraw", status="ready",
                sha256=old["sha256"], media_type=old["media_type"], policy=intake.POLICY,
                **base,
            )
            ticket = secrets.token_hex(16)
            row = dict(
                id=ticket,
                plan=publication.queue.fingerprint(ticket, report),
                path=".",
                body=b"",
                metadata="{}",
                report=intake.canonical(report),
            )
            res = publication._commit(self.home, row)
            new_rev = res["revision"]
        else:
            event = Event(
                "source/1", self.domain, key, "withdraw",
                old["revision"] + 1, old["media_type"], old["sha256"],
            )
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                apply_locked(db, event, lambda: None)
            new_rev = event.revision
        candidates.sync(self.home, self.domain)
        return dict(deleted=True, id=key, title=title, revision=new_rev)

    def render_page(self, p):
        key = identity(p["doc"])
        page_num = int(p.get("page", 1))
        highlight = p.get("highlight", "") if isinstance(p.get("highlight"), str) else ""
        bbox = p.get("bbox") if isinstance(p.get("bbox"), list) else None
        with self.store.connect() as db:
            db.execute("BEGIN")
            row = db.execute(
                "SELECT event, payload FROM heads WHERE source_id=? AND doc_id=? AND payload IS NOT NULL",
                (self.domain, key),
            ).fetchone()
            if not row:
                raise SourceError("missing")
            ev = json.loads(row[0])
            if ev.get("media_type") != "application/pdf":
                raise SourceError("unsupported_media")
            payload = row[1]
        return parser_adapter.render_pdf_page(payload, page_num, highlight_text=highlight, bbox=bbox)

    def raw_doc(self, doc_id):
        key = identity(doc_id)
        with self.store.connect() as db:
            db.execute("BEGIN")
            row = db.execute(
                "SELECT event, payload FROM heads WHERE source_id=? AND doc_id=? AND payload IS NOT NULL",
                (self.domain, key),
            ).fetchone()
            if not row:
                raise SourceError("missing")
            ev = json.loads(row[0])
            binding = intake.binding(db, self.domain, key)
            meta = binding["metadata"] if binding else {}
            name = meta.get("file") or meta.get("title") or key
            payload = row[1]
        return dict(
            name=name,
            media_type=ev.get("media_type", "text/plain"),
            data_b64=base64.b64encode(payload).decode("ascii"),
        )

    def quick_accept(self, p):
        cand = p.get("candidate")
        if not isinstance(cand, dict):
            raise SourceError("invalid_arguments")
        prefill = cand.get("prefill") if isinstance(cand.get("prefill"), dict) else {}
        if not cand.get("source_ref") or not cand.get("target_ref"):
            raise SourceError("invalid_arguments")
        author = identity(p.get("author") or "owner")
        left = prefill.get("left") or cand.get("source_doc")
        right = prefill.get("right") or cand.get("target_doc")
        kind = prefill.get("kind") if prefill.get("kind") in ("mentions", "cites", "estimates") else "mentions"
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            uid = self._accept_evidence(db, cand, author, left, right, kind, p.get("relation") or kind)
            return dict(id=uid, status="accepted")

    def dismiss_candidate(self, key, restore=False):
        if not isinstance(key, str) or not 1 <= len(key) <= 400:
            raise SourceError("invalid_arguments")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS library_dismissed(
                domain TEXT, key TEXT, PRIMARY KEY(domain, key))""")
            if restore:
                db.execute("DELETE FROM library_dismissed WHERE domain=?", (self.domain,))
            else:
                db.execute("INSERT OR IGNORE INTO library_dismissed VALUES(?,?)", (self.domain, key))
        return dict(ok=True)

    def ai_discover(self, p):
        """User-triggered high-IQ LLM proposal generation grounded strictly in verified local passages."""
        prov, model = services_config.resolve_role_target(self.home, "proposal")
        limit = max(1, min(8, int(p.get("limit", 5))))
        with self.store.connect() as db:
            db.execute("BEGIN")
            auto = candidates.discover_locked(db, self.domain, None, limit=limit)
            doc_titles = {}
            for doc_id, in db.execute(
                "SELECT doc_id FROM heads WHERE source_id=? AND payload IS NOT NULL", (self.domain,)
            ):
                b = intake.binding(db, self.domain, doc_id)
                meta = b["metadata"] if b else {}
                doc_titles[doc_id] = meta.get("title") or meta.get("file") or doc_id
            raw_cands = auto.get("candidates", [])
            if not raw_cands:
                return dict(cards=[], message="当前资料库暂无跨文档候选线索，请先导入至少 2 份相关资料。")
            brief = []
            for idx, c in enumerate(raw_cands[:limit]):
                brief.append({
                    "index": idx,
                    "signal": c["signal"],
                    "bridge": c["bridge"],
                    "doc_a": doc_titles.get(c["source_doc"], c["source_doc"]),
                    "quote_a": c["source_quote"][:320],
                    "doc_b": doc_titles.get(c["target_doc"], c["target_doc"]),
                    "quote_b": c["target_quote"][:320],
                })
        prompt = (
            "你是严谨的科研与工程文献审阅助手。下面给出由 WarpBeam 确定性引擎从用户本机知识库提取的跨文档线索。\n"
            "请为每条线索生成准确、结构化的中文提案，绝不编造原文未提及的事实或数值。\n"
            "只返回 JSON 对象：{\"items\":[{\"index\":0,\"headline\":\"一句话核心洞察（<=36字）\","
            "\"why\":\"两段原文在方法、假设或实验条件上的实质联系与差异（<=90字）\","
            "\"relation\":\"引用/对比/补充/边界差异/潜在冲突\","
            "\"risk_note\":\"需要人工在原文核验的关键条件或单位（<=40字）\"}]}\n"
            "输入线索：\n" + json.dumps(brief, ensure_ascii=False)
        )
        content = services_config.call_provider_chat(
            prov,
            model,
            "Output valid JSON only. Ground every claim strictly in the provided passages.",
            prompt,
            timeout=45,
        )
        cleaned = content.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        try:
            parsed = json.loads(cleaned)
            items = parsed.get("items", []) if isinstance(parsed, dict) else []
        except ValueError:
            raise SourceError("ai_invalid_response") from None
        cards = []
        for it in items:
            idx = it.get("index")
            if type(idx) is int and 0 <= idx < len(raw_cands):
                c = raw_cands[idx]
                cards.append(dict(
                    candidate=c,
                    headline=str(it.get("headline", ""))[:120],
                    why=str(it.get("why", ""))[:260],
                    relation=str(it.get("relation", "关联"))[:24],
                    risk_note=str(it.get("risk_note", ""))[:120],
                ))
        return dict(cards=cards, model=model, provider=prov["name"])

    def ai_extract_concepts(self, p):
        """Optional fast-LLM concept extraction into candidate_signals (never touches graph_links)."""
        prov, model = services_config.resolve_role_target(self.home, "ingest")
        doc_id = identity(p["doc"]) if p.get("doc") else None
        with self.store.connect() as db:
            db.execute("BEGIN")
            if doc_id:
                rows = db.execute(
                    "SELECT doc_id, revision, event FROM heads WHERE source_id=? AND doc_id=? AND payload IS NOT NULL",
                    (self.domain, doc_id),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT doc_id, revision, event FROM heads WHERE source_id=? AND payload IS NOT NULL ORDER BY doc_id LIMIT 6",
                    (self.domain,),
                ).fetchall()
            targets = []
            for d, rev, ev_raw in rows:
                sha = json.loads(ev_raw)["sha256"]
                chunks = db.execute(
                    "SELECT chunk_id, body FROM passages WHERE domain=? AND doc_id=? AND revision=? ORDER BY ordinal LIMIT 6",
                    (self.domain, d, rev),
                ).fetchall()
                for cid, body in chunks:
                    targets.append((d, rev, sha, str(Reference(self.domain, d, rev, sha, cid)), body[:450]))
        if not targets:
            return dict(added=0)
        prompt = (
            "Extract up to 3 rare, domain-specific technical concepts or physical parameters per passage (ignore generic words).\n"
            "Return JSON only: {\"items\":[{\"i\":0,\"terms\":[\"Laguerre tessellation\",\"excess paste\"]}]}\n"
            + json.dumps([{"i": i, "text": t[4]} for i, t in enumerate(targets[:18])], ensure_ascii=False)
        )
        raw = services_config.call_provider_chat(prov, model, "Output valid JSON only.", prompt, timeout=45)
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        try:
            items = json.loads(cleaned).get("items", [])
        except Exception:
            raise SourceError("ai_invalid_response") from None
        added = 0
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            candidates._install(db)
            for it in items:
                idx = it.get("i")
                if type(idx) is not int or not 0 <= idx < len(targets):
                    continue
                d, rev, sha, ref, body = targets[idx]
                for term in (it.get("terms") or [])[:4]:
                    label = str(term).strip()
                    norm = candidates._norm(label)
                    if len(norm) < 3 or norm in candidates._STOP_TERMS:
                        continue
                    sig_key = f"id:{norm}"
                    exists = db.execute(
                        "SELECT 1 FROM candidate_signals WHERE domain=? AND doc_id=? AND ref=? AND sig_key=?",
                        (self.domain, d, ref, sig_key),
                    ).fetchone()
                    if not exists:
                        db.execute(
                            "INSERT INTO candidate_signals VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (self.domain, d, rev, sha, ref, "identifier", sig_key, label, body[:280], "llm_concept"),
                        )
                        added += 1
        return dict(added=added, model=model, provider=prov["name"])

    def propose(self, p):
        ref = p["ref"]
        self._ref(ref)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            text = retrieval.resolve(db, ref, self.domain)
            if text["status"] != "ok":
                raise SourceError("stale")
            for field in ("quote", "definition", "condition"):
                if p.get(field) and p[field] not in text["text"]:
                    raise SourceError("missing_quote")
            left, right = node(p["left"]), node(p["right"])
            kind = p["kind"]
            key = graph.Span(p["definition"]) if p.get("definition") else None
            link = graph.Link(left, right, kind, ref, ref, (graph.Span(p["quote"]),),
                              identity(p["author"]), condition=p.get("condition", ""),
                              stance=p["stance"], left_key=key if p["side"]=="left" else None,
                              right_key=key if p["side"]=="right" else None)
            uid = graph._propose(db, link)
            entry = self._edge(db, uid)
            if (entry["status"] != "anchored" or
                    (key and not (entry["left_key"] or entry["right_key"]))):
                raise SourceError("ambiguous_quote")
            db.execute("""CREATE TABLE IF NOT EXISTS library_labels(
                domain TEXT,node TEXT,label TEXT,PRIMARY KEY(domain,node))""")
            for concept, label in ((left, p["left"]), (right, p["right"])):
                db.execute("INSERT OR IGNORE INTO library_labels VALUES(?,?,?)",
                           (self.domain, concept, label.strip()))
            return dict(id=uid)

    def edition(self, p):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE" if p["action"] != "compare" else "BEGIN")
            if p["action"] == "pin":
                self._ref(p["ref"])
                if not isinstance(p["title"], str) or not 1 <= len(p["title"].strip()) <= 300:
                    raise SourceError("invalid_title")
                args = dict(name="library", reviewer=p["author"], published=p["date"],
                            report=dict(items=[dict(ref=p["ref"])], claims=[dict(id="claim", requires=[0])]))
                editions._validate("pin", args)
                result = editions._pin(db, args)
                db.execute("""CREATE TABLE IF NOT EXISTS library_pins(
                    project TEXT PRIMARY KEY,domain TEXT,title TEXT)""")
                db.execute("INSERT INTO library_pins VALUES(?,?,?)", (result["project"], self.domain, p["title"]))
                return result
            project = p["project"]
            if not db.execute("SELECT 1 FROM library_pins WHERE project=? AND domain=?",
                              (project, self.domain)).fetchone():
                raise SourceError("missing")
            events = editions._log(db, project)
            if p["action"] == "select":
                self._ref(p["ref"])
                args = dict(project=project, reviewer=p["author"], expected=p["seq"],
                            published=p["published"], effective_from=p["effective"], effective_until=None,
                            relation=p["relation"], target=p["ref"], scope=[0])
                editions._validate("select", args)
                return editions._select(db, args, events)
            args = dict(project=project, as_of=p["date"])
            editions._validate("compare", args)
            diff = editions._compare(db, args, events, dict(domain=self.domain, documents=None))
            if p["action"] == "compare":
                return diff
            if diff["ticket"] != p["ticket"] or not diff["review"]:
                raise SourceError("conflict")
            if p["decision"] not in ("defer", "retain", "revise"):
                raise SourceError("invalid_review")
            return editions._append(db, project, len(events)+1, "review", dict(
                args, ticket=p["ticket"], reviewer=identity(p["author"]), claim="claim",
                decision=p["decision"], snapshot_id=diff["snapshot_id"]))

    def dispatch(self, p):
        if not isinstance(p, dict):
            raise SourceError("invalid_arguments")
        action = p["action"]
        if action == "state":
            return self.state()
        if action == "document":
            return self.document(p["doc"])
        if action == "render_page":
            return self.render_page(p)
        if action == "raw_doc":
            return self.raw_doc(p["doc"])
        if action == "quick_accept":
            return self.quick_accept(p)
        if action == "dismiss_candidate":
            return self.dismiss_candidate(p["key"], restore=False)
        if action == "restore_dismissed":
            return self.dismiss_candidate("all", restore=True)
        if action == "ai_discover":
            return self.ai_discover(p)
        if action == "ai_extract_concepts":
            return self.ai_extract_concepts(p)
        if action == "get_config":
            return services_config.public_config(self.home)
        if action == "save_config":
            return services_config.save_config(self.home, p.get("config"))
        if action == "save_parser":
            return services_config.save_parser_config(self.home, p.get("parser"))
        if action == "upsert_provider":
            return services_config.upsert_provider(self.home, p.get("provider"))
        if action == "delete_provider":
            return services_config.delete_provider(self.home, p.get("id"))
        if action == "save_bindings":
            return services_config.save_bindings(self.home, p.get("bindings"))
        if action == "fetch_models":
            return services_config.fetch_provider_models(self.home, p.get("probe"))
        if action == "test_service":
            return services_config.test_service(self.home, p.get("target"))
        if action in ("parser_quota", "set_parser_quota"):
            from . import parse_usage
            provider = p.get("provider")
            if provider not in ("mineru","docling","mistral_ocr"):
                raise SourceError("invalid_arguments")
            if action == "set_parser_quota":
                parse_usage.set_limits(self.home, provider, p.get("jobs"), p.get("pages"))
            return parse_usage.inventory(self.home, provider)
        if action == "resume_parser" and p.get("mode") == "external":
            return self.parsing.preview(p, owner_mode="resume")
        if action == "probe_parser":
            return self.parsing.probe(p)
        if action == "original_page":
            return self.parsing.original(p)
        if action == "preview_parse":
            return self.parsing.preview(p)
        if action in ("parse_cache_status", "forget_parse_cache"):
            return self.parsing.cache(p)
        if action in ("apply_parse","cancel_parse","rollback_parse"):
            return self.parsing.finish(p)
        if action == "reparse_doc":
            raise SourceError("confirmation_required")
        if action == "delete_impact":
            return self.delete_impact(p["doc"])
        if action == "delete_doc":
            return self.delete_doc(p["doc"])
        if action == "get_resource":
            return self.get_resource(p)
        if action == "accept_proposal":
            return self.accept_proposal(p)
        if action == "dismiss_proposal":
            return self.dismiss_proposal(p.get("id"))
        if action in ("delegation_settings","set_delegation"):
            from . import delegation
            if action=="set_delegation":
                return delegation.set_right(self.home,self.domain,p.get("profile"),p.get("enabled"))
            return delegation.settings(self.home,self.domain)
        if action == "issue_mcp_setup":
            return self.issue_mcp_setup(p)
        if action == "scan":
            return self.inbox.preview(self.inbox.files())
        if action == "upload":
            return self.inbox.upload(p["name"], p["content"])
        if action == "publish":
            out = self.inbox.confirm(p["tickets"])
            if any("revision" in item for item in out):
                candidates.sync(self.home, self.domain)
            return out
        if action == "investigate":
            self._ref(p["ref"])
            return passage_index.investigate(
                self.home, None, p["ref"], self.encoder,
                owner_domain=self.domain,
                limit=p.get("limit", 5),
                hops=p.get("hops", 2),
            )
        if action == "sync_passages" and self.encoder is not None:
            return passage_index.sync(self.home, self.domain, self.encoder)
        if action == "candidates":
            with self.store.connect() as db:
                db.execute("BEGIN")
                return candidates.discover_locked(
                    db, self.domain, None,
                    ref=p.get("ref"), query=p.get("query"), limit=p.get("limit", 12),
                )
        if action == "passages":
            with self.store.connect() as db:
                db.execute("BEGIN")
                return read_passages(db, self.domain, p["doc"], p.get("offset", 0))
        if action == "example":
            # A read-only tour. No example ref, token or filename is written to the user's library.
            with TemporaryDirectory() as tmp:
                root = Path(tmp)
                folder = root / "example"
                folder.mkdir()
                demo = Library(root / "home", "example", folder, root, demo=True)
                seed(demo)
                titles = {d["id"]:d["title"] for d in demo.state()["docs"]}
                rows = demo.dispatch(dict(action="locate", query="Bearer token proof of possession DPoP"))
                return [dict(title=titles[h["doc_id"]], text=h["text"], stance=edge["stance"])
                        for h in rows if titles[h["doc_id"]] in ("RFC6750-bearer.txt", "RFC9700-security-bcp.txt")
                        for edge in h["reviewed_links"] if edge["kind"] == "association"]
        if action == "locate":
            mode = "coverage" if self.encoder is not None else "bm25"
            result = passage_index.search(
                self.home, None, [p["query"]], self.encoder,
                owner_domain=self.domain, mode=mode, localize=True,
                flexible=self.encoder is not None, bridges=True, reviewed=True,
            )
            return result["results"][0][mode]
        if action == "search":
            query = p["query"]
            if not isinstance(query, str) or not 1 <= len(query) <= 256:
                raise SourceError("invalid_query")
            return self.store.search(query, domain=self.domain, limit=50)["results"]
        if action == "resolve":
            self._ref(p["ref"])
            return self.store.resolve(p["ref"], domain=self.domain)
        if action == "propose":
            return self.propose(p)
        if action == "review":
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                self._edge(db, p["id"])
                return graph._review(db, p["id"], identity(p["author"]), p["decision"], p["version"])
        if action == "paths":
            with self.store.connect() as db:
                db.execute("BEGIN")
                if not graph._installed(db):
                    raise SourceError("no_links")
                return graph_tools.local_paths(graph_view._Visible(db, self.domain), dict(
                    start=identity(p["start"]), ref=p.get("ref"), limit=10))
        if action == "save":
            if not isinstance(p["keys"], list) or len(p["keys"])!=2:
                raise SourceError("invalid_note")
            with self.store.connect() as db:
                db.execute("BEGIN")
                for key in p["keys"]:
                    self._edge(db, key)
            graph_view.register(self.home, "note-" + secrets.token_hex(5), p["keys"], expected=p["versions"])
            return True
        if action in ("pin", "select", "compare", "decide"):
            return self.edition(p)
        if action == "revise_demo" and self.demo:
            folder = self.inbox.folder
            (folder / "RFC6750-bearer.txt").write_text(
                "Updated OAuth 2.0 Bearer Policy (IETF RFC 9700, Section 2.2.1): "
                "Sender-constrained access tokens, as described in Section 4.10.1, "
                "SHOULD be used to prevent the attacker from replaying the access tokens on other resource servers.",
                encoding="utf-8",
            )
            return self.inbox.preview([(folder / "RFC6750-bearer.txt", "RFC6750-bearer.txt")])
        raise SourceError("invalid_action")


def seed(library):
    """Seed the disposable demo with verbatim IETF RFC excerpts (BCP 78 attributed).

    - RFC6749-oauth2.txt: OAuth 2.0 Authorization Framework (defines Access Token)
    - RFC6750-bearer.txt: Bearer Token Usage (does NOT require proof-of-possession over TLS)
    - RFC9700-security-bcp.txt: OAuth 2.0 Security BCP (DPoP USES proof-of-possession)
    - RFC9110-http-token.txt: HTTP Semantics homonym trap (HTTP syntax token != OAuth access token)
    """
    bridge_def = "The OAuth 2.0 Authorization Framework"
    docs = [
        (
            "RFC6749-oauth2.txt",
            "The OAuth 2.0 Authorization Framework [RFC6749]: "
            "The client requests an access token by authenticating with the authorization server and presenting the authorization grant. "
            "Access tokens are credentials used to access protected resources.",
            dict(
                left="Authorization Grant",
                right="Access Token",
                kind="estimates",
                side="right",
                quote="The client requests an access token by authenticating with the authorization server and presenting the authorization grant.",
                definition=bridge_def,
                condition="",
                stance="neutral",
            ),
        ),
        (
            "RFC6750-bearer.txt",
            "The OAuth 2.0 Authorization Framework: Bearer Token Usage [RFC6750] (for [RFC6749] access tokens). "
            "Using a bearer token does not require a bearer to prove possession of cryptographic key material (proof-of-possession). "
            "This specification defines the use of bearer tokens over HTTP/1.1 [RFC2616] using Transport Layer Security (TLS) [RFC5246] to access protected resources.",
            dict(
                left="Access Token",
                right="Proof-of-Possession",
                kind="association",
                side="left",
                quote="Using a bearer token does not require a bearer to prove possession of cryptographic key material (proof-of-possession).",
                definition=bridge_def,
                condition="Transport Layer Security (TLS)",
                stance="not_observed",
            ),
        ),
        (
            "RFC9700-security-bcp.txt",
            "Best Current Practice for OAuth 2.0 Security [RFC9700] updating The OAuth 2.0 Authorization Framework [RFC6749]: "
            "DPoP outlines an application-level mechanism for sender-constraining access and refresh tokens. "
            "It uses proof-of-possession based on a public/private key pair and application-level signing.",
            dict(
                left="Access Token",
                right="Proof-of-Possession",
                kind="association",
                side="left",
                quote="It uses proof-of-possession based on a public/private key pair and application-level signing.",
                definition=bridge_def,
                condition="sender-constraining access and refresh tokens",
                stance="observed",
            ),
        ),
        (
            "RFC9110-http-token.txt",
            "HTTP Semantics [RFC9110]: Tokens are short textual identifiers that do not include whitespace or delimiters. "
            "Syntax: token = 1*tchar.",
            dict(
                left="Access Token",
                right="Proof-of-Possession",
                kind="association",
                side="left",
                quote="Tokens are short textual identifiers that do not include whitespace or delimiters.",
                definition="Tokens are short textual identifiers",
                condition="HTTP Semantics",
                stance="not_observed",
            ),
        ),
    ]
    for fname, body, _spec in docs:
        (library.inbox.folder / fname).write_text(body, encoding="utf-8")
    items = library.dispatch({"action": "scan"})
    library.dispatch({"action": "publish", "tickets": [i["ticket"] for i in items]})
    specs = {fname: spec for fname, _body, spec in docs}
    for doc in library.state()["docs"]:
        spec = specs[doc["title"]]
        row = library.dispatch(dict(action="passages", doc=doc["id"]))[0]
        edge = library.propose(dict(ref=row["ref"], author="fixture", **spec))
        graph.review(library.home, edge["id"], "fixture-review", "accepted")


def launch(home, args):
    from .lab import Server
    with TemporaryDirectory() as tmp:
        scratch = Path(tmp)
        folder = args.folder
        if args.demo:
            if folder or args.home:
                raise SourceError("invalid_demo")
            home, folder = scratch / "home", scratch / "example"
            folder.mkdir()
        if home.is_symlink() or (home / "sources.sqlite").is_symlink():
            raise SourceError("invalid_home")
        library = Library(home, args.domain, folder, scratch, args.demo)
        if getattr(args, "bge_dir", None):
            try:
                from .local_bge import BGE
                library.encoder = BGE(args.bge_dir)
            except (ImportError, OSError, ValueError) as exc:
                raise SourceError("local_model_unavailable") from exc
        if args.demo:
            seed(library)
        with Server(None, library=library) as server:
            print(server.url, flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
