"""Embed chunks with BGE-M3 -> Qdrant (dense+sparse); write Page/Chunk graph -> Neo4j.

Usage: python -m scripts.03_embed_and_index [--only=chunks_x.jsonl] [--limit=N]
  Safe to re-run, and the way to apply incremental crawler exports (see tku_rag/chunks.py):
  - a page whose chunks are already stored with the same text is skipped (nothing is re-embedded)
  - a changed page has its old chunks deleted (Qdrant + Neo4j), then is indexed again
  - a page listed in data/inbox/tku_removed_*.txt is deleted
  --only=FILE   only the pages in that chunk file (still using each page's newest version)
  --limit=N     only the first N pages (quick test)
  Rebuild the knowledge graph (07, 09) afterwards, then restart the bot.

Input: JSONL, one chunk per line:
  {"id": "page123_0", "url": "...", "title": "...", "lang": "zh|en", "text": "...",
   "chunk_index": 0, "links": ["https://..."]}   # links optional (outgoing page links)
"""
import json, uuid, sys
from pathlib import Path
from tqdm import tqdm
from qdrant_client import QdrantClient, models
from neo4j import GraphDatabase
from tku_rag import config as c
from tku_rag.chunks import current_chunks, pages_to_index, stored_ids

BATCH = 32
pages, gone = current_chunks()
only = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--only=")), None)
if only:
    path = Path("data") / Path(only).name
    if not path.exists(): sys.exit(f"--only={only}: no such file in data/")
    wanted = {json.loads(l)["url"] for l in open(path, encoding="utf-8") if l.strip()}
    pages = {u: rs for u, rs in pages.items() if u in wanted}
limit = next((int(a.split("=")[1]) for a in sys.argv[1:] if a.startswith("--limit=")), None)
if limit: pages = dict(list(pages.items())[:limit])
if not pages and not gone:
    sys.exit("No chunks found: run script 00 first (expects data/chunks_*.jsonl)")

q = QdrantClient(url=c.QDRANT_URL)
driver = GraphDatabase.driver(c.NEO4J_URI, auth=(c.NEO4J_USER, c.NEO4J_PASSWORD))

def point_id(chunk_id: str) -> str:  # stable -> re-running upserts instead of duplicating
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))

# compare with what the index holds now
ids = [i for rs in pages.values() for i in stored_ids(rs)]
stored = {}
for i in tqdm(range(0, len(ids), 1000), desc="checking index"):
    for p in q.retrieve(c.QDRANT_COLLECTION, [point_id(x) for x in ids[i:i + 1000]], with_payload=["id", "text"], with_vectors=False):
        stored[p.payload["id"]] = p.payload["text"]
todo, had_old = pages_to_index(pages, stored)
stale = sorted((todo & had_old) | gone)  # their old chunks go first
print(f"{len(pages)} pages | to index: {len(todo)} ({len(todo & had_old)} changed) | "
      f"unchanged: {len(pages) - len(todo)} | removed: {len(gone)}")

for url in tqdm(stale, desc="deleting old chunks", disable=not stale):
    q.delete(c.QDRANT_COLLECTION, points_selector=models.FilterSelector(filter=models.Filter(
        must=[models.FieldCondition(key="url", match=models.MatchValue(value=url))])))
with driver.session() as s:
    s.run("UNWIND $u AS url MATCH (:Page {url:url})-[:HAS_CHUNK]->(ch:Chunk) DETACH DELETE ch", u=stale)
    s.run("UNWIND $u AS url MATCH (p:Page {url:url}) DETACH DELETE p", u=sorted(gone))

new_rows = [r for u in pages if u in todo for r in pages[u]]
if new_rows:
    import torch
    from FlagEmbedding import BGEM3FlagModel
    model = BGEM3FlagModel(c.EMBED_MODEL, use_fp16=torch.cuda.is_available())  # fp16 only helps on GPU
    for i in tqdm(range(0, len(new_rows), BATCH), desc="embedding"):
        batch = new_rows[i:i + BATCH]
        out = model.encode([r["text"] for r in batch], batch_size=BATCH, max_length=1024,
                           return_dense=True, return_sparse=True)
        points = []
        for r, dense, sparse in zip(batch, out["dense_vecs"], out["lexical_weights"]):
            points.append(models.PointStruct(
                id=point_id(r["id"]),
                vector={"dense": dense.tolist(),
                        "sparse": models.SparseVector(indices=[int(k) for k in sparse],
                                                      values=[float(v) for v in sparse.values()])},
                payload={k: r.get(k) for k in ("id", "url", "title", "lang", "text", "chunk_index", "page", "host", "type")},
            ))
        q.upsert(c.QDRANT_COLLECTION, points)

rows = [r for rs in pages.values() for r in rs]
# shortcut: MERGE rewrites the whole graph each run (~13 s at 40k chunks); write only changed pages if that gets slow
with driver.session() as s:
    G = 500
    for i in tqdm(range(0, len(rows), G), desc="graph"):
        g = [{"url": r["url"], "title": r.get("title"), "lang": r.get("lang"), "id": r["id"],
              "idx": r.get("chunk_index", 0)} for r in rows[i:i + G]]
        s.run("""UNWIND $rows AS r
                 MERGE (p:Page {url:r.url}) SET p.title=r.title, p.lang=r.lang
                 MERGE (c:Chunk {id:r.id}) SET c.chunk_index=r.idx
                 MERGE (p)-[:HAS_CHUNK]->(c)""", rows=g)
    links = [{"a": r["url"], "b": t} for r in rows for t in (r.get("links") or [])]
    for i in range(0, len(links), G):
        s.run("UNWIND $l AS x MERGE (a:Page {url:x.a}) MERGE (b:Page {url:x.b}) MERGE (a)-[:LINKS_TO]->(b)", l=links[i:i + G])
    # chain neighbouring chunks so retrieval can pull surrounding context
    s.run("""MATCH (p:Page)-[:HAS_CHUNK]->(c:Chunk)
             WITH p, c ORDER BY c.chunk_index
             WITH p, collect(c) AS cs
             WHERE size(cs) > 1
             UNWIND range(0, size(cs)-2) AS i
             WITH cs[i] AS a, cs[i+1] AS b MERGE (a)-[:NEXT]->(b)""")
print(f"Indexed {len(new_rows)} chunks, deleted old chunks of {len(stale)} pages. Qdrant count:", q.count(c.QDRANT_COLLECTION).count)
