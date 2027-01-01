"""Bounded static Python call evidence over a reader's current approved sources."""
import ast
from collections import Counter, deque
import hashlib
import json
import re

from . import access, ranges
from .contracts.evidence import Reference

TOOL = "trace_call"
SCHEMA = ranges._schema(
    TOOL, "Follow Python module functions in a search hit's file. Each static hop has caller, "
    "call site and target anchors. From an entry, use callee. From an endpoint, use caller. "
    "Optional via filters the first neighbor by name. Recheck an ordered path with verify=[hop IDs]. "
    "Dynamic dispatch and runtime execution are not established.",
    dict(ref=ranges._REF, symbol={"type": "string", "maxLength": 128},
         via={"type": "string", "maxLength": 128}, direction={"enum": ["callee", "caller"]},
         depth={"type": "integer", "minimum": 1, "maximum": 3},
         verify={"type": "array", "items": ranges._HASH, "minItems": 1, "maxItems": 3}),
    ["ref", "symbol"])
VERIFY = "verify_chain"
VERIFY_SCHEMA = ranges._schema(
    VERIFY, "Verify a proposed Python call chain in order, starting in the hit's file. "
    "Provide 2 to 4 function names, optionally module-qualified. Each static hop cites "
    "its call site and target definition. Optional modules align with functions, using null "
    "for unqualified entries. An unverified chain has no citations.",
    dict(ref=ranges._REF, functions={"type": "array", "minItems": 2, "maxItems": 4,
                                    "items": {"type": "string", "maxLength": 256}},
         modules={"type": "array", "minItems": 2, "maxItems": 4,
                  "items": {"type": ["string", "null"], "maxLength": 128}}),
    ["ref", "functions"])
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_MAX_EDGES = 8


class Scope(ast.NodeVisitor):
    """Collect possible shadowing bindings. Never attribute nested calls to their parent."""
    def __init__(self, body):
        self.bound = Counter()
        self.calls = []
        self.imports = {}
        for statement in body:
            self.visit(statement)

    def visit_FunctionDef(self, node):
        self.bound[node.name] += 1

    visit_AsyncFunctionDef = visit_ClassDef = visit_FunctionDef

    def visit_Lambda(self, node):
        pass

    def visit_Name(self, node):
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.bound[node.id] += 1

    def visit_Import(self, node):
        for item in node.names:
            name = item.asname or item.name
            if "." not in name:
                self.imports[name] = (node.lineno, item.name.replace(".", "/") + ".py")
        self.generic_visit(node)

    def visit_alias(self, node):
        self.bound[node.asname or node.name.split(".")[0]] += 1

    def visit_ExceptHandler(self, node):
        self.bound[node.name] += 1
        self.generic_visit(node)

    def visit_MatchAs(self, node):
        self.bound[node.name] += 1
        self.generic_visit(node)

    visit_MatchStar = visit_MatchAs

    def visit_MatchMapping(self, node):
        self.bound[node.rest] += 1
        self.generic_visit(node)

    def visit_Call(self, node):
        self.calls.append(node.func)
        self.generic_visit(node)


class Module:
    def __init__(self, doc):
        self.doc = doc
        tree = ast.parse(doc.body)
        self.starts = [0] + [m.end() for m in re.finditer("\n", doc.body)]
        self.functions = {}
        self.names = {}
        self.modules = {}
        bound = Scope(tree.body).bound
        if "*" in bound:
            return
        path = doc.key[1]
        for node in tree.body:
            if isinstance(node, _FUNCTIONS) and bound[node.name] == 1:
                if not node.decorator_list:
                    self.functions[node.name] = node
                    self.names[node.name] = path, node.name
            elif isinstance(node, ast.Import):
                for item in node.names:
                    name = item.asname or item.name
                    if bound[name] == 1 and "." not in name:
                        self.modules[name] = item.name.replace(".", "/") + ".py"
            elif isinstance(node, ast.ImportFrom) and node.module and node.level <= 1:
                folder = path.rpartition("/")[0] if node.level else ""
                other = (folder + "/" if folder else "") + node.module.replace(".", "/") + ".py"
                for item in node.names:
                    name = item.asname or item.name
                    if bound[name] == 1:
                        self.names[name] = other, item.name

    def calls(self, name):
        fn = self.functions[name]
        scope = Scope(fn.body)
        scope.bound.update(a.arg for a in ast.walk(fn.args) if isinstance(a, ast.arg))
        for expr in scope.calls:
            dest = None
            if isinstance(expr, ast.Name) and not scope.bound[expr.id]:
                dest = self.names.get(expr.id)
            elif isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
                base = expr.value.id
                if scope.bound[base] == 1 and base in scope.imports:
                    line, path = scope.imports[base]
                    if line < expr.lineno:
                        dest = path, expr.attr
                elif not scope.bound[base] and base in self.modules:
                    dest = self.modules[base], expr.attr
            yield expr, dest

    def point(self, node, *, full_line=False):
        # Python AST columns are UTF-8 byte offsets. Text anchors count code points.
        start = self.starts[node.lineno - 1]
        body = self.doc.body
        stop = body.find("\n", start)
        line = body[start:stop if stop >= 0 else len(body)]
        col = len(line.encode()[:node.col_offset].decode())
        end = min(len(line), col + 240)
        if not isinstance(node, _FUNCTIONS):
            if node.end_lineno != node.lineno:
                return None
            end = len(line.encode()[:node.end_col_offset].decode())
            if end - col > 240:
                return None
        if full_line and len(line) <= 480:
            col, end = 0, len(line)
        quote, _ = self.doc.span(start + col, start + end)
        domain, path, rev = self.doc.key
        anchor = dict(schema="anchor/1", domain=domain, doc_id=path, revision=rev,
                      source_sha256=self.doc.source, representation_id=self.doc.rid,
                      start=start + col, end=start + end, quote_sha256=ranges._hash(quote))
        return dict(line=node.lineno, text=quote, anchor=anchor)

    def definition(self, name):
        return dict(self.point(self.functions[name]), symbol=name)


