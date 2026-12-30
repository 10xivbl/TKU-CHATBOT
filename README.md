# TKU-CHATBOT: a RAG-based LINE bot for Tamkang University questions

A LINE bot that answers questions from Tamkang University (TKU) students in English or Traditional Chinese.
For each question it searches the university's official web pages and documents (hybrid BGE-M3 search in Qdrant,
plus a Neo4j knowledge graph), then has Gemini (`gemini-3.5-flash-lite`) write a short answer that cites the
pages it used. The project report describes the design and an evaluation against the same model without retrieval.

Authors: 林大偉, 吳得豐, 陳明義

## Repository layout
| Folder | What it does |
|---|---|
| [`TKU-crawler/`](TKU-crawler/) | Scrapy crawler for TKU sites (HTML and PDF), `clean.py`, and the cleaned dataset `data/datatosend/pages_rag_ready.jsonl` (9,856 pages, crawled 28 October to 1 November 2026) |
| [`tku-rag-model/`](tku-rag-model/) | Splits the pages into chunks, embeds them into Qdrant, builds the Neo4j graph; Docker setup for both databases |
| `main.py`, `config.py`, [`rag/`](rag/) | The bot: LINE webhook (FastAPI) in `main.py`; retrieval and answer generation in `rag/graphrag.py` |
| [`eval/`](eval/) | RAGAS evaluation: 50 test questions, the answers of both systems, and their scores |

## Setup
- Python 3.12 for the bot and the index pipeline (one venv in the repo root):
  ```
  python3.12 -m venv .venv
  .venv/bin/pip install -r requirements.txt -r tku-rag-model/requirements.txt
  ```
- The crawler was run with Python 3.14.3 and Scrapy 2.19.0, trafilatura 2.3.1 and PyMuPDF 1.28.2 (report, Appendix B).
- Docker, for Qdrant and Neo4j. The evaluation has its own venv (see [`eval/README.md`](eval/README.md)).
- Configuration: `cp .env.example .env` and fill in `LINE_CHANNEL_ACCESS_TOKEN` and `LINE_CHANNEL_SECRET`
  (LINE Developers console), `GEMINI_API_KEY` (Google AI Studio) and `NEO4J_PASSWORD`. Then link it for the
  index scripts and Docker: `ln -s ../.env tku-rag-model/.env`. `.env` is git-ignored; never commit it.

## Run order
1. **Crawl** (optional: the cleaned dataset is already in the repo). From `TKU-crawler/`:
   `python crawl.py resume P0`, then `P1` and `R`; pages are written to `data/pages.jsonl`.
   Retrying failed URLs: [`TKU-crawler/RETRY_WORKFLOW.md`](TKU-crawler/RETRY_WORKFLOW.md).
2. **Clean** (optional). Put the raw `pages*.jsonl` files in `TKU-crawler/data/datatosend/` and run
   `python clean.py` there; it writes `report/pages_rag_ready.jsonl` and audit files.
   See [`TKU-crawler/README.md`](TKU-crawler/README.md).
3. **Index.** From `tku-rag-model/` (details in [`tku-rag-model/README.md`](tku-rag-model/README.md)):
   ```
   docker compose up -d                      # Qdrant on :6333, Neo4j on :7474 and :7687
   mkdir -p data/inbox && cp ../TKU-crawler/data/datatosend/pages_rag_ready.jsonl data/inbox/pages.jsonl
   ../.venv/bin/python -m scripts.02_init_databases
   ../.venv/bin/python -m scripts.00_pages_to_chunks data/inbox/pages.jsonl   # writes data/chunks_web.jsonl
   ../.venv/bin/python -m scripts.03_embed_and_index
   ../.venv/bin/python -m scripts.07_build_graph
   git show a95a596:tku/sources.json > data/unit_sources.json
   ../.venv/bin/python -m scripts.09_build_kg --sources=data/unit_sources.json
   ```
4. **Bot.** From the repo root:
   ```
   PYTHONUNBUFFERED=1 .venv/bin/uvicorn main:app --host 127.0.0.1 --port 8000
   ngrok http 8000
   ```
   Set the webhook URL in the LINE Developers console to `https://<your ngrok domain>/callback`.
   `GET /` returns `{"status":"ok"}`. The bot answers one-to-one chats only. To try it without LINE:
   `cd tku-rag-model && ../.venv/bin/python -m scripts.05_demo`.
5. **Evaluation.** See [`eval/README.md`](eval/README.md). The judge calls Gemini, so scoring uses API quota.

## Not in the repository
| What | Where it comes from |
|---|---|
| `.env`, `eval/.env.judge` (API keys, LINE secrets) | Your own accounts; see Setup |
| Qdrant and Neo4j data (`tku-rag-model/storage/`, about 1.1 GB) | Rebuilt by step 3 |
| Chunk files (`tku-rag-model/data/`, about 140 MB; only `chunks.sample.jsonl` is tracked) | Rebuilt by step 3 |
| Models `BAAI/bge-m3` (about 2 GB) and the optional reranker | Downloaded from Hugging Face on first use |
| Raw crawl output, `seen.db`, crawl logs | Written by step 1; only the cleaned dataset is tracked |

## Tests
No `.env`, database or Gemini needed; each takes seconds:
```
.venv/bin/python -m rag.test_graphrag
.venv/bin/python -m test_main
cd tku-rag-model && ../.venv/bin/python -m tku_rag.chunks
```
Neo4j "connection refused" lines in the output are expected: the tests point Neo4j at a closed port on purpose.
