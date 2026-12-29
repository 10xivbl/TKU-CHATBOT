# Identify the number of unique pages and hosts
import json, collections
rows = {}
for line in open("data/pages.jsonl", encoding="utf-8"):
    d = json.loads(line)
    rows[d["url"]] = d                     # last row wins
by = collections.defaultdict(lambda: [0, 0])
for d in rows.values():
    by[d["site"]][0] += 1
    by[d["site"]][1] += len(d["text"])
print(len(rows), "unique pages,", len(by), "hosts")
for h, (n, c) in sorted(by.items(), key=lambda x: -x[1][0])[:100]:
    print(f"{n:5d} pages {c//1000:6d}k chars  {h}")