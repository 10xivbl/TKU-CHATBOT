"""Turn crawler/extra .jsonl page files into data/chunks_<name>.jsonl (input for 03_embed_and_index).

Usage:  python -m scripts.00_pages_to_chunks FILE.jsonl [FILE2.jsonl ...] [options]

Output file (so one run never overwrites another dataset):
  pages.jsonl -> data/chunks_web.jsonl      any other name.jsonl -> data/chunks_name.jsonl     (--out= to choose)

Options:
  --inspect                 show the fields and one sample record of the input, then stop (run this first on a new file)
  --dry-run                 count only: chunks per host and a rough embedding-time estimate, writes nothing
  --overwrite               replace an existing output file that came from different input files
  --out=data/chunks_x.jsonl output file (must start with chunks_)
  --include-hosts=a,b       only keep pages from these hosts (e.g. english.tku.edu.tw,adms.tku.edu.tw)
  --exclude-hosts=a,b       drop pages from these hosts
  --skip-type=pdf           drop pages of this type (html / pdf)
  --max-page-chars=20000    keep only the first N characters of each page (tames huge PDFs)
  --keep-menus              keep navigation-menu-like chunks

Fields used (first one found): url|source|link, text|content|body|markdown, type|kind, title, lang, hash, page|page_number.
- if records carry a page number (one record per PDF page), each page is kept and numbered on from the last
- duplicate pages (same hash or same url[+page]) are dropped
- a URL already in another chunk file is chunked again: the newest file wins (tku_rag/chunks.py)
- the page title is put in front of every chunk so a chunk still makes sense on its own
- chunks that are only navigation menus (mostly very short lines) are dropped (--keep-menus to keep)
"""
import sys, json, hashlib
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit
import re

CHUNK, OVERLAP = 800, 120  # characters

def lang_of(text: str) -> str:
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    return "zh" if cjk > 0.2 * max(len(text), 1) else "en"

def split(text: str, chunk: int = CHUNK, overlap: int = OVERLAP):
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{2,}", "\n\n", text).strip()
    parts, cur = [], ""
    # treat single newlines as paragraph breaks too (web text is mostly one item per line)
    for para in [p for p in re.split(r"\n+", text) if p.strip()]:
        while len(para) > chunk:
            if cur: parts.append(cur); cur = ""
            parts.append(para[:chunk]); para = para[chunk - overlap:]
        if len(cur) + len(para) + 1 > chunk and cur:
            parts.append(cur); cur = cur[-overlap:] + "\n" + para
        else:
            cur = (cur + "\n" + para).strip()
    if cur.strip(): parts.append(cur)
    return [p.strip() for p in parts if len(p.strip()) > 20]

def looks_like_menu(chunk: str) -> bool:
    lines = [l for l in chunk.split("\n") if l.strip()]
    if len(lines) < 12: return False
    short = sum(1 for l in lines if len(l.strip()) <= 8)
    return short / len(lines) > 0.7


TEXT_KEYS = ("text", "content", "body", "markdown", "page_content")
URL_KEYS = ("url", "source", "link", "source_url")
TYPE_KEYS = ("type", "kind")
PAGE_KEYS = ("page", "page_number", "page_no")

def pick(r, keys, default=""):
    for k in keys:
        v = r.get(k)
        if v not in (None, ""): return v
    return default

def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip(): continue
            try: yield json.loads(line)
            except json.JSONDecodeError: continue

def inspect(paths):
    for src in paths:
        n, keys, first = 0, Counter(), None
        for r in read_jsonl(src):
            n += 1; keys.update(r.keys()); first = first or r
        print(f"\n== {src}\nrecords: {n}")
        if not first: print("  (empty or not JSON lines)"); continue
        for k, c_ in keys.most_common():
            v = str(first.get(k, ""))[:90].replace("\n", "\\n")
            print(f"  {k:<14}{c_:>7}   e.g. {v!r}")
        miss = [name for name, ks in (("text", TEXT_KEYS), ("url", URL_KEYS)) if not any(k in keys for k in ks)]
        print("  -> text field:", next((k for k in TEXT_KEYS if k in keys), "NOT FOUND"),
              "| url field:", next((k for k in URL_KEYS if k in keys), "NOT FOUND"),
              "| page field:", next((k for k in PAGE_KEYS if k in keys), "none"))
        if miss: print("  !! missing:", ", ".join(miss), "- send me 2-3 sample lines and I will adapt the loader")

