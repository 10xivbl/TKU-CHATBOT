"""Confirm the active LLM backend works (Gemini or Qwen): zh, en, grounded answers, latency, tokens-free timing."""
import sys, time
from tku_rag import config as c
from tku_rag.llm import generate

key = c.GEMINI_API_KEY if c.LLM_PROVIDER == "gemini" else c.QWEN_API_KEY
if c.LLM_PROVIDER == "qwen" and not c.QWEN_MODEL:
    sys.exit("Set QWEN_MODEL in .env")
if not key and "localhost" not in c.QWEN_BASE_URL:
    sys.exit("API key missing. In the repo root: cp .env.example .env, fill it in, ln -s ../.env tku-rag-model/.env")

CONTEXT = "淡江大學圖書館開放時間：週一至週五 08:00-22:00。 (Source: https://example.tku.edu.tw/lib)"
TESTS = [
    ("plain-zh", "用一句話介紹淡江大學。"),
    ("plain-en", "Say hello in one English sentence."),
    ("rag-zh", f"根據以下資料回答，並附上來源。\n資料：{CONTEXT}\n問題：圖書館幾點關門？"),
    ("rag-en", f"Answer ONLY from the context, in English, and cite the source.\nContext: {CONTEXT}\nQuestion: When does the library close?"),
]
print("Provider:", c.LLM_PROVIDER, "| model:", c.GEMINI_MODEL if c.LLM_PROVIDER == "gemini" else c.QWEN_MODEL)
ok = True
for name, prompt in TESTS:
    t = time.time()
    try:
        print(f"[PASS] {name} {time.time()-t:.1f}s -> {generate(prompt, max_tokens=300).strip()[:120]!r}")
    except Exception as e:
        ok = False
        print(f"[FAIL] {name}: {e}")
sys.exit(0 if ok else 1)
