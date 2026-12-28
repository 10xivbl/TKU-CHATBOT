"""Wipe the indexed data so a new dataset can be loaded from scratch.

Usage:  python -m scripts.06_reset
Deletes: the Qdrant collection, every node/relationship in Neo4j, and data/chunks_*.jsonl.
Does NOT touch your .env, your source files (pages.jsonl, PDFs) or the Docker containers.
Afterwards run: 02_init_databases -> 00_pages_to_chunks <new file> -> 03_embed_and_index
"""
import sys, glob, os
from qdrant_client import QdrantClient
from neo4j import GraphDatabase
from tku_rag import config as c

files = glob.glob("data/chunks_*.jsonl") + glob.glob("data/chunks_*.src")
print("This will permanently delete:")
print(f"  - Qdrant collection '{c.QDRANT_COLLECTION}' at {c.QDRANT_URL}")
print(f"  - ALL nodes and relationships in Neo4j at {c.NEO4J_URI}")
print(f"  - chunk files: {files or 'none found'}")
if input("Type 'yes' to continue: ").strip().lower() != "yes":
    sys.exit("Cancelled. Nothing was deleted.")

q = QdrantClient(url=c.QDRANT_URL)
if q.collection_exists(c.QDRANT_COLLECTION):
    q.delete_collection(c.QDRANT_COLLECTION)
    print("Qdrant: collection deleted")
else:
    print("Qdrant: collection did not exist")

with GraphDatabase.driver(c.NEO4J_URI, auth=(c.NEO4J_USER, c.NEO4J_PASSWORD)) as d, d.session() as s:
    while True:  # delete in batches so a large graph doesn't run out of memory
        n = s.run("MATCH (n) WITH n LIMIT 10000 DETACH DELETE n RETURN count(*) AS n").single()["n"]
        if n == 0: break
    print("Neo4j: all nodes deleted")

for f in files:
    os.remove(f)
print("Chunk files removed:", len(files))
print("Done. Next: python -m scripts.02_init_databases")
