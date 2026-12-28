"""Create Qdrant collection (dense + sparse hybrid) and Neo4j constraints."""
from qdrant_client import QdrantClient, models
from neo4j import GraphDatabase
from tku_rag import config as c

q = QdrantClient(url=c.QDRANT_URL)
if not q.collection_exists(c.QDRANT_COLLECTION):
    q.create_collection(
        c.QDRANT_COLLECTION,
        vectors_config={"dense": models.VectorParams(size=c.DENSE_DIM, distance=models.Distance.COSINE)},
        sparse_vectors_config={"sparse": models.SparseVectorParams()},
    )
    for field in ("lang", "url"):
        q.create_payload_index(c.QDRANT_COLLECTION, field, models.PayloadSchemaType.KEYWORD)
    print("Qdrant: created", c.QDRANT_COLLECTION)
else:
    print("Qdrant: already exists")

with GraphDatabase.driver(c.NEO4J_URI, auth=(c.NEO4J_USER, c.NEO4J_PASSWORD)) as d:
    d.verify_connectivity()
    with d.session() as s:
        s.run("CREATE CONSTRAINT page_url IF NOT EXISTS FOR (p:Page) REQUIRE p.url IS UNIQUE")
        s.run("CREATE CONSTRAINT chunk_id IF NOT EXISTS FOR (c:Chunk) REQUIRE c.id IS UNIQUE")
print("Neo4j: constraints ready")
