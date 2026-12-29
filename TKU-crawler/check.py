# Check the results of the crawl
import json, collections
rows = [json.loads(l) for l in open("data/pages.jsonl", encoding="utf-8")]
print(len(rows), "pages")
print(collections.Counter(r["site"] for r in rows))
print(collections.Counter(r["lang"] for r in rows))

for r in rows[:3]:
    print("\n", r["url"], "\n", r["text"][:300].encode("utf-8", "replace").decode("utf-8"))

for r in sorted(rows, key=lambda r: len(r["text"])):
    print(len(r["text"]), (r.get("title") or "")[:40], r["url"])