"""Whole source page for every test question (all chunks of the gold chunk's URL, in order) -> gold_pages.json.
A single chunk can miss what makes it readable (e.g. a calendar row without its year header).
Run from the repo root: .venv/bin/python -I eval/gold_pages.py"""
import json, os, sys, uuid

from qdrant_client import QdrantClient, models

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))  # repo root
from config import QDRANT_COLLECTION, QDRANT_URL  # noqa: E402

qd = QdrantClient(url=QDRANT_URL)
out = {}
for it in map(json.loads, open(os.path.join(HERE, "testset.jsonl"))):
    pages = []
    for cid in it["gold"]:
        url = qd.retrieve(QDRANT_COLLECTION, [str(uuid.uuid5(uuid.NAMESPACE_URL, cid))], with_payload=True)[0].payload["url"]
        pts = qd.scroll(QDRANT_COLLECTION, limit=500, with_payload=True, scroll_filter=models.Filter(
            must=[models.FieldCondition(key="url", match=models.MatchValue(value=url))]))[0]
        pts.sort(key=lambda p: p.payload["chunk_index"])
        title = pts[0].payload.get("title") or ""
        text = "\n".join(p.payload["text"].removeprefix(f"【{title}】\n") for p in pts)
        pages.append(f"{title} ({url})\n{text}")
    out[it["id"]] = pages
json.dump(out, open(os.path.join(HERE, "gold_pages.json"), "w"), ensure_ascii=False)
print({i: sum(map(len, v)) for i, v in out.items()})
