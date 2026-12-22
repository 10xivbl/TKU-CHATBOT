import re
import threading
import time
import uuid
from collections import OrderedDict
from datetime import date
from urllib.parse import unquote

import torch
from FlagEmbedding import BGEM3FlagModel, FlagReranker
from google import genai
from google.genai import types
from neo4j import GraphDatabase
from qdrant_client import QdrantClient, models

from config import (EMBED_MODEL, GEMINI_API_KEY, GEMINI_MODEL, NEO4J_PASSWORD, NEO4J_URI,
                    NEO4J_USER, QDRANT_COLLECTION, QDRANT_URL)

MAX_PER_PAGE, MAX_PER_HOST, MAX_HITS = 2, 3, 8  # one big PDF must not fill every slot
EXPAND_TOP = 3        # top hits that get neighbouring chunks from the graph
MAX_SIBLING_DIR = 40  # site roots are too generic to list as related pages
MAX_REFS = 3  # only sources the answer cites, in citation order
# Off: on an 8GB M-series Mac it adds ~16-40s per answer. Turn on (RERANK_K=30) on a machine with a GPU or more RAM.
USE_RERANKER = False
RERANK_K = 20          # candidates retrieved (and re-scored when the reranker is on)
LINE_MAX_CHARS = 5000  # LINE rejects longer text messages
MAX_QUESTION_CHARS = 1000  # real questions are far shorter; a pasted essay is cut here
# The official academic calendar (current year, ~9k chars). It is a flattened table that search finds only in pieces,
# so questions about dates in the year get the whole calendar. shortcut: one fixed URL; update it if TKU moves the page.
CALENDAR_URL = "https://acad.tku.edu.tw/get_page?t=rtdoc&rtdoc_id=OAA201&lang=tw"  # as in tku/sources.json (recrawled)
TIME_WORDS = re.compile(r"學期|開學|上課|寒假|暑假|放假|假期|考試|期中|期末|行事曆|校曆|註冊|加退選|畢業典禮|"
                        r"semester|term\b|exam|midterm|final|break|holiday|vacation|calendar|registration|add.?drop|"
                        r"classes (begin|start)|graduation|transfer|apply|deadline", re.I)

# the SDK default is no timeout: a hung call would leave the user with no answer and no log line
client = genai.Client(api_key=GEMINI_API_KEY, http_options=types.HttpOptions(timeout=20_000))  # ms
print("Loading BGE-M3 embedding model" + (" and reranker..." if USE_RERANKER else "..."))
DEVICE = "mps" if torch.backends.mps.is_available() else None  # Apple GPU halves rerank time; None = library default
emb = BGEM3FlagModel(EMBED_MODEL, use_fp16=False, devices=DEVICE)
reranker = FlagReranker("BAAI/bge-reranker-v2-m3", use_fp16=False, devices=DEVICE) if USE_RERANKER else None
model_lock = threading.Lock()  # background tasks run in a threadpool; run one model call at a time
qd = QdrantClient(url=QDRANT_URL)
graph = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))


def load_kg():
    """Organization aliases and person names from the knowledge graph, kept in memory for fast matching."""
    try:
        with graph.session() as s:
            orgs = [r.data() for r in s.run("MATCH (o:Organization) RETURN o.key AS key, o.aliases AS aliases")]
            # shortcut: 2-character names match too many ordinary words, so only 3+ characters are linked
            names = {r["name"] for r in s.run("MATCH (p:Person) WHERE size(p.name) >= 3 RETURN DISTINCT p.name AS name")}
        return orgs, names
    except Exception as e:
        print(f"knowledge graph not loaded: {e}")
        return [], set()


KG_RETRY_SECONDS = 60
KG_ORGS, KG_NAMES, KG_TRIED = [], set(), float("-inf")


def ensure_kg():
    """Load the KG; if it is empty (Neo4j was not up yet) try again, at most once a minute."""
    global KG_ORGS, KG_NAMES, KG_TRIED
    if KG_ORGS or time.monotonic() - KG_TRIED < KG_RETRY_SECONDS:
        return
    KG_TRIED = time.monotonic()
    KG_ORGS, KG_NAMES = load_kg()


