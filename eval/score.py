"""Stage 2: RAGAS scores for answers.jsonl. Judge = gemini-3.1-flash-lite, a different model from the bot's (own quota, so the bot does not grade itself).
Run from the repo root with the ragas venv: ragasvenv/bin/python -I eval/score.py [limit] [answers file].
Resumable: scored ids in scores.jsonl are skipped. Optional 2nd arg: another answers file (e.g. eval/fix/answers.jsonl);
its scores.jsonl is written next to it."""
import asyncio, json, math, os, re, sys, time

from dotenv import dotenv_values
from google import genai
from ragas.cache import DiskCacheBackend
from ragas.llms import llm_factory
from ragas.metrics.collections import ContextPrecisionWithReference, Faithfulness

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)  # eval/ sits in the repo root
JUDGE = "gemini-3.1-flash-lite"  # gemini-3.5-flash free tier allows only 20 requests a day
MIN_GAP = 5.0  # seconds between judge requests: <= 12 a minute, under the free-tier limit
SRC = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "answers.jsonl")
OUT = os.path.join(os.path.dirname(os.path.abspath(SRC)), "scores.jsonl")

key = dotenv_values(os.path.join(REPO, ".env"))["GEMINI_API_KEY"]
llm = llm_factory(JUDGE, provider="google", client=genai.Client(api_key=key),
                  cache=DiskCacheBackend(os.path.join(HERE, f".judge_cache_{JUDGE}")), temperature=0.0)

lock, last = asyncio.Lock(), [0.0]
_agenerate = llm.agenerate


async def agenerate(*a, **k):
    """One judge request at a time, spaced MIN_GAP apart; wait and retry on quota errors."""
    async with lock:
        for attempt in range(10):
            wait = last[0] + MIN_GAP - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            last[0] = time.monotonic()
            try:
                return await _agenerate(*a, **k)
            except Exception as e:
                if not any(s in str(e) for s in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE")):
                    raise
                why = re.findall(r"quotaId': '([^']+)'", str(e)) or str(e)[:80]
                if attempt == 9:  # stop without writing a NaN row; a rerun resumes here
                    print(f"judge still refused after 10 tries ({why}); stopping", flush=True)
                    os._exit(2)
                print(f"  judge busy ({why}), waiting 60 s", flush=True)
                await asyncio.sleep(60)


llm.agenerate = agenerate
faith, cprec = Faithfulness(llm=llm), ContextPrecisionWithReference(llm=llm)


async def safe(coro):
    try:
        return (await coro).value
    except Exception as e:  # e.g. an empty answer: record NaN and the reason instead of stopping the run
        print(f"  metric failed: {e!r:.150}", flush=True)
        return float("nan")


async def main(limit):
    done = {json.loads(l)["id"] for l in open(OUT)} if os.path.exists(OUT) else set()
    rows = [json.loads(l) for l in open(SRC)]
    pages = json.load(open(os.path.join(HERE, "gold_pages.json")))  # whole source page, see gold_pages.py
    for r in [r for r in rows if r["id"] not in done][:limit]:
        q, ctx, gold = r["question"], r["rag_contexts"], pages[str(r["id"])]
        s = {"id": r["id"],
             "context_precision": await safe(cprec.ascore(user_input=q, reference=r["reference"], retrieved_contexts=ctx)) if ctx else float("nan"),
             "faithfulness_rag": await safe(faith.ascore(user_input=q, response=r["rag_answer"], retrieved_contexts=ctx)) if ctx else float("nan"),
             "faithfulness_rag_gold": await safe(faith.ascore(user_input=q, response=r["rag_answer"], retrieved_contexts=gold)),
             "faithfulness_base_gold": await safe(faith.ascore(user_input=q, response=r["base_answer"], retrieved_contexts=gold))}
        with open(OUT, "a") as f:
            f.write(json.dumps(s) + "\n")
        print(" ".join(f"{k}={v:.2f}" if isinstance(v, float) and not math.isnan(v) else f"{k}={v}" for k, v in s.items()),
              flush=True)


asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 10_000))
