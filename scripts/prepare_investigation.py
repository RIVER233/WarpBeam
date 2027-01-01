"""Prepare a pinned HotpotQA subset. Only local inputs, no network or model."""
from hashlib import sha256
import json
from pathlib import Path
import sys

DATA = "c20b638ca82b21d04fe12e14ff417ad05153d4d215a65de54497fca4e972f7c6"


def sample(path):
    import pyarrow.parquet as pq

    if sha256(path.read_bytes()).hexdigest() != DATA:
        raise ValueError("unexpected HotpotQA parquet")
    data = pq.read_table(path)
    order = sorted(range(len(data)), key=lambda i: sha256(data["id"][i].as_py().encode()).digest())
    docs = {}
    tasks = []
    for i in order:
        row = data.slice(i, 1).to_pylist()[0]
        context, facts = row["context"], row["supporting_facts"]
        passages = dict(zip(context["title"], context["sentences"], strict=True))
        labels = list(zip(facts["title"], facts["sent_id"], strict=True))
        if len(passages) != 10 or len(set(facts["title"])) != 2:
            continue
        if not all(t in passages and 0 <= j < len(passages[t]) and passages[t][j].strip() for t, j in labels):
            continue
        if any(t in docs and docs[t] != s for t, s in passages.items()):
            continue
        docs.update(passages)
        tasks.append(dict(id=row["id"], kind=row["type"], query=row["question"], labels=labels))
        if len(tasks) == 128:
            break
    if len(tasks) != 128:
        raise ValueError("incomplete sample")
    return json.dumps(dict(docs=docs, tasks=tasks), sort_keys=True).encode()


if __name__ == "__main__":
    root = Path(sys.argv[1])
    raw = sample(root / "hotpot.parquet")
    (root / "hotpot.json").write_bytes(raw)
    print(sha256(raw).hexdigest())