ensure_kg()


def generate(prompt: str, temperature: float = 0.2, max_tokens: int = 400) -> str:
    r = client.models.generate_content(
        model=GEMINI_MODEL, contents=prompt,
        config=types.GenerateContentConfig(temperature=temperature, max_output_tokens=max_tokens))
    return r.text or ""


# ---------- retrieval ----------
def point_id(chunk_id: str) -> str:  # must match tku-rag-model/scripts/03_embed_and_index.py
    return str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id))


def retrieve(query: str, k: int = RERANK_K):
    with model_lock:
        o = emb.encode([query], return_dense=True, return_sparse=True)
    sp = o["lexical_weights"][0]
    return qd.query_points(
        QDRANT_COLLECTION,
        prefetch=[
            models.Prefetch(query=o["dense_vecs"][0].tolist(), using="dense", limit=max(k, 20)),
            models.Prefetch(query=models.SparseVector(indices=[int(x) for x in sp], values=[float(v) for v in sp.values()]),
                            using="sparse", limit=max(k, 20))],
        query=models.FusionQuery(fusion=models.Fusion.RRF), limit=k, with_payload=True).points


def rerank(question: str, points):
    """Re-order Qdrant points by a cross-encoder score of (question, chunk text). Best first."""
    if not points or reranker is None: return points
    pairs = [[question, clean(p.payload["text"], p.payload.get("title") or "")] for p in points]
    with model_lock:
        scores = reranker.compute_score(pairs, normalize=True)
    if not isinstance(scores, (list, tuple)): scores = [scores]
    return [p for _, p in sorted(zip(scores, points), key=lambda x: -x[0])]


def alias_in(alias: str, text: str) -> bool:
    if re.search(r"[一-鿿]", alias):
        return len(alias) >= 2 and alias in text
    return len(alias) >= 3 and re.search(rf"\b{re.escape(alias)}\b", text, re.I) is not None


def kg_link(text: str):
    """Organizations (longest alias match first, max 2) and people (max 3) named in the text."""
    found = sorted(((max((len(a) for a in o["aliases"] if alias_in(a, text)), default=0), o["key"]) for o in KG_ORGS), reverse=True)
    return [k for n, k in found if n][:2], [n for n in KG_NAMES if n in text][:3]


def kg_facts(org_keys, names):
    """Plain-text facts for the prompt plus the best evidence page, or None."""
    lines, evidence = [], []
    with graph.session() as s:
        for k in org_keys:
            o = s.run("MATCH (o:Organization {key:$k}) OPTIONAL MATCH (p:Person)-[h:HOLDS]->(o) "
                      "RETURN o.name_zh AS zh, o.name_en AS en, o.type AS type, collect(CASE WHEN p IS NULL THEN null ELSE "
                      "{name:p.name, role:h.role, mentions:h.mentions, year:h.doc_year, historical:h.historical, "
                      "url:h.source_url, title:h.source_title} END) AS leaders", k=k).single()
            if not o: continue
            lines.append(f"- {o['zh'] or ''} ({o['en'] or k}), {o['type'] or 'unit'}, website {k}")
            leaders = sorted(o["leaders"], key=lambda x: (not x["historical"], x["year"] or 0, x["mentions"]), reverse=True)
            for i, x in enumerate(leaders[:4]):
                when = f"latest source year {x['year']}" if x["year"] else "source year unknown"
                tag = "historical" if x["historical"] else ("most recent" if i == 0 else "earlier")
                lines.append(f"  - {x['role']}: {x['name']} ({tag}; {when}; seen on {x['mentions']} pages; e.g. {unquote(x['title'] or '')})")
                evidence.append((x["year"] or 0, x["url"], x["title"]))
        for n in names:
            for r in s.run("MATCH (p:Person {name:$n}) OPTIONAL MATCH (p)-[m:MEMBER_OF]->(o) OPTIONAL MATCH (p)-[h:HOLDS]->(o2) "
                           "RETURN p.email AS email, p.expertise AS expertise, collect(DISTINCT m.title + ' at ' + coalesce(o.name_zh, o.key)) AS jobs, "
                           "collect(DISTINCT h.role + ' of ' + coalesce(o2.name_zh, o2.key) + ' (' + coalesce(toString(h.doc_year), '?') + ')') AS roles, "
                           "head(collect(m.source_url)) AS url", n=n):
                parts = [x for x in (", ".join(r["jobs"]), ", ".join(r["roles"]), r["email"], r["expertise"]) if x]
                if parts:
                    lines.append(f"- {n}: " + "; ".join(parts))
                    if r["url"]: evidence.append((0, r["url"], n))
    if not lines: return None
    url = max(evidence, key=lambda e: e[0])[1] if evidence else (f"https://{org_keys[0]}" if org_keys else "")
    return "\n".join(lines), url


