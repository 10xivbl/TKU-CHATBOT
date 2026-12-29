# P0/P1 crawl and failed-URL retry workflow

1. Run P0: `python crawl.py resume-new P0` (or `python crawl.py resume P0` to continue).
2. Run P1: `python crawl.py resume-new P1`.
3. Each crawl updates `data/failed_urls.txt` automatically.
4. Retry pending failures: `python crawl.py retry`.
5. The retry command runs at depth 0 and updates `data/failed_urls.txt`: successful HTTP responses are removed; URLs that fail after Scrapy retries remain pending.

The crawl results are recorded under `data/crawl_results_*.jsonl`. `failed_urls.txt` uses `URL<TAB>depth`, one URL per line. The original crawl data and `seen.db` are not deleted.