class Graph:
    def __init__(self, db, ref):
        self.db, self.domain = db, ref.domain
        self.modules = {}
        self.remaining = 8 * 1024 * 1024
        self.skipped = False
        self.unresolved = 0
        self.reverse = None
        self.scanned = 0
        rows = db.execute("""SELECT doc_id,revision,length(payload) FROM heads
            WHERE source_id=? AND payload IS NOT NULL AND substr(doc_id,-3)='.py'
            ORDER BY doc_id LIMIT 513""", (ref.domain,)).fetchall()
        ranges._require(len(rows) <= 512, "trace_limit")
        self.files = {path: (rev, size) for path, rev, size in rows}

    def module(self, path):
        if path not in self.files:
            return None
        if path not in self.modules:
            rev, size = self.files[path]
            self.modules[path] = None
            if size <= min(self.remaining, 1024 * 1024):
                self.remaining -= size
                try:
                    doc = ranges.current(self.db, self.domain, path, rev)
                    if not doc.incomplete and len(doc.body) <= size:
                        self.modules[path] = Module(doc)
                except (SyntaxError, RecursionError, ValueError):
                    pass
            if self.modules[path] is None:
                self.skipped = True
        return self.modules[path]

    def outgoing(self, src):
        mod = self.module(src[0])
        try:
            calls = list(mod.calls(src[1]))
        except RecursionError:
            self.skipped = True
            return
        self.scanned += len(calls)
        ranges._require(self.scanned <= 50000, "trace_limit")
        for expr, dest in calls:
            other = self.module(dest[0]) if dest else None
            if other and dest[1] in other.functions:
                yield src, expr, dest
            else:
                self.unresolved += 1

    def neighbors(self, key, reverse):
        if not reverse:
            return self.outgoing(key)
        if self.reverse is None:
            self.reverse = {}
            for path in self.files:
                mod = self.module(path)
                if mod:
                    for name in mod.functions:
                        for edge in self.outgoing((path, name)):
                            self.reverse.setdefault(edge[2], []).append(edge)
        return self.reverse.get(key, ())

    def verify_chain(self, ref, functions):
        """Check only the requested edges. The exploration display cap does not apply."""
        def matches(key, requested):
            path, name = key
            module, _, symbol = requested.rpartition(".")
            return name == symbol and (not module or path == module.replace(".", "/") + ".py")

        def failure(index, reason):
            return dict(schema="verify-chain/1", status="unverified", failed_hop=index,
                        reason=reason, citations=[], hops=[])

        key = ref.doc_id, functions[0].split(".")[-1]
        if not matches(key, functions[0]) or key[1] not in self.module(key[0]).functions:
            return failure(1, "unresolved_entry")
        hops, citations = [], []
        for index, requested in enumerate(functions[1:], 1):
            # Distinct modules with the same function name require qualification.
            # Multiple calls to one definition establish the same static relation.
            sites = {}
            for _, expr, dest in self.outgoing(key):
                if matches(dest, requested):
                    sites.setdefault(dest, []).append(expr)
            if self.skipped:
                return failure(index, "incomplete_scan")
            if not sites:
                return failure(index, "unresolved_call")
            if len(sites) > 1:
                options = sorted(path[:-3].replace("/", ".") for path, _ in sites)
                return dict(failure(index, "ambiguous_target"), candidate_modules=options[:8])
            dest, nodes = next(iter(sites.items()))
            caller, target = self.module(key[0]), self.module(dest[0])
            node = min(nodes, key=lambda n: (n.lineno, n.col_offset))
            site = caller.point(node, full_line=True)
            if site is None:
                return failure(index, "unmapped_site")
            definition = target.point(target.functions[dest[1]], full_line=True)
            for mod, role, point in ((caller, "site", site), (target, "definition", definition)):
                text, _ = ranges._verified_span(mod.doc, point["anchor"])
                ranges._require(text == point["text"], "unresolved")
                citations.append(dict(point, hop=index, role=role))
            hops.append(dict(caller=key[1], target=dest[1], site_count=len(nodes),
                             site=len(citations) - 2, definition=len(citations) - 1))
            key = dest
        return dict(schema="verify-chain/1", status="verified_static", hops=hops, citations=citations)

    def walk(self, root, reverse, depth, verify, via):
        mod = self.module(root[0])
        ranges._require(mod and root[1] in mod.functions, "unresolved_symbol")
        edges, links = [], {}
        queue = deque([(root, 1)])
        visited = {root}
        truncated = False
        while queue and not truncated:
            key, level = queue.popleft()
            for src, expr, dest in self.neighbors(key, reverse):
                if via and level == 1 and (src if reverse else dest)[1] != via:
                    continue
                if len(edges) == _MAX_EDGES:
                    truncated = True
                    break
                site = self.module(src[0]).point(expr)
                if not site:
                    self.unresolved += 1
                    continue
                proof = dict(caller=self.module(src[0]).definition(src[1]), site=site,
                             target=self.module(dest[0]).definition(dest[1]))
                hop = hashlib.sha256(json.dumps(proof, sort_keys=True).encode()).hexdigest()
                nxt = src if reverse else dest
                links[hop] = key, nxt
                edges.append(dict(proof, hop=hop, depth=level))
                if level < depth and nxt not in visited:
                    visited.add(nxt)
                    queue.append((nxt, level + 1))
        result = dict(schema="trace-call/1", status="static" if edges else "no_static_edges",
                      edges=edges, truncated=truncated, skipped_sources=self.skipped,
                      unresolved_calls=self.unresolved)
        if verify:
            key = root
            for i, hop in enumerate(verify):
                if hop not in links or links[hop][0] != key:
                    return dict(result, status="unverified", failed_hop=i + 1)
                key = links[hop][1]
            result.update(status="verified_static", verified=verify)
        return result


