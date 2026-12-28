# TKU RAG evaluation (RAGAS)

Compares the LINE bot's full answer pipeline with the same Gemini model answering without retrieval, on 50 test
questions, and tests 10 out-of-scope questions. Results are in the report (Section 4, Tables A1 and A2).
All commands below run from the **repo root**.

## Setup
- The bot's `.venv` (repo `requirements.txt`), the models, and Qdrant + Neo4j running (`cd tku-rag-model && docker compose up -d`).
- `.env` in the repo root (from `.env.example`). Optional: `eval/.env.judge` with its own `GEMINI_API_KEY`
  (another Google project, so the judge has its own quota; used by `accuracy.py`). Both files are git-ignored.
- A separate venv for scoring:
  ```
  python3 -m venv ragasvenv && ragasvenv/bin/pip install -r eval/requirements.txt
  ```

## Run order
| Step | Command | Writes |
|---|---|---|
| 1. Candidate passages | `.venv/bin/python -I eval/sample_chunks.py 7 eval/cands.jsonl`, then `.venv/bin/python -I eval/sample_chunks2.py` (seed 23) | `cands.jsonl`, `cands2.jsonl` |
| 2. Test set | written by hand from the 132 candidates | `testset.jsonl` (question, reference answer, `gold` chunk id) |
| 3. Source pages | `.venv/bin/python -I eval/gold_pages.py` | `gold_pages.json` (all chunks of each gold chunk's page) |
| 4. Answers | `.venv/bin/python -I eval/run_answers.py` | `answers.jsonl` (bot answer, retrieved contexts, no-RAG answer) |
| 5. Out-of-scope test | `.venv/bin/python -I eval/run_offtopic.py` | `offtopic_answers.jsonl` (questions in `offtopic.jsonl`) |
| 6. Context Precision, faithfulness | `ragasvenv/bin/python -I eval/score.py` | `scores.jsonl` |
| 7. Answer Accuracy | `ragasvenv/bin/python -I eval/accuracy.py` (or `eval/acc_loop.sh`, which retries until all rows exist) | `accuracy.jsonl` |
| 8. Final results | `ragasvenv/bin/python -I eval/merge_final.py` | `answers_final.jsonl`, `scores_final.jsonl`, `accuracy_final.jsonl` |
| 9. Report section (optional) | `ragasvenv/bin/python -I eval/make_doc.py <template.docx> <out.docx> scores_final.jsonl doc_text_final.json answers_final.jsonl accuracy_final.jsonl` | a docx with the tables |

The five questions re-run after the bot's time-word change (Q7, Q19, Q37, Q42, Q47) live in `fix/`:
`.venv/bin/python -I eval/fix/run_answers.py` (only the bot is re-run; the no-RAG answers are copied from
`answers.jsonl`), then `eval/score.py` and `eval/accuracy.py` with `eval/fix/answers.jsonl` as the second argument.
Step 8 replaces those five rows.

## Notes
- Judge: `gemini-3.1-flash-lite`, temperature 0, one request at a time and at least 5 s apart; quota errors wait
  and retry. Judge responses are cached in `eval/.judge_cache_*` (git-ignored), so a rerun with the same inputs
  costs no requests.
- `score.py`, `accuracy.py`, `run_answers.py` and `run_offtopic.py` resume where they stopped (ids already in
  the output file are skipped). Delete the output file to start again.
- The bot works out the current semester from today's date, so answers generated on another day can differ.
- Other files: `doc_text*.json` hold the prose for `make_doc.py`; `scores_chunkgold_40.jsonl` is an earlier run
  that is not used in the report; `*.log` are the logs of the reported runs.
