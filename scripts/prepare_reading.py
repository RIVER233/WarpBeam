"""Reconstruct full-text PLOS ONE records from pinned Europe PMC JATS articles."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

PREFIX = "10.1371/journal.pone."


def digest(value):
    return sha256(value.encode()).hexdigest()


def clean(text):
    return " ".join(text.split())


def article(path, pmids):
    tree = ET.parse(path)
    meta = tree.find("front/article-meta")
    doi = meta.findtext("article-id[@pub-id-type='doi']").lower()
    title = clean("".join(meta.find("title-group/article-title").itertext()))
    refs = {}
    for extra in tree.findall("sub-article"):
        tree.getroot().remove(extra)
    for entry in tree.findall(".//ref-list//ref"):
        for link in entry.iter():
            kind = link.get("ext-link-type") or link.get("pub-id-type")
            raw = link.get("{http://www.w3.org/1999/xlink}href") or link.text or ""
            if kind == "doi":
                ref = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", raw.lower()).strip()
                if re.fullmatch(r"10\.\d{4,9}/\S+", ref):
                    refs[entry.get("id")] = ref
                    break
            if kind in ("pmid", "pubmed") and raw in pmids:
                refs[entry.get("id")] = pmids[raw]
    cites = set()

    def render(node):
        if node.tag == "ref-list" or (node.tag == "title" and clean("".join(node.itertext())).lower() == "references"):
            return ""
        parts = [node.text or ""]
        for child in node:
            parts.append(render(child))
            if child.get("ref-type") == "bibr":
                for rid in child.get("rid", "").split():
                    if rid in refs:
                        dest = refs[rid]
                        parts.append(" [ doi:" + dest + " ] ")
                        cites.add(dest)
            parts.append(child.tail or "")
        value = "".join(parts)
        if node.tag in ("title", "p", "sec", "table-wrap", "fig", "list-item", "disp-formula"):
            return "\n\n" + value + "\n\n"
        if node.tag in ("tr", "th", "td"):
            return " " + value + " "
        return value

    body = tree.find("body")
    if body is None or not doi.startswith(PREFIX):
        raise ValueError(path.name)
    abstract = " ".join(clean("".join(el.itertext())) for el in meta.findall("abstract"))
    blocks = [clean(s) for s in render(body).split("\n\n") if clean(s)]
    record = "\n\n".join(["doi:" + doi + " " + title, abstract, *blocks])
    return dict(doi=doi, title=title, text=record, cites=sorted(cites-{doi}),
                body_chars=len(" ".join(blocks)))


def graph_of(docs):
    names = {row["doi"]: key for key, row in docs.items()}
    if len(names) != len(docs):
        raise ValueError("duplicate DOI")
    return {k: sorted(names[ref] for ref in d["cites"] if ref in names) for k, d in docs.items()}


def tasks(docs):
    """Prefer variety of seeds and target pairs, without using retrieval ranks."""
    graph = graph_of(docs)
    chains = [(a, b, c) for a in graph for b in graph[a] for c in graph[b]
              if c != a and c not in graph[a]]
    by_seed = {a for a, b, c in chains}
    reach = {a: set(graph[a]).union(*(graph[b] for b in graph[a])) for a in by_seed}
    words = {k: set(re.findall(r"[a-z]{4,}", v["title"].lower())) for k, v in docs.items()}
    chosen = []
    used = set()
    taken = set()
    for a, b, c in sorted(chains, key=lambda t: digest("|".join(t))):
        if a in used or (b, c) in taken:
            continue
        bad = [x for x in by_seed if x not in (a, b, c) and reach[x].isdisjoint((b, c))]
        if not bad:
            continue
        def order(x):
            similarity = len(words[a] & words[x]) / max(1, len(words[a] | words[x]))
            return -similarity, abs(len(graph[x])-len(graph[a])), digest(a + "|" + x)

        used.add(a)
        taken.add((b, c))
        chosen.append(dict(seed=a, gold=[b, c], control=min(bad, key=order)))
    return chosen


def rebuild(root, manifest):
    pmids = manifest["pmids"]
    docs = {}
    for batch in manifest["batches"]:
        for name in batch:
            d = article(root / (name + ".xml"), pmids)
            if digest(d["text"]) != manifest["hashes"][name]:
                raise ValueError(f"article changed: {name}")
            docs[name] = d
    if tasks(docs) != [{k: t[k] for k in ("seed", "gold", "control")} for t in manifest["tasks"]]:
        raise ValueError("task graph changed")
    return docs


if __name__ == "__main__":
    root = Path(sys.argv[1])
    manifest = json.loads(Path(__file__).with_name("reading_tasks.json").read_bytes())
    docs = rebuild(root, manifest)
    print(len(docs), "articles verified")