def preview(db, query, hits, seen=None):
    """Small static leads. Never treat them as verified citations."""
    if not hits:
        return
    hit = hits[0]
    doc = hit["doc_id"]
    if not doc.endswith(".py"):
        return
    from .code_search import _PY_DEF
    words = re.findall(r"[A-Za-z_]\w*", query)
    defined = set(_PY_DEF.findall(hit["snippet"]))
    symbol = next((w for w in words if w in defined and w != doc[:-3]), None)
    if not symbol and doc[:-3] in defined and doc[:-3] in words:
        symbol = doc[:-3]
    if not symbol:
        return
    ref = Reference.parse(hit["ref"])
    graph = Graph(db, ref)
    mod = graph.module(doc)
    if not mod or symbol not in mod.functions:
        return
    extras = set(words) - {symbol, doc[:-3], "def", "py", "path"}
    root = doc, symbol
    previous = seen.get(hit["ref"], {}).get(symbol, set()) if seen else set()
    # Rebuild against the authorized snapshot. Keep only fingerprints between calls.
    queue = deque([(root, 1)])
    visited = {root}
    choices = {}
    while queue and len(choices) < 128:
        key, level = queue.popleft()
        for src, expr, dest in graph.outgoing(key):
            if level == 1 and dest not in visited:
                queue.append((dest, 2))
                visited.add(dest)
            row = (src[0], src[1], expr.lineno, dest[0], dest[1],
                   graph.module(dest[0]).functions[dest[1]].lineno)
            if row in choices:
                continue
            source = graph.module(src[0])
            start = source.starts[expr.lineno - 1]
            line = source.doc.body[start:start + 480].partition("\n")[0].strip()
            assigned = set(re.findall(r"(\w+)\s*=(?!=)", line))
            score = (not bool(assigned & extras), -len(set(re.findall(r"\w+", line)) & extras))
            choices[row] = (level, score, line)
            if len(choices) == 128:
                break
    if not choices:
        return
    # Prefer distinct branches over multiple sites calling the same target.
    # A variable named in the query may identify a branch worth expanding first.
    focus = min((r for r in choices if choices[r][0] == 1),
                key=lambda r: choices[r][1], default=None)
    if focus and choices[focus][1][1] == 0:
        focus = None
    distinct = {}
    repeated = []
    for row in sorted(choices, key=lambda r: choices[r][:2]):
        link = row[:2] + row[3:5]
        if link in distinct:
            repeated.append(row)
        else:
            distinct[link] = row
    ordered = list(distinct.values())
    if focus:
        children = [r for r in ordered if r[:2] == focus[3:5]]
        ordered = list(dict.fromkeys([focus, *children[:3], *ordered]))
    rows, depth, context = [], [], []
    targets = Counter(row[:2] for row in distinct.values())
    sites = Counter(row[:2] + row[3:5] for row in choices)
    truncated = len(choices) == 128
    for row in ordered + repeated:
        if branch_id(row) in previous:
            continue
        level, _, line = choices[row]
        if len(rows) >= _MAX_EDGES or len(json.dumps(rows + [row], ensure_ascii=False)) > 1400:
            truncated = True
            break
        rows.append(list(row))
        depth.append(level)
        # Spend context only on competing choices for the same caller.
        if sites[row[:2] + row[3:5]] > 1:
            clue = line[:56]
        elif targets[row[:2]] > 1:
            clue = line[:36]
        else:
            clue = ""
        context.append(clue)
    if rows:
        hit["static_calls"] = dict(entry=symbol, line=mod.functions[symbol].lineno,
            columns=["file", "caller", "site", "target_file", "callee", "definition"],
            rows=rows, depth=depth, context=context, truncated=truncated,
            skipped_sources=graph.skipped)


