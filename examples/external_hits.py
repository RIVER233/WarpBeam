"""Offline LightRAG /query/data shape and a second index over the same synthetic evidence."""
import hashlib
import json
import tempfile

from warpbeam.interop import SourceMap
from warpbeam.sdk import WarpBeam


def lightrag_ids(response):
    data = response.get("data")
    if response.get("status") != "success" or not isinstance(data, dict) or not isinstance(data.get("chunks"), list):
        raise ValueError("invalid_query_result")
    ids = []
    for chunk in data["chunks"]:
        key = chunk.get("chunk_id") if isinstance(chunk, dict) else None
        if not isinstance(key, str) or not key.strip():
            raise ValueError("missing_chunk_id")
        ids.append(key)
    return ids


def demo(home):
    wb = WarpBeam(home)
    wb.ingest_text("lab", "A", 1, "Trial 🌊 20 °C.\n\nNo increase at 5 ms.")
    grant = wb.grant("finder", "lab", documents=["A"])
    reader = wb.reader(grant["token"])
    hit = reader.search("Trial")["results"][0]
    page = reader.read(hit["ref"])
    first, second = page["passages"]
    items = [dict(ref=first["ref"], start=6, end=13,
                  sha256=hashlib.sha256("🌊 20 °C".encode()).hexdigest()), dict(ref=second["ref"])]
    snapshot = page["snapshot_id"]
    sources = SourceMap("lab/light/build7", snapshot, [("chunk-x", items)])
    response = {"status": "success", "data": {"chunks": [
        {"chunk_id": "chunk-x", "reference_id": "1", "content": "Untrusted result"}]}}
    found = sources.resolve(reader, "lab/light/build7", lightrag_ids(response))
    other = SourceMap("lab/other/build2", snapshot, [("unit-9", items)])
    assert other.resolve(reader, "lab/other/build2", ["unit-9"]) == found
    assert found["results"][0]["status"] == "located"
    return found


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(demo(tmp), ensure_ascii=False, indent=2))
