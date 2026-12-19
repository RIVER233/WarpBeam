"""Local owner operations for evidence, document lifecycle and parser sessions."""
import base64
import json
import secrets

from . import (
    __version__, passage_index, candidates, editions, graph, graph_tools,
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
    def __init__(self, home, domain, folder, scratch):
        self.home, self.domain = home, identity(domain)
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
            return dict(version=__version__, domain=self.domain, semantic=self.encoder is not None,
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
            return self.accept_locked(db, pid, author)

    def accept_locked(self, db, pid, author):
        # Any failed anchor check rolls back the pending-to-accepted transition.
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
        if action == "raw_doc":
            return self.raw_doc(p["doc"])
        if action == "quick_accept":
            return self.quick_accept(p)
        if action == "dismiss_candidate":
            return self.dismiss_candidate(p["key"], restore=False)
        if action == "restore_dismissed":
            return self.dismiss_candidate("all", restore=True)
        if action == "get_config":
            return services_config.public_config(self.home)
        if action == "save_parser":
            return services_config.save_parser_config(self.home, p.get("parser"))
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
        raise SourceError("invalid_action")
