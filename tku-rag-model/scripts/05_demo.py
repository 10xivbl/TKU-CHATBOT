"""Interactive demo: ask questions in the terminal and get the exact answer the LINE bot would send.

Run:  python -m scripts.05_demo [--debug]     (type 'q' to quit)
--debug also shows the search query and the retrieved chunks.

It calls rag/graphrag.py (the bot's own code), so there is one copy of the retrieval, knowledge graph,
prompt and citation logic. Settings such as the reranker and the Gemini model are set there.
"""
import functools
import sys
import time
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repo root, where rag/ and config.py live
import rag.graphrag as g  # noqa: E402

DEBUG = "--debug" in sys.argv
if DEBUG:  # get_rag_response reuses the expansion printed below: no 2nd Gemini call, same search query
    g.expand_query = functools.lru_cache(maxsize=1)(g.expand_query)


def main():
    print(f"Chunks indexed in Qdrant: {g.qd.count(g.QDRANT_COLLECTION).count} | "
          f"knowledge graph: {len(g.KG_ORGS)} organizations. Ask a question (q to quit).")
    while True:
        q = input("\nYou> ").strip()
        if q.lower() in {"q", "quit", "exit"}:
            break
        if not q:
            continue
        t = time.time()
        if DEBUG:
            search_q = g.expand_query(q)
            print(f"--- search query: {search_q}")
            for i, h in enumerate(g.diversify(g.prefer_current_year(g.rerank(q, g.retrieve(search_q)), q)), 1):
                print(f"hit {i} [{h.payload.get('host')}] {unquote(h.payload.get('title') or '')[:60]}: {h.payload['text'][:120]!r}")
        print(f"\nBot> {g.get_rag_response(q)}\n  ({time.time() - t:.1f}s)")


if __name__ == "__main__":
    main()