def default_out(paths):
    first = Path(paths[0])
    return "data/chunks_web.jsonl" if first.name.lower() == "pages.jsonl" else \
        "data/chunks_" + re.sub(r"[^\w-]+", "_", first.stem).strip("_") + ".jsonl"

def main(paths, opts):
    out = opts.get("out") or default_out(paths)
    if not Path(out).name.startswith("chunks_") or not out.endswith(".jsonl"):
        sys.exit("--out must look like data/chunks_something.jsonl (03_embed_and_index only reads data/chunks_*.jsonl)")
    inc = {h for h in opts.get("include-hosts", "").lower().split(",") if h}
    exc = {h for h in opts.get("exclude-hosts", "").lower().split(",") if h}
    skip_type = opts.get("skip-type", "").lower()
    max_chars = int(opts.get("max-page-chars", 0) or 0)
    keep_menus, dry = "keep-menus" in opts, "dry-run" in opts

    manifest = Path(out).with_suffix(".src")
    mine = sorted(str(Path(p).resolve()) for p in paths)
    if not dry and Path(out).exists() and "overwrite" not in opts:
        theirs = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else None
        if theirs != mine:
            sys.exit(f"{out} already exists and was not made from these input files, so I will not overwrite it.\n"
                     f"Use --out=data/chunks_other.jsonl for a separate dataset, or add --overwrite to replace it.")

    seen_hash, seen_key, next_idx = set(), set(), {}
    pages = dup = empty = filtered = menus = chunks = 0
    per_host = Counter()
    fout = None
    if not dry:
        Path(out).parent.mkdir(exist_ok=True); fout = open(out, "w", encoding="utf-8")
    for src in paths:
        for r in read_jsonl(src):
            pages += 1
            url = str(pick(r, URL_KEYS)).strip()
            host = (urlsplit(url).hostname or "").lower()
            ptype = str(pick(r, TYPE_KEYS)).lower()
            if (inc and host not in inc) or host in exc or (skip_type and ptype == skip_type):
                filtered += 1; continue
            text = str(pick(r, TEXT_KEYS)).strip()
            page = pick(r, PAGE_KEYS, None)
            key = url if page is None else f"{url}#{page}"
            h = r.get("hash") or hashlib.sha256(text.encode()).hexdigest()
            if h in seen_hash or key in seen_key: dup += 1; continue
            seen_hash.add(h); seen_key.add(key)
            if len(text) < 30: empty += 1; continue
            if max_chars: text = text[:max_chars]
            title = str(r.get("title") or "").strip()
            lang = r.get("lang") or lang_of(text)
            uid = hashlib.sha1(url.encode()).hexdigest()[:12]
            for piece in split(text):
                if not keep_menus and looks_like_menu(piece): menus += 1; continue
                idx = next_idx.get(url, 0); next_idx[url] = idx + 1
                if fout:
                    fout.write(json.dumps({
                        "id": f"{uid}_{idx}", "url": url, "title": title, "lang": lang, "host": host, "type": ptype,
                        "text": f"【{title}】\n{piece}" if title else piece,
                        "chunk_index": idx, "page": page, "links": []}, ensure_ascii=False) + "\n")
                chunks += 1; per_host[host] += 1
    if fout:
        fout.close(); manifest.write_text(json.dumps(mine), encoding="utf-8")
    print(f"records read: {pages} | filtered out: {filtered} | duplicates dropped: {dup} | too short: {empty} | menu chunks dropped: {menus}")
    print("Top hosts by chunks:", ", ".join(f"{h or '(no host)'} {n}" for h, n in per_host.most_common(8)))
    print(("DRY RUN - would write" if dry else "Wrote") + f" {chunks} chunks" + ("" if dry else f" to {out}"))
    print(f"Rough embedding time on a CPU at ~1 chunk/sec: about {chunks/3600:.1f} hours")
    if not dry and chunks:
        print(f"Next: python -m scripts.03_embed_and_index --only={Path(out).name}")

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args: sys.exit(__doc__)
    opts = {a[2:].split("=")[0]: (a.split("=", 1)[1] if "=" in a else "1") for a in sys.argv[1:] if a.startswith("--")}
    missing = [a for a in args if not Path(a).is_file()]
    if missing: sys.exit("File not found: " + ", ".join(missing))
    inspect(args) if "inspect" in opts else main(args, opts)
