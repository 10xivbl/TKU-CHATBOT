"""Second batch of candidate passages + the full academic calendar, for writing evaluation questions.
Run from the repo root: .venv/bin/python -I eval/sample_chunks2.py (seed 23; skips the passages in eval/cands.jsonl,
writes eval/cands2.jsonl and eval/cands2.txt)."""
import json, os, random
from qdrant_client import QdrantClient, models

S = os.path.dirname(os.path.abspath(__file__)) + os.sep  # eval/
PLAN = {"oieie.tku.edu.tw": 8, "sa.tku.edu.tw": 6, "lib.tku.edu.tw": 5, "ipc.tku.edu.tw": 4, "acad.tku.edu.tw": 4,
        "scholarship.in.tku.edu.tw": 3, "freshman.web.tku.edu.tw": 3, "tku.edu.tw": 3, "general.tku.edu.tw": 3,
        "sports.tku.edu.tw": 2, "english.tku.edu.tw": 2}
CAL = "https://acad.tku.edu.tw/get_page?t=rtdoc&rtdoc_id=OAA201&lang=tw"
random.seed(23)
qd = QdrantClient(url="http://localhost:6333")
seen = {json.loads(l)["id"] for l in open(S + "cands.jsonl")}
out, txt = [], []
for host, n in PLAN.items():
    pts = []
    for h in (host, "www." + host):
        off = None
        while True:
            got, off = qd.scroll("tku_chunks", limit=1000, offset=off, with_payload=True, scroll_filter=models.Filter(
                must=[models.FieldCondition(key="host", match=models.MatchValue(value=h))]))
            pts += got
            if off is None: break
    good = [p for p in pts if len(p.payload["text"]) >= 400 and (p.payload.get("chunk_index") or 0) <= 3
            and p.payload["id"] not in seen]
    out += random.sample(good, min(n, len(good)))
cal = qd.scroll("tku_chunks", limit=100, with_payload=True, scroll_filter=models.Filter(
    must=[models.FieldCondition(key="url", match=models.MatchValue(value=CAL))]))[0]
with open(S + "cands2.jsonl", "w") as f:
    for p in out + sorted(cal, key=lambda p: p.payload["chunk_index"]):
        f.write(json.dumps({k: p.payload.get(k) for k in ("id", "url", "title", "text")}, ensure_ascii=False) + "\n")
with open(S + "cands2.txt", "w") as f:
    for i, p in enumerate(out):
        f.write(f"#B{i} {p.payload['id']} {p.payload['url'][:100]}\n{p.payload['text'][:550]}\n\n")
    for p in sorted(cal, key=lambda p: p.payload["chunk_index"]):
        f.write(f"#CAL {p.payload['id']}\n{p.payload['text']}\n\n")
print(len(out), "passages,", len(cal), "calendar chunks")