def branch_id(row):
    return hashlib.sha256(json.dumps(list(row)).encode()).digest()


def trace(service, token, args):
    ranges._require(isinstance(args, dict) and {"ref", "symbol"} <= args.keys()
                    and args.keys() <= SCHEMA["inputSchema"]["properties"].keys())
    symbol = args["symbol"]
    direction, depth = args.get("direction", "callee"), args.get("depth", 2)
    ranges._require(isinstance(symbol, str) and len(symbol) <= 128 and symbol.isidentifier()
                    and direction in ("caller", "callee") and type(depth) is int and 1 <= depth <= 3
                    and isinstance(args["ref"], str) and len(args["ref"]) <= 420)
    via = args.get("via")
    if "via" in args:
        ranges._require(isinstance(via, str) and len(via) <= 128 and via.isidentifier())
    verify = args.get("verify", [])
    if "verify" in args:
        ranges._require(isinstance(verify, list) and 1 <= len(verify) <= depth and all(
            isinstance(x, str) and re.fullmatch("[0-9a-f]{64}", x) for x in verify))
    return _run(service, token, args["ref"], lambda graph, ref: graph.walk(
        (ref.doc_id, symbol), direction == "caller", depth, verify, via))


def verify_chain(service, token, args):
    ranges._require(isinstance(args, dict) and set(args) in ({"ref", "functions"}, {"ref", "functions", "modules"})
                    and isinstance(args["ref"], str) and len(args["ref"]) <= 420)
    names = args["functions"]
    ranges._require(isinstance(names, list) and 2 <= len(names) <= 4 and all(
        isinstance(name, str) and len(name) <= 256 and all(
            part.isidentifier() and len(part) <= 128 for part in name.split(".")) for name in names))
    modules = args.get("modules")
    if "modules" in args:
        ranges._require(isinstance(modules, list) and len(modules) == len(names))
        qualified = []
        for name, module in zip(names, modules):
            if module is None:
                qualified.append(name)
                continue
            ranges._require(isinstance(module, str) and len(module) <= 128 and all(
                part.isidentifier() for part in module.split(".")))
            prefix, _, fn = name.rpartition(".")
            ranges._require(not prefix or prefix == module)
            qualified.append(module + "." + fn)
        names = qualified
    return _run(service, token, args["ref"], lambda graph, ref: graph.verify_chain(ref, names))


def _run(service, token, raw_ref, operation):
    ref = Reference.parse(raw_ref)
    with service._read_connection() as db:
        db.execute("BEGIN")
        grant = access.authorize(db, token)
        ranges._require(grant["role"] == "reader" and grant["domain"] == ref.domain, "denied")
        access.check_document(grant["documents"], ref.doc_id)
        with access.read_view(db, grant) as (view, _):
            graph = Graph(view, ref)
            ranges._require(ref.doc_id in graph.files, "unresolved")
            ranges._require(graph.files[ref.doc_id][0] == ref.revision, "stale")
            mod = graph.module(ref.doc_id)
            ranges._require(mod and mod.doc.source == ref.sha256, "unresolved")
            mod.doc.hit(view, ref)
            return operation(graph, ref)