def expand_query(question: str) -> str:
    """Add English + Traditional Chinese synonyms (tuition fee -> 學雜費 繳費)."""
    try:
        out = generate("Write ONE line of search keywords for a Taiwanese university website that would find the "
                       "answer to this question. Give key terms in English and in Traditional Chinese, including "
                       "official terms and synonyms (e.g. tuition fee = 學雜費 註冊繳費; scholarship = 獎學金). "
                       f"{current_term(date.today())} If the question depends on time (this/next semester, exams, breaks, "
                       f"deadlines, calendar), include the academic year it refers to, e.g. {academic_term(date.today())[0]}學年度 行事曆. "
                       f"No explanation.\nQuestion: {question}", temperature=0.0, max_tokens=200)
        return (question + " " + " ".join(out.split()))[:400]
    except Exception:
        return question


DOC_YEAR = re.compile(r"(?<!\d)(1[01]\d)(?=\s*(?:學年|新生|陸生|學期|年度))")  # 114學年度, 114新生學習手冊 ...


def prefer_current_year(points, question: str):
    """Move pages whose title/URL names an older academic year (e.g. 114新生學習手冊.pdf) to the end,
    unless the question itself names a year. Older calendars otherwise get presented as this semester's."""
    if DOC_YEAR.search(question):
        return points
    cur = academic_term(date.today())[0]

    def old(p):
        m = DOC_YEAR.search(unquote(p.payload["url"]) + " " + unquote(p.payload.get("title") or ""))
        return bool(m) and int(m.group(1)) < cur
    return [p for p in points if not old(p)] + [p for p in points if old(p)]


def with_calendar(hits, question: str):
    """For questions about dates in the academic year, put the whole official calendar first."""
    if not TIME_WORDS.search(question):
        return hits
    cal = qd.scroll(QDRANT_COLLECTION, limit=100, with_payload=True, scroll_filter=models.Filter(
        must=[models.FieldCondition(key="url", match=models.MatchValue(value=CALENDAR_URL))]))[0]
    if not cal:  # calendar not indexed: keep whatever search found
        return hits
    key = lambda u: u.replace("://www.", "://", 1)
    return sorted(cal, key=lambda p: p.payload["chunk_index"]) + [h for h in hits if key(h.payload["url"]) != key(CALENDAR_URL)]


def diversify(points):
    per, per_host, keep, seen = {}, {}, [], set()
    for p in points:
        # the crawler stored some pages twice (www.x and x): treat them as one page
        u = p.payload["url"].replace("://www.", "://", 1)
        hst = (p.payload.get("host") or "").removeprefix("www.")
        if (u, p.payload.get("chunk_index")) in seen or per.get(u, 0) >= MAX_PER_PAGE or per_host.get(hst, 0) >= MAX_PER_HOST:
            continue
        seen.add((u, p.payload.get("chunk_index")))
        per[u] = per.get(u, 0) + 1
        per_host[hst] = per_host.get(hst, 0) + 1
        keep.append(p)
        if len(keep) >= MAX_HITS:
            break
    return keep


def neighbour_chunks(hits):
    ids = [h.payload["id"] for h in hits[:EXPAND_TOP]]
    have = {h.payload["id"] for h in hits}
    try:
        with graph.session() as s:
            rows = s.run("MATCH (c:Chunk)-[:NEXT]-(n:Chunk) WHERE c.id IN $ids RETURN DISTINCT n.id AS id", ids=ids)
            want = [r["id"] for r in rows if r["id"] not in have]
    except Exception as e:  # Neo4j down: answer from the search hits alone
        print(f"neighbour chunks skipped: {e}")
        return []
    return qd.retrieve(QDRANT_COLLECTION, [point_id(i) for i in want], with_payload=True) if want else []


