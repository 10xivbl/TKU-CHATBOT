"""Fast checks for rag/graphrag.py: no BGE-M3 load, no Gemini, Neo4j unreachable on purpose.

Run from the repo root:  python -m rag.test_graphrag
"""
import os
import sys
import types
from types import SimpleNamespace

os.environ["NEO4J_URI"] = "bolt://127.0.0.1:1"  # nothing listens there: every Neo4j call fails fast
os.environ["GEMINI_API_KEY"] = "test-key"  # Gemini is never called (generate is replaced); no .env needed
fake = types.ModuleType("FlagEmbedding")
fake.BGEM3FlagModel = fake.FlagReranker = lambda *a, **k: None  # skip the ~2GB model
sys.modules["FlagEmbedding"] = fake

import rag.graphrag as g  # noqa: E402

# citations: renumbered to the shown sources, hidden ones dropped with their comma
assert g.format_reply("**Room E646** [3].", [("a", "u1"), ("b", "u2"), ("c", "u3")], "HIGH") == "Room E646 [1].\n\n[1] c\nu3"
assert g.renumber("Fee is NT$100 [1], paid at the bank [4]. Office [2, 4].", [4, 2]) == \
    "Fee is NT$100, paid at the bank [1]. Office [1, 2]."
assert g.choose_refs("x [3] y [1]", 4, "HIGH") == [3, 1]       # confident: cited sources only
assert g.choose_refs("no cites", 4, "HIGH") == []          # cites nothing: no links (I don't know, thanks...)
assert g.choose_refs("x [2]", 4, "LOW") == [2]                 # unsure: still only what it cites, no extra links
assert g.choose_refs("a [4] b [1, 3] c [2] d [5]", 6, "LOW") == [4, 1, 3]  # at most 3, in citation order
assert g.choose_refs("x [9]", 2, None) == []                    # out-of-range citation ignored
assert g.split_confidence("Answer [1].\n**CONFIDENCE: low**") == ("Answer [1].", "LOW")
# off-topic / nothing relevant: a plain sentence, no source list, no citation numbers
assert g.split_confidence("I can only help with TKU questions.\nCONFIDENCE: NONE") == ("I can only help with TKU questions.", "NONE")
assert g.format_reply("I can only help with TKU questions [2].", [("a", "u1"), ("b", "u2")], "NONE") == \
    "I can only help with TKU questions."

# academic term (ROC year, semester 1 = Aug-Jan)
from datetime import date  # noqa: E402
for d, want in [(date(2026, 12, 7), "semester 1 of academic year 115"), (date(2026, 8, 1), "semester 1 of academic year 115"),
                (date(2027, 1, 31), "semester 1 of academic year 115"), (date(2027, 2, 1), "semester 2 of academic year 115"),
                (date(2026, 7, 31), "semester 2 of academic year 114")]:
    assert want in g.current_term(d), (d, g.current_term(d))

# older academic-year documents go last, unless the question names a year
g.academic_term = lambda today: (115, 1)
doc = lambda url, title="": SimpleNamespace(payload={"url": url, "title": title})
docs = [doc("https://a/114%E6%96%B0%E7%94%9F.pdf"), doc("https://b/cal", "教務處"), doc("https://c/x", "115學年度第1學期獎學金"),
        doc("https://d/y", "113學年度行事曆"), doc("https://e/z", "116學年度招生")]
assert [p.payload["url"][8] for p in g.prefer_current_year(docs, "When is the final exam?")] == list("bcead")
assert g.prefer_current_year(docs, "113學年度行事曆") == docs

# www.x and x are the same page: one copy kept
pt = lambda url, i: SimpleNamespace(payload={"url": url, "chunk_index": i, "host": url.split("/")[2]})
kept = g.diversify([pt("https://www.acad.tku.edu.tw/cal", 0), pt("https://acad.tku.edu.tw/cal", 0), pt("https://acad.tku.edu.tw/cal", 5)])
assert [(p.payload["url"], p.payload["chunk_index"]) for p in kept] == [("https://www.acad.tku.edu.tw/cal", 0), ("https://acad.tku.edu.tw/cal", 5)]

