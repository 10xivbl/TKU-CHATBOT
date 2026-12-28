"""One generate() for every backend. Switch with LLM_PROVIDER in .env:
  gemini -> google-genai SDK
  qwen   -> any OpenAI-compatible endpoint (Alibaba QwenCloud/DashScope, or local Ollama/vLLM)
"""
from functools import lru_cache
from tku_rag import config as c


# Clients are cached on purpose: if a client is created inline and immediately
# garbage-collected, google-genai closes its connection ("client has been closed").
@lru_cache(maxsize=1)
def _gemini_client():
    from google import genai
    return genai.Client(api_key=c.GEMINI_API_KEY)


@lru_cache(maxsize=1)
def _qwen_client():
    from openai import OpenAI
    return OpenAI(api_key=c.QWEN_API_KEY or "none", base_url=c.QWEN_BASE_URL)


def generate(prompt: str, temperature: float = 0.2, max_tokens: int = 400) -> str:
    if c.LLM_PROVIDER == "gemini":
        from google.genai import types
        r = _gemini_client().models.generate_content(
            model=c.GEMINI_MODEL, contents=prompt,
            config=types.GenerateContentConfig(temperature=temperature, max_output_tokens=max_tokens))
        return r.text or ""
    if c.LLM_PROVIDER == "qwen":
        r = _qwen_client().chat.completions.create(
            model=c.QWEN_MODEL, temperature=temperature, max_tokens=max_tokens,
            messages=[{"role": "user", "content": prompt}])
        return r.choices[0].message.content or ""
    raise ValueError(f"Unknown LLM_PROVIDER: {c.LLM_PROVIDER}")