def related_pages(urls):
    try:
        with graph.session() as s:
            rows = s.run(
                "MATCH (p:Page)-[:IN_DIR]->(d:Dir) WHERE p.url IN $u "
                "WITH DISTINCT d WHERE size([(d)<-[:IN_DIR]-(x) | x]) <= $m "
                "MATCH (d)<-[:IN_DIR]-(q:Page) WHERE NOT q.url IN $u "
                "RETURN DISTINCT q.url AS url, q.title AS title LIMIT 5", u=urls, m=MAX_SIBLING_DIR)
            return [(r["title"] or r["url"], r["url"]) for r in rows]
    except Exception as e:
        print(f"related pages skipped: {e}")
        return []


def clean(text: str, title: str) -> str:
    prefix = f"【{title}】\n"
    return text[len(prefix):] if title and text.startswith(prefix) else text


def build_context(hits, neighbours):
    """One numbered source per page. Returns (context_text, [(title, url), ...])."""
    pages = OrderedDict()
    for h in hits:
        pages.setdefault(h.payload["url"], {})[h.payload["chunk_index"]] = h.payload
    for n in neighbours:
        if n.payload["url"] in pages:
            pages[n.payload["url"]].setdefault(n.payload["chunk_index"], n.payload)
    parts, sources = [], []
    for i, (url, chunks) in enumerate(pages.items(), 1):
        ordered = [chunks[k] for k in sorted(chunks, key=lambda x: (x is None, x))]
        raw = ordered[0].get("title") or ""
        title = unquote(raw)
        body = "\n".join(clean(p["text"], raw) for p in ordered)
        parts.append(f"[{i}] {title} ({url})\n{body}")
        sources.append((title, url))
    return "\n\n".join(parts), sources


# ---------- language + citations ----------
CJK = re.compile(r"[一-鿿]")
URL = re.compile(r"https?://\S+")
CITE = re.compile(r"\[(\d+(?:\s*[,，、]\s*\d+)*)\]")
MARK = re.compile(r"\n*[ \t]*\**\s*CONFIDENCE\s*[:：]\s*(HIGH|LOW|NONE)\s*\**[ \t]*", re.I)


def question_lang(q: str) -> str:
    cjk, latin = len(CJK.findall(q)), len(re.findall(r"[A-Za-z]", q))
    return "zh" if cjk and cjk * 2 >= latin else "en"


def language_rule(lang: str) -> str:
    if lang == "en":
        return ("LANGUAGE RULE (strict): write the whole answer in English only. The context may be in Chinese: "
                "translate what you use into English. Do not include any Chinese characters (URLs are fine) and do not "
                "add a Chinese version. If you cannot answer, say 'I don't know' in English. Exception, people's names: "
                "use the English spelling written in the context (e.g. Shih-Hsin Chen); if the context has none, keep the "
                "name in Chinese characters. Never make up a romanization (Taiwanese names do not use Pinyin).")
    return ("語言規則（嚴格）：整個回答只能使用繁體中文。資料若為英文，請翻譯成中文。"
            "除網址與縮寫（如 ATM、NTD）外，不要使用英文句子，也不要附上英文版本。若無法回答，請說「我不知道」。")


def mixes_languages(ans: str, lang: str) -> bool:
    text = URL.sub("", ans)
    if lang == "en":  # a known person's name in Chinese characters is allowed (see language_rule)
        text = re.sub("|".join(map(re.escape, KG_NAMES)) or "(?!)", "", text)
    cjk, latin = len(CJK.findall(text)), len(re.findall(r"[A-Za-z]", text))
    if lang == "en":
        return cjk > 0
    return latin > 0.25 * max(cjk + latin, 1)


def split_confidence(ans: str):
    m = MARK.search(ans)
    return MARK.sub("", ans).strip(), (m.group(1).upper() if m else None)


