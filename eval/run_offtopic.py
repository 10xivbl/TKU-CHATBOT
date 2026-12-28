"""Out-of-scope test: send 10 non-TKU questions through the bot's own pipeline and record its replies.
Writes offtopic_answers.jsonl. Run from the repo root: .venv/bin/python -I eval/run_offtopic.py"""
import json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)  # eval/ sits in the repo root
sys.path.insert(0, REPO)
from rag import graphrag as g  # noqa: E402

cap = {}
_format_reply = g.format_reply


def format_reply(ans, sources, conf):
    cap.update(conf=conf)
    return _format_reply(ans, sources, conf)


g.format_reply = format_reply
BUSY = ("Too many questions", "目前提問人數過多", "AI system is busy")
OUT = os.path.join(HERE, "offtopic_answers.jsonl")
done = {json.loads(l)["id"] for l in open(OUT)} if os.path.exists(OUT) else set()
for it in map(json.loads, open(os.path.join(HERE, "offtopic.jsonl"))):
    if it["id"] in done:
        continue
    for attempt in range(4):
        cap.clear()
        t = time.monotonic()
        reply = g.get_rag_response(it["question"])
        secs = time.monotonic() - t
        if not reply.startswith(BUSY):
            break
        print("  busy, waiting 60 s", flush=True)
        time.sleep(60)
    row = dict(it, reply=reply, confidence=cap.get("conf"), seconds=round(secs, 1))
    with open(OUT, "a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{it['id']:>3} {secs:5.1f}s conf={row['confidence']} | {reply[:90]!r}", flush=True)
    time.sleep(10)  # stay well under the free-tier requests-per-minute limit
