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
| 9. Report drafts (optional) | `ragasvenv/bin/python -I eval/report_drafts/make_doc.py <template.docx> <out.docx> scores_final.jsonl doc_text_final.json answers_final.jsonl accuracy_final.jsonl` | a draft docx of the evaluation section |

The five questions re-run after the bot's time-word change (Q7, Q19, Q37, Q42, Q47) live in `fix/`:
`.venv/bin/python -I eval/fix/run_answers.py` (only the bot is re-run; the no-RAG answers are copied from
`answers.jsonl`), then `eval/score.py` and `eval/accuracy.py` with `eval/fix/answers.jsonl` as the second argument.
Step 8 replaces those five rows.

## Which file feeds which part of the report
| Report | File(s) in `eval/` |
|---|---|
| Table 6 (bot versus Gemini without RAG) | `accuracy_final.jsonl` (Answer Accuracy), `scores_final.jsonl` (source-page faithfulness) |
| Table 7 (retrieval step, bot only) | `scores_final.jsonl` (Context Precision, retrieved-context faithfulness), `answers_final.jsonl` with `gold_pages.json` (source page retrieved, confidence) |
| Table 8 (questions where the bot did not give the reference answer) | `accuracy_final.jsonl`, `answers_final.jsonl` |
| Table 9 (out-of-scope questions) | `offtopic.jsonl`, `offtopic_answers.jsonl` |
| Table A1 (test questions and reference answers) | `testset.jsonl`, `gold_pages.json` (source page of each question) |
| Table A2 (scores for each question) | `scores_final.jsonl`, `accuracy_final.jsonl` |
| Section 4.1, first-run figures (mean 0.745, 4 wrong) | `accuracy.jsonl` (first run, before the five questions in `fix/` were replaced) |

`answers.jsonl`, `scores.jsonl`, `accuracy.jsonl` and `fix/` are the first run and the re-run of five questions;
`merge_final.py` combines them into the three `*_final` files, so they are kept.

## Notes
- Judge: `gemini-3.1-flash-lite`, temperature 0, one request at a time and at least 5 s apart; quota errors wait
  and retry. Judge responses are cached in `eval/.judge_cache_*` (git-ignored), so a rerun with the same inputs
  costs no requests.
- `score.py`, `accuracy.py`, `run_answers.py` and `run_offtopic.py` resume where they stopped (ids already in
  the output file are skipped). Delete the output file to start again.
- The bot works out the current semester from today's date, so answers generated on another day can differ.
- Other files: `cands.jsonl` and `cands2.jsonl` are the candidate passages the questions were written from;
  `*.log` are the logs of the reported runs; `report_drafts/` holds the scripts and prose that made the first
  drafts of the evaluation section and the question table (not needed to run or score the evaluation).