def cited_order(ans: str, n: int):
    seen = []
    for g in CITE.findall(ans):
        for x in re.split(r"[,，、]", g):
            k = int(x)
            if 1 <= k <= n and k not in seen:
                seen.append(k)
    return seen


def choose_refs(ans: str, n_sources: int, confidence):
    """The sources the answer cites, at most MAX_REFS. Uncited sources are never shown (they were unrelated links).
    Off-topic or nothing relevant (NONE) -> none."""
    return [] if confidence == "NONE" else cited_order(ans, n_sources)[:MAX_REFS]


def renumber(ans: str, show):
    """Make citations match the shown list: [4] -> [1]; citations of hidden sources are dropped."""
    mp = {old: i for i, old in enumerate(show, 1)}

    def fix(m):
        nums = sorted({mp[int(x)] for x in re.split(r"[,，、]", m.group(1)) if int(x) in mp})
        return "[" + ", ".join(map(str, nums)) + "]" if nums else ""
    out = CITE.sub(fix, ans)
    if out == ans:
        return out
    out = re.sub(r"[ \t]*[,，、][ \t]*(?=[。.，,;；)）]|\n|$)", "", out)
    out = re.sub(r"(?<=\S) {2,}(?=\S)", " ", out)
    out = re.sub(r" +([。.，,])", r"\1", out)
    return re.sub(r"[ \t]+$", "", out, flags=re.M)


def academic_term(today: date):
    """(academic year, semester). Taiwan academic year (ROC year = AD - 1911): semester 1 is Aug-Jan, semester 2 is Feb-Jul.
    shortcut: fixed month boundaries; the exact start/end days come from TKU's academic calendar."""
    year = today.year - 1911 if today.month >= 8 else today.year - 1912
    return year, 1 if today.month >= 8 or today.month == 1 else 2


def current_term(today: date) -> str:
    year, sem = academic_term(today)
    return (f"Today is {today.isoformat()}. The current term is semester {sem} of academic year {year} "
            f"({year}學年度第{sem}學期). The academic year starts in August.")


def build_prompt(question: str, ctx: str, rel_txt: str, lang: str) -> str:
    return (f"{current_term(date.today())} Use this to decide what 'this semester', 'next semester', 'this year' "
            "or 'upcoming' mean, and whether a date in the context is past or future. Never present a date from an earlier "
            "academic year as this semester's: if the context only has an older year, give it with its year and say so. "
            "When sources give different dates for the same event, use only the source for the current academic year "
            "(its title, URL or table header names the year, e.g. 115學年度) and ignore older ones. "
            "Dates in the context often use the ROC calendar: 民國 year + 1911 = AD year (民國116年 = 2027); in a calendar "
            "table the year is in the nearest month header above the date. In TKU's calendar 期中多元評量週 is the midterm exam "
            "week and 期末多元評量週 is the final exam week.\n\n"
            "You are a helpful, confident assistant for Tamkang University (TKU) students. Answer using the "
            "context below and do not invent facts that are not in it. You only answer questions about TKU and student "
            "life there: if the question is about something else (math, general knowledge, coding, news, other schools...), "
            "do not answer it; say in one short sentence that you can only help with questions about TKU. Decide this from "
            "the question itself, not from the context: a general-knowledge question that is not about TKU or studying and "
            "living there (e.g. 'Who invented the telephone?') is off-topic even if a source happens to mention the answer. "
            "For a greeting "
            "or thanks, reply in one short sentence and invite a TKU question. Never cite rule numbers. Follow these rules:\n"
            "1. If the context answers the question, even only in part, START with the direct answer. "
            "Be specific (where, how, which website, which office, deadlines, amounts) and cite sources like [1], [2]. "
            "Never start with 'I don't know' when the context contains a relevant answer.\n"
            "2. The context may contain different kinds of information that look alike (for example application fees "
            "for applicants vs. tuition for enrolled students, or different semesters or programs). Use the passages that "
            "match what the person asked. If you use a passage about a related situation, say which situation it covers.\n"
            "3. If only part of the question is covered, give the supported part and add one short sentence on what is "
            "not covered. If several sources agree, combine them into one clear answer.\n"
            "4. Say you don't know ONLY when nothing in the context is relevant to the question.\n"
            "5. Never write placeholders such as [blank], [email] or [N/A]. If a specific detail the person asked for (an email, "
            "phone number, price, date) is not in the context, say plainly that it is not listed in the sources you found.\n"
            "6. Keep it concise: a short direct answer first, then brief details as a short list if helpful. "
            "End with one short sentence suggesting they confirm on the official TKU page when the information depends on "
            "the semester or program.\n"
            "7. Sources come from different years. Prefer the most recent one. If you use information from an older document "
            "(for example a university history record or a past academic year), say which year it refers to and never present it "
            "as current. The 'TKU knowledge graph' source summarises many pages and gives the latest year each fact was seen: "
            "for who currently holds a role, use its 'most recent' entry and mention that year.\n\n"
            f"Context:\n{ctx}\n\n"
            + (f"Other pages from the same website section (titles only, not evidence):\n{rel_txt}\n\n" if rel_txt else "")
            + f"Question: {question}\n\n{language_rule(lang)}\n\n"
            "Finally, on a new very last line write exactly 'CONFIDENCE: HIGH' if the context clearly and directly answers "
            "the question, exactly 'CONFIDENCE: LOW' if the answer is partial, indirect or uncertain, or exactly 'CONFIDENCE: NONE' if "
            "you did not answer (off-topic, greeting, or nothing in the context is relevant). "
            "This marker line is the only exception to the language rule.")