# date questions get the whole official calendar first (in chunk order), without a second copy of it
cal = [pt(g.CALENDAR_URL, 1), pt(g.CALENDAR_URL, 0)]
real_qd, g.qd = g.qd, SimpleNamespace(scroll=lambda *a, **k: (cal, None))
other = [pt("https://www.acad.tku.edu.tw/get_page?t=rtdoc&rtdoc_id=OAA201&lang=tw", 5), pt("https://x/fee", 0)]
assert [(p.payload["url"][8:12], p.payload["chunk_index"]) for p in g.with_calendar(other, "下學期什麼時候開學？")] == \
    [("acad", 0), ("acad", 1), ("x/fe", 0)]  # the recrawled calendar replaces the old www. copy
assert g.with_calendar(other, "How much is tuition?") == other
assert g.with_calendar(other, "When can I apply to transfer to another department?")[0].payload["chunk_index"] == 0  # eval Q7
g.qd = SimpleNamespace(scroll=lambda *a, **k: ([], None))
assert g.with_calendar(other, "下學期什麼時候開學？") == other  # calendar not indexed: search results kept
g.qd = real_qd

# language
assert g.question_lang("資訊工程學系系主任是誰？") == "zh" and g.question_lang("Who chairs CSIE?") == "en"
g.KG_NAMES = {"陳世興"}
assert not g.mixes_languages("The chair is 陳世興 [1].", "en")  # a known name in Chinese is allowed
assert g.mixes_languages("The chair is 系主任 [1].", "en")
assert g.mixes_languages("系主任是 Chen Shih-Hsin, the chair of the department.", "zh")

# knowledge-graph linking: longest alias wins, short English aliases and words inside words do not match
g.KG_ORGS = [{"key": "csie.tku.edu.tw", "aliases": ["資訊工程學系", "資工系", "CSIE"]},
             {"key": "tku.edu.tw", "aliases": ["淡江大學", "TKU"]},
             {"key": "im.tku.edu.tw", "aliases": ["IM"]}]
assert g.kg_link("淡江大學資訊工程學系系主任 陳世興") == (["csie.tku.edu.tw", "tku.edu.tw"], ["陳世興"])
assert g.kg_link("淡江大學資工系") == (["tku.edu.tw", "csie.tku.edu.tw"], [])
assert g.kg_link("Who is the CSIE chair? I'm new") == (["csie.tku.edu.tw"], [])

# get_rag_response: Neo4j down still answers; empty LLM reply and errors give a short message
pts = [SimpleNamespace(payload={"id": "a_0", "url": "https://x.tku.edu.tw/fee", "title": "Fees", "text": "Tuition is NT$50,000.",
                                "chunk_index": 0, "host": "x.tku.edu.tw"})]
g.retrieve = lambda q, k=20: pts
g.expand_query = lambda q: q
for llm_reply, expected in [("Tuition is NT$50,000 [1].\nCONFIDENCE: HIGH", "Tuition is NT$50,000 [1].\n\n[1] Fees\nhttps://x.tku.edu.tw/fee"),
                            ("", "I don't know."),
                            ("CONFIDENCE: LOW", "I don't know.")]:
    g.generate = lambda prompt, temperature=0.2, max_tokens=400, r=llm_reply: r
    assert g.get_rag_response("How much is tuition?") == expected, (llm_reply, g.get_rag_response("How much is tuition?"))
g.retrieve = lambda q, k=20: []
assert g.get_rag_response("資工系在哪裡？") == "我不知道。"
assert g.get_rag_response("   \n ") == "Please type a question."
seen_q = []
g.retrieve = lambda q, k=20: (seen_q.append(q), [])[1]
g.get_rag_response("x" * 5000)
assert len(seen_q[-1]) == g.MAX_QUESTION_CHARS  # long messages are cut before search


def boom(*a, **k):
    raise RuntimeError("429 RESOURCE_EXHAUSTED")


g.retrieve = boom
assert g.get_rag_response("How much is tuition?") == "Too many questions right now. Please try again in a minute."
assert g.get_rag_response("學費多少？") == "目前提問人數過多，請一分鐘後再試。"
g.retrieve = lambda q, k=20: 1 / 0
assert g.get_rag_response("How much is tuition?") == "AI system is busy"
print("graphrag tests ok")
