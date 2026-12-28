"""Check whether your data contains something at all (plain keyword search, no AI).

Usage:  python -m scripts.08_find 學雜費 繳費        (chunks containing ALL the words)
        python -m scripts.08_find tuition payment
Shows how many chunks match, which sites they are on, and a few snippets with their URLs.
"""
import sys, json, glob
from collections import Counter
from urllib.parse import unquote

terms = [t.lower() for t in sys.argv[1:]]
if not terms: sys.exit(__doc__)
hosts, shown, total = Counter(), 0, 0
for f in sorted(glob.glob("data/chunks_*.jsonl")):
    for line in open(f, encoding="utf-8"):
        r = json.loads(line)
        low = r["text"].lower()
        if all(t in low for t in terms):
            total += 1; hosts[r.get("host") or "?"] += 1
            if shown < 5:
                i = max(low.find(terms[0]) - 80, 0)
                print(f"\n[{r.get('host')}] {unquote(r.get('title') or '')}\n  {r['url']}\n  ...{r['text'][i:i+240]!r}")
                shown += 1
print(f"\n{total} chunks contain all of {terms}")
print("Top sites:", ", ".join(f"{h} {n}" for h, n in hosts.most_common(8)) or "none")