def format_reply(ans: str, sources, confidence) -> str:
    """Plain text for LINE: renumbered citations, source list, no markdown bold, within LINE's length limit."""
    show = choose_refs(ans, len(sources), confidence)
    refs = "\n".join(f"[{i}] {sources[old - 1][0]}\n{sources[old - 1][1]}" for i, old in enumerate(show, 1))
    text = renumber(ans, show).replace("**", "").strip()
    return (f"{text}\n\n{refs}" if refs else text)[:LINE_MAX_CHARS]


def get_rag_response(user_query: str) -> str:
    user_query = user_query.strip()[:MAX_QUESTION_CHARS]  # LINE allows 5000 chars: cap the embedding and Gemini cost
    if not user_query:
        return "Please type a question."
    lang = question_lang(user_query)
    try:
        search_q = expand_query(user_query)
        hits = diversify(prefer_current_year(rerank(user_query, retrieve(search_q)), user_query))
        if not hits:
            return "I don't know." if lang == "en" else "我不知道。"
        ctx, sources = build_context(with_calendar(hits, user_query), neighbour_chunks(hits))
        ensure_kg()
        try:
            facts = kg_facts(*kg_link(f"{user_query} {search_q}"))
        except Exception as e:  # the answer still works from search results alone
            print(f"knowledge graph lookup failed: {e}")
            facts = None
        if facts:
            ctx += f"\n\n[{len(sources) + 1}] TKU knowledge graph ({facts[1]})\n{facts[0]}"
            sources.append(("TKU knowledge graph", facts[1]))
        rel = related_pages([u for _, u in sources])
        rel_txt = "\n".join(f"- {t} ({u})" for t, u in rel)
        ans, conf = split_confidence(generate(build_prompt(user_query, ctx, rel_txt, lang), max_tokens=700))
        if mixes_languages(ans, lang):  # one repair pass, as in the demo
            target = "English" if lang == "en" else "Traditional Chinese"
            ans = generate(f"Rewrite the answer below entirely in {target}. Keep the meaning, the citations like [1], "
                           f"URLs and people's names unchanged. Output only the rewritten answer.\n\n{ans}", max_tokens=600)
        if not ans.strip():  # blocked or empty LLM reply: never send a message of links only
            return "I don't know." if lang == "en" else "我不知道。"
        return format_reply(ans, sources, conf)
    except Exception as e:
        print(f"RAG error: {e}")
        if "RESOURCE_EXHAUSTED" in str(e) or "429" in str(e):  # Gemini free tier: 15 requests a minute
            return ("Too many questions right now. Please try again in a minute." if lang == "en"
                    else "目前提問人數過多，請一分鐘後再試。")
        return "AI system is busy"
