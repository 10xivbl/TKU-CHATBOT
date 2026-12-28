# TKU RAG – Model role starter kit
Run order (from this folder):
1. In the repo root: `cp .env.example .env`, fill it in, then `ln -s ../.env tku-rag-model/.env` (one .env for bot, scripts and Docker)
2. `pip install -r requirements.txt`
3. `docker compose up -d`            # Qdrant :6333, Neo4j browser :7474
4. `python -m scripts.01_test_gemini`
5. `python -m scripts.02_init_databases`
6. `cp data/chunks.sample.jsonl data/chunks_sample.jsonl` (until the crawler output exists), then
   `python -m scripts.03_embed_and_index`
7. `python -m scripts.04_smoke_search "圖書館開放時間"`

Chunk format agreed with the data-collection teammate: see docstring in scripts/03_embed_and_index.py.
