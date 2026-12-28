"""Add the site-structure knowledge graph to Neo4j (no LLM, no API cost).

Usage:  python -m scripts.07_build_graph [--dry-run]
Reads data/chunks_*.jsonl (written by 00_pages_to_chunks) and MERGEs into Neo4j, so it is safe to
run before, after or alongside 03_embed_and_index, and safe to re-run.

Graph schema added (Page and Chunk nodes already come from step 03):
  (:Site {key})            a unit's website, "www." ignored  (www.oieie.tku.edu.tw == oieie.tku.edu.tw)
  (:Site)-[:SUBDOMAIN_OF]->(:Site)     fitness.sports.tku.edu.tw -> sports.tku.edu.tw -> tku.edu.tw
  (:Dir {key, path, site}) a URL folder, e.g. adms.tku.edu.tw/news/list
  (:Dir)-[:PARENT]->(:Dir)             /news/list -> /news -> /
  (:Dir)-[:IN_SITE]->(:Site)           the root folder of a site
  (:Page)-[:IN_DIR]->(:Dir)  and  (:Page)-[:ON_SITE]->(:Site)
  (:Page {url, title, host, type, lang})
"""
import sys
from urllib.parse import urlsplit
from tku_rag.chunks import current_chunks

def site_key(host: str) -> str:
    host = (host or "").lower().strip(".")
    return host[4:] if host.startswith("www.") else host

def domain_chain(key: str):
    parts = key.split(".")
    root_len = 3 if key.endswith((".edu.tw", ".com.tw", ".org.tw", ".gov.tw")) else 2
    return [".".join(parts[i:]) for i in range(0, max(1, len(parts) - root_len + 1))]

def build_records(pages):
    """pages: dict url -> {title, host, type, lang}. Returns lists ready for Cypher UNWIND."""
    sub_edges, dirs, page_rows = set(), {}, []
    for url, meta in pages.items():
        u = urlsplit(url)
        key = site_key(u.hostname or meta.get("host", ""))
        if not key: continue
        chain = domain_chain(key)
        for a, b in zip(chain, chain[1:]): sub_edges.add((a, b))
        segs = [s for s in u.path.split("/") if s]
        dir_segs = segs[:-1]                      # the last segment is the page itself
        for k in range(len(dir_segs) + 1):
            path = "/" + "/".join(dir_segs[:k])
            dkey = key + path
            parent = key + "/" + "/".join(dir_segs[:k - 1]) if k > 0 else None
            dirs[dkey] = {"key": dkey, "path": path, "site": key, "parent": parent}
        page_rows.append({"url": url, "title": meta.get("title"), "host": meta.get("host"),
                          "type": meta.get("type"), "lang": meta.get("lang"),
                          "site": key, "dir": key + "/" + "/".join(dir_segs)})
    return ([{"a": a, "b": b} for a, b in sorted(sub_edges)],
            [d for d in dirs.values() if d["parent"] is None],
            [d for d in dirs.values() if d["parent"] is not None],
            page_rows)

def load_pages():
    return {u: {k: rs[0].get(k) for k in ("title", "host", "type", "lang")} for u, rs in current_chunks()[0].items()}

def batches(xs, n=500):
    for i in range(0, len(xs), n): yield xs[i:i + n]

if __name__ == "__main__":
    pages = load_pages()
    if not pages: sys.exit("No chunks found: run scripts.00_pages_to_chunks first (expects data/chunks_*.jsonl)")
    sub, roots, subdirs, page_rows = build_records(pages)
    print(f"pages {len(page_rows)} | site-subdomain links {len(sub)} | root dirs {len(roots)} | sub dirs {len(subdirs)}")
    if "--dry-run" in sys.argv: sys.exit()

    from neo4j import GraphDatabase
    from tku_rag import config as c
    with GraphDatabase.driver(c.NEO4J_URI, auth=(c.NEO4J_USER, c.NEO4J_PASSWORD)) as d, d.session() as s:
        s.run("CREATE CONSTRAINT site_key IF NOT EXISTS FOR (s:Site) REQUIRE s.key IS UNIQUE")
        s.run("CREATE CONSTRAINT dir_key IF NOT EXISTS FOR (d:Dir) REQUIRE d.key IS UNIQUE")
        for b in batches(sub):
            s.run("UNWIND $r AS x MERGE (a:Site {key:x.a}) MERGE (b:Site {key:x.b}) MERGE (a)-[:SUBDOMAIN_OF]->(b)", r=b)
        for b in batches(roots):
            s.run("UNWIND $r AS x MERGE (d:Dir {key:x.key}) SET d.path=x.path, d.site=x.site "
                  "MERGE (s:Site {key:x.site}) MERGE (d)-[:IN_SITE]->(s)", r=b)
        for b in batches(subdirs):
            s.run("UNWIND $r AS x MERGE (d:Dir {key:x.key}) SET d.path=x.path, d.site=x.site "
                  "MERGE (p:Dir {key:x.parent}) MERGE (d)-[:PARENT]->(p)", r=b)
        for b in batches(page_rows):
            s.run("UNWIND $r AS x MERGE (p:Page {url:x.url}) "
                  "SET p.title=x.title, p.host=x.host, p.type=x.type, p.lang=x.lang "
                  "MERGE (d:Dir {key:x.dir}) MERGE (s:Site {key:x.site}) "
                  "MERGE (p)-[:IN_DIR]->(d) MERGE (p)-[:ON_SITE]->(s)", r=b)
        n = s.run("MATCH (n) RETURN count(n) AS n").single()["n"]
    print("Graph built. Total nodes in Neo4j:", n)
