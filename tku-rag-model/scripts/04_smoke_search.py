"""Quick retrieval check: python -m scripts.04_smoke_search "圖書館開放時間" """
import sys
from FlagEmbedding import BGEM3FlagModel
from qdrant_client import QdrantClient, models
from tku_rag import config as c

query = " ".join(sys.argv[1:]) or "圖書館開放時間"
m = BGEM3FlagModel(c.EMBED_MODEL, use_fp16=True)
o = m.encode([query], return_dense=True, return_sparse=True)
sp = o["lexical_weights"][0]
q = QdrantClient(url=c.QDRANT_URL)
res = q.query_points(
    c.QDRANT_COLLECTION,
    prefetch=[
        models.Prefetch(query=o["dense_vecs"][0].tolist(), using="dense", limit=20),
        models.Prefetch(query=models.SparseVector(indices=[int(k) for k in sp], values=[float(v) for v in sp.values()]),
                        using="sparse", limit=20),
    ],
    query=models.FusionQuery(fusion=models.Fusion.RRF), limit=5, with_payload=True,
).points
for p in res:
    print(f"{p.score:.3f}  {p.payload['title']}  {p.payload['url']}\n   {p.payload['text'][:80]}")
