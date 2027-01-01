"""Build a checksum-pinned ACL title/abstract/DOI graph. Never index citation sentences."""
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET
import zipfile

VENUES = "P16 P17 P18 P19 D16 D17 D18 D19 N16 N18 N19 2020.acl 2020.emnlp 2020.findings 2021.acl 2021.naacl 2021.emnlp 2021.findings".split()
ARCHIVE = "2817a40789373ce54e9dbafea64c016290bf105b"
ANTHOLOGY = "4edf1a2747b6fd54a13beb27fb0b8364843a9967"


def digest(s):
    return sha256(s.encode()).hexdigest()


def normalize(title):
    return re.sub("[^a-z0-9]", "", (title or '').casefold())


def text(el):
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def load(root):
    papers, titles, pins = {}, defaultdict(list), {}
    for venue in VENUES:
        raw = (root / (venue + ".xml")).read_bytes()
        pins[venue] = sha256(raw).hexdigest()
        for paper in ET.fromstring(raw).findall("volume/paper"):
            doi = paper.findtext("doi", "")
            title, abstract = text(paper.find("title")), text(paper.find("abstract"))
            if not doi.startswith("10.18653/v1/") or len(normalize(title)) < 16 or len(abstract) < 100:
                continue
            key = doi.split("/")[-1]
            titles[normalize(title)].append(key)
            papers[key] = dict(doi=doi, title=title, abstract=abstract)
    edges = defaultdict(dict)
    with zipfile.ZipFile(root / "acl.zip") as archive:
        for n in range(1, 9):
            raw = archive.read(f"acl-citation-dataset-{ARCHIVE}/data/aclDataset-{n}.json")
            pins[str(n)] = sha256(raw).hexdigest()
            for row in json.loads(raw):
                a = row["Url"].rstrip("/").split("/")[-1]
                if a not in papers or titles[normalize(row["Title"])] != [a]:
                    continue
                for sentence, refs in zip(row["Sentences"], row["CitedPaperIndexList"], strict=True):
                    for idx in refs:
                        match = titles.get(normalize(row["CitedPaperTitle"].get(str(idx), "")), [])
                        if len(match) != 1 or match[0] == a:
                            continue
                        b = match[0]
                        edges[a].setdefault(b, [])
                        if len(refs) == 1:
                            clean = " ".join(re.sub(r"%cite\{.*?\}%", " ", sentence).split())
                            if 60 <= len(clean) <= 400 and "%cite" not in clean and "10.18653/" not in clean:
                                edges[a][b].append(clean)
    return papers, edges, pins


def split(papers, edges, fold, count):
    group = {a for a in papers if int(digest(a), 16) % 2 == fold}
    graph = {a: sorted(group.intersection(bs)) for a, bs in edges.items() if a in group}
    nodes = {a for a in graph if graph[a]}.union(*graph.values())
    docs = {}
    for a in sorted(nodes):
        paper = papers[a]
        cites = graph.get(a, [])
        parts = ["doi:" + paper["doi"] + " " + paper["title"], paper["abstract"]]
        if cites:
            parts.append(" ".join("doi:" + papers[b]["doi"] for b in cites))
        docs[a] = dict(text="\n\n".join(parts), cites=cites)

    choices = []
    for a, bs in graph.items():
        for b in bs:
            if len(bs) < 2 or len(graph.get(b, [])) < 2 or not edges[a][b]:
                continue
            for c in graph[b]:
                if c not in bs and c != a and edges[b][c]:
                    choices.append((a, b, c))
    tasks, used = [], set()
    for a, b, c in sorted(choices, key=lambda t: digest("|".join(t))):
        if not used.isdisjoint([a, b, c]):
            continue
        left, right = edges[a][b][0], edges[b][c][0]
        if any(q in docs[k]["text"] for k in (a, b, c) for q in (left, right)):
            continue
        used.update([a, b, c])
        tasks.append(dict(seed=a, gold=[b, c], query=left + " " + right))
        if len(tasks) == count:
            break
    if len(tasks) != count:
        raise ValueError("insufficient disjoint chains")
    for case in tasks:
        # Keep the identical question but rotate to an unrelated seed for a negative control.
        for other in sorted(tasks, key=lambda t: digest(case["seed"] + "|" + t["seed"])):
            root = other["seed"]
            reach = set(graph[root]).union(*(graph.get(n, []) for n in graph[root]))
            if reach.isdisjoint(case["gold"]) and root != case["seed"]:
                case["control"] = root
                break
        if "control" not in case:
            raise ValueError("missing control")
    return dict(docs=docs, tasks=tasks)


def prepare(root):
    papers, edges, pins = load(root)
    manifest = dict(inputs=pins)
    for i, (name, count) in enumerate([("dev", 32), ("test", 96)]):
        sample = split(papers, edges, i, count)
        raw = json.dumps(sample, sort_keys=True)
        manifest[name] = dict(sha256=digest(raw), papers=len(sample["docs"]),
                              citations=sum(len(d["cites"]) for d in sample["docs"].values()),
                              tasks=[{k: v for k, v in t.items() if k != "query"} for t in sample["tasks"]])
        (root / (name + ".json")).write_bytes(raw.encode())
    return manifest


if __name__ == "__main__":
    frozen = json.loads(Path(__file__).with_name("acl_paths.json").read_bytes())
    if prepare(Path(sys.argv[1])) != frozen:
        raise ValueError("ACL inputs or split differ from frozen manifest")
