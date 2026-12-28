"""Sample candidate passages from the live Qdrant index for writing the evaluation questions.
Run from the repo root: .venv/bin/python -I eval/sample_chunks.py <seed, 7 was used> eval/cands.jsonl"""
import json, random, sys
from qdrant_client import QdrantClient, models

PLAN = {"oieie.tku.edu.tw": 9, "sa.tku.edu.tw": 5, "lib.tku.edu.tw": 5, "scholarship.in.tku.edu.tw": 4,
        "enroll.tku.edu.tw": 3, "acad.enroll.tku.edu.tw": 3, "acad.tku.edu.tw": 3, "info.tku.edu.tw": 3,
        "sports.tku.edu.tw": 3, "safecampus.tku.edu.tw": 2, "welfare.tku.edu.tw": 2, "military.tku.edu.tw": 2,
        "gender.tku.edu.tw": 2, "ipc.tku.edu.tw": 2, "tku.edu.tw": 2, "about.tku.edu.tw": 3, "emi.tku.edu.tw": 2,
        "english.acad.tku.edu.tw": 2, "aiee.acad.tku.edu.tw": 2, "lanyang.tku.edu.tw": 2, "csie.tku.edu.tw": 2,
        "im.tku.edu.tw": 2, "adms.tku.edu.tw": 3, "general.tku.edu.tw": 2, "freshman.web.tku.edu.tw": 2,
        "graduate.tku.edu.tw": 2, "register.in.tku.edu.tw": 2, "spacerental.tku.edu.tw": 1, "fitness.sports.tku.edu.tw": 2}
random.seed(int(sys.argv[1]) if len(sys.argv) > 1 else 7)
qd = QdrantClient(url="http://localhost:6333")
out = []
for host, n in PLAN.items():
    pts = []
    for h in (host, "www." + host):
        off = None
        while True:
            got, off = qd.scroll("tku_chunks", limit=1000, offset=off, with_payload=True, scroll_filter=models.Filter(
                must=[models.FieldCondition(key="host", match=models.MatchValue(value=h))]))
            pts += got
            if off is None: break
    good = [p for p in pts if len(p.payload["text"]) >= 400 and (p.payload.get("chunk_index") or 0) <= 3]
    for p in random.sample(good, min(n, len(good))):
        out.append({"id": p.payload["id"], "url": p.payload["url"], "title": p.payload.get("title"),
                    "text": p.payload["text"]})
with open(sys.argv[2], "w") as f:
    for o in out: f.write(json.dumps(o, ensure_ascii=False) + "\n")
print(len(out))
