"""Bounded, text-free fingerprints and conservative passage alignment."""
import hashlib
import re

from .contracts import SourceError
from .contracts.evidence import Reference
from .ingestion import chunk_digest

NUMBER = re.compile(r"^\s*(§(?:\d+\.)*\d+|\d+[)、])\s+")
WORD = re.compile(r"[一-鿿]|[^\W_一-鿿]+")
MODAL = re.compile(r"\b(?:must|shall|should|may|can|not|never|required|optional)\b|必须|应当|不得|禁止|可以|不应", re.I)
LIMIT = 2048


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def profile(text, ordinal, context):
    label = NUMBER.match(text)
    body = text[label.end():] if label else text
    words = WORD.findall(body.casefold())
    first = re.split(r"[。！？]|[.!?](?:\s|$)", body, maxsplit=1)[0]
    lead = digest(first) if len(WORD.findall(first)) >= 10 and first != body else None
    return dict(ordinal=ordinal, lead=lead, label=label[1] if label else None, body=digest(body),
                modality=digest(str(MODAL.findall(body.casefold()))),
                exact=digest(text), context=context, numbers=digest(str(re.findall(r"[+−-]?\d+(?:\.\d+)?%?", body))),
                words=sorted({digest(w)[:24] for w in words[:128]}))


def passages(db, anchor):
    """Only call after authorization and resolution of a current anchor."""
    key = (anchor.domain, anchor.doc_id, anchor.revision)
    indexed = db.execute("SELECT digest FROM indexed WHERE domain=? AND doc_id=? AND revision=?", key).fetchone()
    rows = db.execute("""SELECT ordinal,body,chunk_id,page FROM passages
        WHERE domain=? AND doc_id=? AND revision=? ORDER BY ordinal LIMIT ?""", (*key, LIMIT+1))
    out, chunks, context = [], [], None
    parents = {}
    for index, (ordinal, text, chunk, page) in enumerate(rows):
        if index == LIMIT:
            raise SourceError("edition_budget")
        if ordinal != index or chunk != chunk_digest(page, ordinal, text):
            raise SourceError("index_mismatch")
        heading = re.match(r"^(#{1,6})\s+", text)
        if heading:
            level = len(heading[1])
            parents = {k:v for k,v in parents.items() if k < level}
            parents[level] = text
            context = digest("\n".join(parents.values()))
        elif (len(text) <= 60 and "\n" not in text
              and not re.search(r"[。！？.!?;；,，]", text)
              and (re.search(r"机构|部门|适用范围|分支|范围|第.+[章篇节]|branches|scope|department|abstract|introduction|exceptions|limitations|security considerations|appendix", text, re.I)
                   or text.endswith((":", "：")))):
            parents = {1: text}
            context = digest(text)
        item = profile(text, ordinal, context)
        ref = str(Reference(*key, anchor.sha256, chunk))
        out.append((ref, item))
        chunks.append(chunk)
    if not indexed or digest("".join(chunks)) != indexed[0]:
        raise SourceError("index_mismatch")
    return out


def align(old, candidates):
    """Return a review lead only. Ambiguous matches carry no preferred reference."""
    exact = [(ref, row) for ref, row in candidates if old["body"] == row["body"]]
    if len(exact) > 1:
        return {"change": "ambiguous"}
    if exact:
        ref, new = exact[0]
        if old["context"] != new["context"]:
            kind = "context"
        elif old["label"] != new["label"]:
            kind = "renumbered"
        elif old["ordinal"] != new["ordinal"]:
            kind = "moved"
        elif old["exact"] != new["exact"]:
            kind = "format"
        else:
            kind = "identical"
        result = dict(change=kind, candidate=ref)
        if old["context"] is None and new["context"] is None and kind in ("identical", "moved", "renumbered", "format"):
            result["context_unknown"] = True
        return result

    # A paragraph may keep the opening sentence while later text is rewritten.
    # Never let a repeated opening select a target by order alone.
    opening = [(r, row) for r, row in candidates if old["lead"] and row["lead"] == old["lead"]]
    if len(opening) > 1:
        return {"change": "ambiguous"}
    if opening:
        ref, new = opening[0]
        return _changed(old, new, ref, "opening")
    words = set(old["words"])
    ranked = []
    for ref, row in candidates:
        overlap = len(words.intersection(row["words"]))
        score = 2*overlap / max(1, len(words)+len(row["words"]))
        if overlap >= 2 and score >= 0.55:
            ranked.append((score, ref, row))
    ranked.sort(key=lambda r: r[0], reverse=True)
    if not ranked:
        return {"change":"unmatched"}
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 0.12:
        return {"change":"ambiguous"}
    _, ref, new = ranked[0]
    return _changed(old, new, ref, "overlap")


def _changed(old, new, ref, match):
    return dict(change="changed", match=match, candidate=ref, numbers_changed=old["numbers"] != new["numbers"],
                modal_words_changed=old["modality"] != new["modality"],
                context_changed=old["context"] != new["context"])
