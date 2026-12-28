"""The current chunks of every page, shared by 03_embed_and_index, 07_build_graph and 09_build_kg.

A URL can be in several data/chunks_*.jsonl files (a full export, then incremental exports of changed pages):
the newest file wins. A URL listed in a crawler removed-file (data/inbox/tku_removed_*.txt) is dropped,
unless a newer chunk file has it again (the page came back).
shortcut: "newest" is the file modification time; copy exports with `cp -p` (keeps dates). Use a per-page date if that bites.

Self-test:  python -m tku_rag.chunks
"""
import glob
import json
import os
from collections import defaultdict


def page_key(url):
    """http/https and www./no www. are the same page (the crawler stored some pages both ways)."""
    return url.replace("http://", "https://", 1).replace("://www.", "://", 1)


def current_chunks(data_dir="data"):
    """Returns ({url: [chunk rows, by chunk_index]}, {urls to delete from the index}).
    To delete: pages the crawler removed, and older/duplicate spellings of a kept page (www.x when x is kept)."""
    by_key, gone = {}, set()  # page key -> (file mtime, is canonical spelling, url, rows)
    for f in glob.glob(os.path.join(data_dir, "chunks_*.jsonl")):
        t, rows = os.path.getmtime(f), defaultdict(list)
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    r = json.loads(line)
                    rows[r["url"]].append(r)
        for url, rs in rows.items():
            k, new = page_key(url), (t, url == page_key(url), url)
            old = by_key.get(k)
            if old and old[:3] >= new:  # newest file wins; in the same file the https://x spelling wins
                if old[2] != url: gone.add(url)
                continue
            if old and old[2] != url: gone.add(old[2])
            by_key[k] = (*new, sorted(rs, key=lambda r: int(r.get("chunk_index") or 0)))
    removed_at = defaultdict(float)
    for f in glob.glob(os.path.join(data_dir, "inbox", "tku_removed_*.txt")):
        t = os.path.getmtime(f)
        with open(f, encoding="utf-8") as fh:
            for u in (line.strip() for line in fh):
                if u:
                    removed_at[u] = max(t, removed_at[u])
    for u, t in removed_at.items():
        kept = by_key.get(page_key(u))
        if kept and kept[2] == u and kept[0] >= t:  # a newer chunk file has the page again
            continue
        gone.add(u)
        # only the exact URL: export.py lists www.x as removed when it is a duplicate of a kept x
        if kept and kept[2] == u:
            del by_key[page_key(u)]
    kept = {url: rs for _, _, url, rs in by_key.values()}
    return kept, gone - set(kept)  # a spelling that lost once can win again in a newer file: never delete a kept page


def stored_ids(rows):
    """Chunk ids to look up in the index for one page: its chunks plus the next index (to notice a page that shrank)."""
    uid = rows[0]["id"].rsplit("_", 1)[0]
    return [r["id"] for r in rows] + [f"{uid}_{len(rows)}"]


def pages_to_index(pages, stored):
    """stored: {chunk id: text in the index} for the ids from stored_ids(). Returns ({url to (re)index}, {url that had old chunks}).
    A page is skipped only when every chunk is stored with the same text and there is no extra old chunk."""
    todo, had_old = set(), set()
    for url, rows in pages.items():
        ids = stored_ids(rows)
        if any(i in stored for i in ids): had_old.add(url)
        same = all(stored.get(r["id"]) == r["text"] for r in rows) and ids[-1] not in stored
        if not same: todo.add(url)
    return todo, had_old


def _self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "inbox"))

        def write(name, lines, mtime):
            p = os.path.join(d, name)
            with open(p, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            os.utime(p, (mtime, mtime))

        row = lambda url, i, text: json.dumps({"id": f"{url}_{i}", "url": url, "chunk_index": i, "text": text})
        write("chunks_full.jsonl", [row("a", 0, "old"), row("a", 1, "old tail"), row("b", 0, "b"), row("c", 0, "c")], 100)
        write("chunks_changed.jsonl", [row("a", 0, "new")], 200)        # a changed and got shorter
        write("inbox/tku_removed_1.txt", ["b", "c"], 150)               # b and c removed ...
        write("chunks_later.jsonl", [row("c", 0, "c is back")], 300)    # ... but c came back later
        pages, gone = current_chunks(d)
        assert {u: [r["text"] for r in rs] for u, rs in pages.items()} == {"a": ["new"], "c": ["c is back"]}, pages
        assert gone == {"b"}, gone

    with tempfile.TemporaryDirectory() as d:  # the same page spelled www./no www., http/https
        os.makedirs(os.path.join(d, "inbox"))
        write("chunks_old.jsonl", [row("https://www.x.tw/p", 0, "old"), row("http://y.tw/q", 0, "y"),
                                   row("https://z.tw/r", 0, "z")], 100)
        write("chunks_new.jsonl", [row("https://x.tw/p", 0, "new"),                          # recrawled without www.
                                   row("https://www.w.tw/s", 0, "w1"), row("https://w.tw/s", 0, "w2")], 200)  # both in one file
        # export.py lists www.z as removed when it duplicates z: z must stay; y.tw/q itself is removed
        write("inbox/tku_removed_2.txt", ["https://www.z.tw/r", "http://y.tw/q"], 150)
        pages, gone = current_chunks(d)
        assert {u: [r["text"] for r in rs] for u, rs in pages.items()} == \
            {"https://x.tw/p": ["new"], "https://z.tw/r": ["z"], "https://w.tw/s": ["w2"]}, pages
        assert gone == {"https://www.x.tw/p", "https://www.w.tw/s", "https://www.z.tw/r", "http://y.tw/q"}, gone
        write("chunks_newest.jsonl", [row("https://www.x.tw/p", 0, "www again")], 300)  # www. spelling wins back
        pages, gone = current_chunks(d)
        assert pages["https://www.x.tw/p"][0]["text"] == "www again" and "https://x.tw/p" not in pages, pages
        assert "https://www.x.tw/p" not in gone and "https://x.tw/p" in gone, gone

    pages = {"same": [{"id": "s_0", "text": "x"}], "edited": [{"id": "e_0", "text": "new"}],
             "shrunk": [{"id": "k_0", "text": "x"}], "new": [{"id": "n_0", "text": "x"}]}
    stored = {"s_0": "x", "e_0": "old", "k_0": "x", "k_1": "old extra chunk"}
    todo, had_old = pages_to_index(pages, stored)
    assert todo == {"edited", "shrunk", "new"}, todo
    assert had_old == {"same", "edited", "shrunk"}, had_old
    print("chunks self-test ok")


if __name__ == "__main__":
    _self_test()
