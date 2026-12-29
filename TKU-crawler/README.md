# Data cleaning

`clean.py` turns the raw crawl records into the cleaned dataset. It needs Python 3 and no extra packages.

## Working directory

Run all commands from `TKU-crawler/data/datatosend/`.

## Run on the sample

```
python clean.py --input sample/pages_sample_raw.jsonl --output sample/output/pages_rag_ready.jsonl
```

| | Path (from the repository root) |
| --- | --- |
| Input | `TKU-crawler/data/datatosend/sample/pages_sample_raw.jsonl` |
| Output | `TKU-crawler/data/datatosend/sample/output/pages_rag_ready.jsonl` |

The sample has 13 raw records taken from `pages2.jsonl` (crawled 29 October 2026) and gives 7 cleaned records. A summary and audit reports are written to the same folder as the output.

## Cleaning steps

Records are removed in this order:

1. Excluded domains and their subdomains
2. Duplicate URLs
3. Text shorter than 300 characters
4. Exact duplicate text
5. Journal and academic publication records

## Full evaluation dataset

The data was crawled from 28 October to 1 November 2026. The exact `pages_rag_ready.jsonl` used in the evaluation (9,856 records) is shared separately at TKU-crawler/data/datatosend/. See Appendix B.
