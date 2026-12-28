"""Fast check of Store -> export.py on a temporary SQLite file (no network, no Scrapy).
The removed file deletes pages from the RAG index, so it must list exactly the right URLs.

Run from tku/:  python test_export.py
"""
import glob
import json
import os
import shutil
import sys
import tempfile

import export
from tku.store import STALE_AFTER, Store

tmp = tempfile.mkdtemp()
db = os.path.join(tmp, "seen.db")
export.Store = lambda: Store(db)


def page(url, text):
    return {"url": url, "hash": str(hash(text)), "text": text, "title": url, "section": "weekly"}


def run(*flags):
    """Run export.py; returns ({exported urls}, [removed urls])."""
    for f in glob.glob(os.path.join(tmp, "out*")):
        os.remove(f)
    sys.argv = ["export.py", "--out", os.path.join(tmp, "out.jsonl"), *flags]
    export.main()
    with open(os.path.join(tmp, "out.jsonl"), encoding="utf-8") as f:
        pages = {json.loads(line)["url"] for line in f}
    removed = glob.glob(os.path.join(tmp, "tku_removed_*.txt"))
    out = open(removed[0], encoding="utf-8").read().split() if removed else []
    for f in removed:
        os.remove(f)
    return pages, out


s = Store(db)
s.save_page(page("https://a.tw/1", "alpha"))
s.save_page(page("https://b.tw/2", "beta"))
s.save_page(page("https://www.a.tw/1", "alpha"))   # same text as a.tw/1, seen later: a duplicate
s.save_page(page("https://c.tw/3", "gamma"))
s.close()
assert run("--full") == ({"https://a.tw/1", "https://b.tw/2", "https://c.tw/3"}, [])
assert run() == (set(), [])                                     # nothing changed: empty incremental export

s = Store(db)
for _ in range(STALE_AFTER - 1):
    s.record_failure("https://c.tw/3")
s.close()
assert run() == (set(), [])                                     # failing, not yet stale: kept
s = Store(db)
s.record_failure("https://c.tw/3")                              # third failure: stale
s.save_page(page("https://b.tw/2", "beta v2"))                  # changed
s.save_page(page("https://d.tw/4", "delta"))                    # new
s.close()
assert run() == ({"https://b.tw/2", "https://d.tw/4"}, ["https://c.tw/3"])
assert run() == (set(), [])                                     # stale page reported once

s = Store(db)
s.save_page(page("https://d.tw/4", "alpha"))                    # an exported page becomes a duplicate of a.tw/1
s.save_page(page("https://c.tw/3", "gamma back"))               # the stale page works again
s.close()
assert run() == ({"https://c.tw/3"}, ["https://d.tw/4"])
shutil.rmtree(tmp)
print("export tests ok")
