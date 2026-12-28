"""Stage 1: answer every test question with (a) the bot's RAG pipeline and (b) the same Gemini model without retrieval.
Writes answers.jsonl (resumable). Run from the repo root: .venv/bin/python -I eval/fix/run_answers.py"""
import json, os, re, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))  # eval/fix/ -> repo root
sys.path.insert(0, REPO)
from rag import graphrag as g  # noqa: E402  (loads BGE-M3, Qdrant, Neo4j like the bot)
from config import QDRANT_COLLECTION  # noqa: E402

OUT = os.path.join(HERE, "answers.jsonl")
BUSY = ("Too many questions", "目前提問人數過多", "AI system is busy")
BASE_PROMPT = ("You are an assistant for Tamkang University (TKU) students in Taiwan. Answer the question below "
               "concisely from your own knowledge. Answer in the language of the question.\n\nQuestion: {q}")

# capture what the bot gives Gemini (retrieved context) and what Gemini answers, without changing the bot's code
cap = {}
_build_prompt, _format_reply = g.build_prompt, g.format_reply


def build_prompt(q, ctx, rel_txt, lang):
    cap["ctx"] = ctx
    return _build_prompt(q, ctx, rel_txt, lang)


def format_reply(ans, sources, conf):
    cap.update(ans=ans, conf=conf, sources=sources)
    return _format_reply(ans, sources, conf)


g.build_prompt, g.format_reply = build_prompt, format_reply


def rag(q):
    for attempt in range(4):
        cap.clear()
        t = time.monotonic()
        reply = g.get_rag_response(q)
        secs = time.monotonic() - t
        if not reply.startswith(BUSY):
            break
        print(f"  busy/quota, waiting 60 s (attempt {attempt + 1})", flush=True)
        time.sleep(60)
    ctxs = [c for c in re.split(r"\n\n(?=\[\d+\] )", cap.get("ctx", "")) if c.strip()]
    return {"rag_reply": reply, "rag_answer": cap.get("ans", reply), "rag_confidence": cap.get("conf"),
            "rag_contexts": ctxs, "rag_sources": [u for _, u in cap.get("sources", [])], "rag_seconds": round(secs, 1)}


def base(q):
    for attempt in range(4):
        try:
            return g.generate(BASE_PROMPT.format(q=q), max_tokens=700).strip()
        except Exception as e:
            print(f"  base error {e!r:.120}, waiting 60 s", flush=True)
            time.sleep(60)
    return ""


def gold(ids):
    pts = g.qd.retrieve(QDRANT_COLLECTION, [g.point_id(i) for i in ids], with_payload=True)
    return [g.clean(p.payload["text"], p.payload.get("title") or "") for p in pts]


OLD_BASE = {x["id"]: x["base_answer"] for x in map(json.loads, open(os.path.join(HERE, "..", "answers.jsonl")))}  # only the bot is rerun
done = set()
if os.path.exists(OUT):
    done = {json.loads(l)["id"] for l in open(OUT)}
items = [json.loads(l) for l in open(os.path.join(HERE, "testset.jsonl"))]
for it in items:
    if it["id"] in done:
        continue
    t0 = time.monotonic()
    row = dict(it, gold_contexts=gold(it["gold"]), **rag(it["question"]), base_answer=OLD_BASE[it["id"]])
    assert len(row["gold_contexts"]) == len(it["gold"]), f"gold chunk missing for {it['id']}"
    with open(OUT, "a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{it['id']:>2} {row['rag_seconds']:5.1f}s conf={row['rag_confidence']} ctx={len(row['rag_contexts'])} "
          f"| {row['rag_answer'][:70]!r}", flush=True)
    time.sleep(max(0.0, 15 - (time.monotonic() - t0)))  # <= ~12 Gemini requests a minute (free tier allows 15)
print("done", flush=True)
