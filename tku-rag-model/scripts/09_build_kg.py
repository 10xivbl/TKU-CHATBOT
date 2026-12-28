"""Entity knowledge graph centred on Tamkang University (rules over crawled pages + one LLM call for abbreviations).

Usage (from tku-rag-model/):  python -m scripts.09_build_kg [--dry-run] [--no-llm] [--self-test] [--sources=../tku/sources.json]
Run after 07_build_graph (it adds to the Site/Page nodes). Safe to re-run: it rebuilds only the parts it owns.

Schema added:
  (:University)-[:HAS_CATEGORY]->(:Category)-[:HAS_TOPIC]->(:Topic)
      Organization | People | Academic | News & Events | University Services | Sources & Updates
  (:Site:Organization {key, name_zh, name_en, type, aliases})-[:PART_OF]->(:University)
  (:Organization)-[:IS_A]->(:Topic)       Colleges / Departments / Offices / Centers / Sectors / Programs / Libraries
  (:Person {key, name, email, expertise})-[:MEMBER_OF {title, source_url}]->(:Organization)
  (:Person)-[:HOLDS {role, mentions, doc_year, historical, source_url, source_title}]->(:Organization)
  (:Person)-[:IS_A]->(:Topic)             Faculty / Professors / Staff / Administrators
  (:Page)-[:ABOUT]->(:Topic)              academic, news, services and Webpages / PDFs
  (:Page {crawled_at, last_changed, update_schedule})
"""
import glob
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from urllib.parse import urlsplit
from tku_rag.chunks import current_chunks

CURRENT_YEAR = date.today().year  # undated staff lists count as current when the graph is built
HISTORICAL_BEFORE = CURRENT_YEAR - 5  # a document about an older year is reported as historical, never as current

CATEGORIES = {
    "Organization": ["Colleges", "Departments", "Offices", "Centers", "Sectors"],
    "People": ["Faculty", "Professors", "Staff", "Administrators"],
    "Academic": ["Programs", "Courses", "Curriculum", "Academic calendars"],
    "News & Events": ["News", "Announcements", "Activities", "Achievements"],
    "University Services": ["Scholarships", "Admissions", "Libraries", "Student services"],
    "Sources & Updates": ["Webpages", "PDFs"],
}

# Page -> topic rules, matched against lower-cased "title url"
PAGE_TOPICS = {
    "Programs": r"學程|學位|碩士班|博士班|學士班|專班|雙聯|program|degree",
    "Courses": r"課程|課表|開課|選課|course|syllabus",
    "Curriculum": r"修業|必修|選修|學分|畢業條件|核心能力|curriculum|credit",
    "Academic calendars": r"行事曆|校曆|calendar",
    "News": r"新聞|消息|報導|news",
    "Announcements": r"公告|通知|announcement|notice",
    "Activities": r"活動|講座|研習|工作坊|資工週|營隊|event|activit|workshop|seminar",
    "Achievements": r"榮獲|獲獎|得獎|恭喜|賀|award|achievement",
    "Scholarships": r"獎學金|助學金|獎助|scholarship|financial aid",
    "Admissions": r"招生|入學|簡章|admission|enroll|adms\.",
    "Libraries": r"圖書館|library|lib\.tku",
    "Student services": r"宿舍|住宿|學務|諮商|輔導|健康|保險|dorm|housing|student affairs|counsel",
}

SURNAMES = set("陳林黃張李王吳劉蔡楊許鄭謝郭洪曾邱廖賴徐周葉蘇莊呂江何蕭羅高潘簡朱鍾游彭詹胡施沈余盧梁趙顏柯翁魏孫戴范方宋鄧杜傅侯溫薛丁馬蔣唐卓藍馮姚石董紀歐程連古汪湯姜田康鄒白涂尤巫韓龔嚴袁鐘黎金阮陸倪夏童邵柳葛熊段尹霍惠包牛衛饒")
CJK_NAME = r"[一-鿿](?:\s?[一-鿿]){1,2}"  # 2-3 characters, allows "惠 霖"
ROLE = r"系主任|所長|院長|館長|處長|學程主任|中心主任|主任"
AFTER_NAME = r"(?=$|[^一-鿿]|教授|副教授|助理教授|老師|博士)"
FORMER = re.compile(r"(前|原|歷任|首任|曾任|第.任)$")
NOT_NAME_LINE = re.compile(r"^(辦公室|研究|學歷|授課|專任|兼任|職稱|電話|信箱|網站|師資|系所|教師|行政|本系|首頁|Email|學術)")


def site_key(host: str) -> str:  # same rule as 07_build_graph
    host = (host or "").lower().strip(".")
    return host[4:] if host.startswith("www.") else host


def clean_name(s: str) -> str:
    return re.sub(r"\s", "", s)


def is_person_name(name: str) -> bool:
    # last-char check drops unit names that start with a surname character: 童軍團, 董事會, 歐語系
    return 2 <= len(name) <= 3 and name[0] in SURNAMES and name[-1] not in "系團會處組館室部所院"


def doc_year(title: str):
    """Latest year a document title refers to: 2024, 1986_2000 -> 2000, 115學年度 -> 2026. None if no year."""
    years = [int(y) for y in re.findall(r"(?<!\d)(19[5-9]\d|20[0-4]\d)(?!\d)", title or "")]
    years += [int(n) + 1911 for n in re.findall(r"(?<!\d)(\d{2,3})\s*(?:學年度|學年|年度)", title or "") if 60 <= int(n) <= 130]
    return max(years) if years else None


def page_year(title: str, text: str):
    """Title year, else the first full date near the top of the page (news publish dates: 2024-05-01, 2024/5/1, 113.05.01)."""
    y = doc_year(title)
    if y: return y
    m = re.search(r"(?<!\d)(20[0-4]\d|19[5-9]\d)\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}|(?<!\d)(1[01]\d)\s*[./年]\s*\d{1,2}\s*[./月]\s*\d{1,2}",
                  (text or "")[:600])
    if not m: return None
    return int(m.group(1)) if m.group(1) else int(m.group(2)) + 1911


def org_type(name: str):
    if not name: return None
    if name.endswith("學院"): return "Colleges"
    if re.search(r"學程|專班|學位", name): return "Programs"
    if re.search(r"(學系|系|研究所|所)$", name): return "Departments"
    if "圖書館" in name: return "Libraries"
    if "中心" in name: return "Centers"
    if name.endswith("組"): return "Sectors"
    if re.search(r"(處|室|會|辦公室|館)$", name): return "Offices"
    return None


def person_topics(title: str):
    t = set()
    if re.search(r"教授", title): t.add("Professors")
    if re.search(r"教授|講師|教師", title): t.add("Faculty")
    if re.search(r"兼.*(主任|長)|^(系主任|所長|院長|館長|處長|主任)", title): t.add("Administrators")
    if re.search(r"行政|專員|組員|助理|秘書|技士|技正|辦事員", title) and "教授" not in title: t.add("Staff")
    return sorted(t)


def faculty_blocks(text: str):
    """Yield (name, title, email, expertise) from '姓名/職稱/Email' style staff listings."""
    lines = [l.strip() for l in text.split("\n")]
    for i, line in enumerate(lines):
        m = re.match(r"^職\s*稱\s*[:：]\s*(.+)$", line)
        if not m: continue
        title = re.split(r"\s+(?:學歷|辦公室|研究|Email|電話|授課)", m.group(1))[0].strip()[:60]
        name = None
        for j in list(range(i - 1, max(-1, i - 4), -1)) + [i + 1, i + 2]:
            if not 0 <= j < len(lines): continue
            cand = re.sub(r"^姓\s*名\s*[:：]\s*", "", lines[j])
            mm = re.match(rf"^({CJK_NAME}){AFTER_NAME}", cand)
            if mm and not NOT_NAME_LINE.match(cand) and is_person_name(clean_name(mm.group(1))):
                name = clean_name(mm.group(1)); break
        if not name: continue
        email = expertise = None
        for l in lines[i + 1:i + 9]:
            if re.match(r"^職\s*稱", l): break
            e = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", l)
            if e and not email: email = e.group(0).lower()
            x = re.match(r"^(?:研究專長|研究領域|授課領域|學術專長|專長)\s*[:：]?\s*(.+)", l)
            if x and not expertise: expertise = x.group(1)[:120]
        yield name, title, email, expertise


def leader_mentions(text: str, alias_re: str, own_org_type):
    """Yield (name, role, alias_or_None) for 'X系主任陳某', '陳某（X系主任）', '本系陳某主任', ... mentions."""
    name = rf"(?P<name>{CJK_NAME}){AFTER_NAME}"
    pats = []
    if alias_re:
        pats += [rf"(?P<org>{alias_re})\s*(?P<role>{ROLE})\s*{name}",
                 rf"(?P<org>{alias_re})\s*(?P<name>{CJK_NAME})\s*(?P<role>{ROLE})",
                 rf"(?P<name>{CJK_NAME})\s*[（(]\s*(?P<org>{alias_re})\s*(?P<role>{ROLE})\s*[）)]",
                 rf"(?P<name>{CJK_NAME})\s*[–\-—]\s*(?P<org>{alias_re})\s*(?P<role>{ROLE})"]
    if own_org_type in ("Departments", "Colleges", "Programs", "Centers"):  # on the unit's own website
        pats += [rf"本(?:系|所|院|學程|中心)\s*(?P<name>{CJK_NAME})\s*(?P<role>{ROLE})",
                 rf"(?<![一-鿿])(?P<role>系主任|所長|院長){name}"]
    for p in pats:
        for m in re.finditer(p, text):
            n = clean_name(m.group("name"))
            if not is_person_name(n) or FORMER.search(text[max(0, m.start() - 3):m.start()]): continue
            yield n, m.group("role"), m.groupdict().get("org")


def load_pages():
    """url -> page record, only for pages that were chunked (so every source also exists in Qdrant/Neo4j)."""
    chunked = set(current_chunks()[0])
    pages = {}
    for f in sorted(glob.glob("data/inbox/*.jsonl")):
        for line in open(f, encoding="utf-8"):
            if not line.strip(): continue
            r = json.loads(line)
            if r["url"] in chunked:
                pages[r["url"]] = {**pages.get(r["url"], {}), **{k: v for k, v in r.items() if v not in (None, "")}}
    return pages


def org_names(pages, sources_path):
    """site key -> (name_zh, name_en). zh: the title segment repeated across a site's pages; en: crawler labels."""
    seg = defaultdict(Counter)
    for url, p in pages.items():
        key = site_key(urlsplit(url).hostname)
        for s in re.split(r"\s*[–|｜—]\s*|\s+-\s+|--|-(?=淡江)|(?<=】)|^【|】", p.get("title") or ""):
            s = re.sub(r"^淡江大學|^【|】$", "", s.strip()).strip()
            if re.search(r"[一-鿿]", s) and 2 <= len(s) <= 20 and org_type(s):
                seg[key][s] += 1
    zh = {k: c.most_common(1)[0][0] for k, c in seg.items()}
    en = {}
    try:
        for url, label in json.load(open(sources_path, encoding="utf-8")).get("base", {}).items():
            en[site_key(urlsplit(url).hostname)] = label
    except OSError:
        print(f"(no {sources_path}: English names skipped)")
    return {k: (zh.get(k), en.get(k)) for k in set(zh) | set(en)}


def llm_abbreviations(orgs):
    """One Gemini call: common student abbreviations, e.g. 資訊工程學系 -> 資工系, 資工, CSIE."""
    from tku_rag.llm import generate
    listing = "\n".join(f"{k} | {zh or ''} | {en or ''}" for k, (zh, en) in sorted(orgs.items()))
    out = generate("Below are Tamkang University (淡江大學) units as 'site | Chinese name | English name'. For each, give the "
                   "short names students commonly use, in Traditional Chinese and English acronyms "
                   "(e.g. 資訊工程學系 -> 資工系, 資工, CSIE). Only well-known abbreviations; [] if none. "
                   "Answer with one JSON object {site: [abbreviations]} and nothing else.\n\n" + listing,
                   temperature=0.0, max_tokens=8000)
    try:
        data = json.loads(re.sub(r"^```(?:json)?|```$", "", out.strip(), flags=re.M))
    except json.JSONDecodeError:
        print("(LLM abbreviations not valid JSON: skipped)"); return {}
    return {k: [a.strip() for a in v if isinstance(a, str) and 2 <= len(a.strip()) <= 12]
            for k, v in data.items() if k in orgs and isinstance(v, list)}


def aliases_for(key, zh, en, extra):
    a = set(extra)
    if zh:
        a.add(zh)
        if zh.endswith("學系"): a.add(zh[:-2] + "系")
    if en: a.add(en)
    first = key.split(".")[0]
    if len(first) >= 4 and first.isalpha(): a.add(first.upper())
    a -= {"淡江大學", "淡江", "TKU", "Tamkang University"}  # the university's own name would match almost every question
    return sorted(a, key=len, reverse=True)


def build(pages, sources_path, use_llm):
    names = org_names(pages, sources_path)
    abbr = llm_abbreviations(names) if use_llm else {}
    orgs = {}
    for key, (zh, en) in names.items():
        orgs[key] = {"key": key, "name_zh": zh, "name_en": en, "type": org_type(zh) or ("Departments" if en else None),
                     "aliases": aliases_for(key, zh, en, abbr.get(key, []))}
    cjk_alias = {a: k for k, o in orgs.items() for a in o["aliases"] if re.search(r"[一-鿿]", a) and len(a) >= 2}
    alias_re = "|".join(re.escape(a) for a in sorted(cjk_alias, key=len, reverse=True))

    people, members, holds = {}, [], defaultdict(lambda: {"mentions": 0, "doc_year": None, "url": None, "title": None})
    by_name = {}  # (site, name) -> person key

    def person(site, name, email=None, expertise=None):
        key = by_name.get((site, name)) or email or f"{name}@{site}"
        by_name[(site, name)] = key
        p = people.setdefault(key, {"key": key, "name": name, "email": email, "expertise": expertise, "topics": set()})
        p["expertise"] = p["expertise"] or expertise
        return p

    def add_hold(pkey, site, role, url, title, y):
        if site not in orgs: return
        o_type = orgs[site]["type"]
        if role == "主任" and o_type == "Departments": role = "系主任"
        h = holds[(pkey, site, role)]
        h["mentions"] += 1
        if h["url"] is None or (y or 0) > (h["doc_year"] or 0):
            h.update(doc_year=y, url=url, title=title)

    page_topics = {}
    for url, p in pages.items():
        site, text, title = site_key(urlsplit(url).hostname), p.get("text") or "", p.get("title") or ""
        y = page_year(title, text)
        for name, ptitle, email, expertise in faculty_blocks(text):
            per = person(site, name, email, expertise)
            per["topics"].update(person_topics(ptitle))
            members.append({"person": per["key"], "site": site, "title": ptitle, "url": url})
            r = re.search(rf"兼\s*((?:[一-鿿]{{0,4}})?(?:{ROLE}))", ptitle)
            # staff listings show the current team: date them to the crawl when the page itself has no date
            if r: add_hold(per["key"], site, r.group(1), url, title, y or CURRENT_YEAR)
        for name, role, alias in leader_mentions(text, alias_re, orgs.get(site, {}).get("type")):
            target = cjk_alias.get(alias) if alias else site
            if target:
                per = person(target, name)
                per["topics"].add("Administrators")
                add_hold(per["key"], target, role, url, title, y)
        hay = f"{title} {url}".lower()
        t = [name for name, pat in PAGE_TOPICS.items() if re.search(pat, hay)]
        if p.get("kind") == "article" and "News" not in t: t.append("News")
        t.append("PDFs" if p.get("type") == "pdf" else "Webpages")
        page_topics[url] = t

    hold_rows = [{"person": pk, "site": s, "role": r, "mentions": h["mentions"], "doc_year": h["doc_year"],
                  "historical": bool(h["doc_year"] and h["doc_year"] < HISTORICAL_BEFORE),
                  "url": h["url"], "title": h["title"]} for (pk, s, r), h in holds.items()]
    page_rows = [{"url": u, "topics": t, "crawled_at": pages[u].get("crawled_at"),
                  "last_changed": pages[u].get("last_changed"), "schedule": pages[u].get("section")}
                 for u, t in page_topics.items()]
    person_rows = [{**p, "topics": sorted(p["topics"])} for p in people.values()]
    org_rows = [o for o in orgs.values() if o["name_zh"] or o["name_en"]]
    return org_rows, person_rows, members, hold_rows, page_rows


def batches(xs, n=500):
    for i in range(0, len(xs), n): yield xs[i:i + n]


def write(org_rows, person_rows, members, hold_rows, page_rows):
    from neo4j import GraphDatabase
    from tku_rag import config as c
    cats = [{"cat": k, "topics": v} for k, v in CATEGORIES.items()]
    with GraphDatabase.driver(c.NEO4J_URI, auth=(c.NEO4J_USER, c.NEO4J_PASSWORD)) as d, d.session() as s:
        s.run("CREATE CONSTRAINT person_key IF NOT EXISTS FOR (p:Person) REQUIRE p.key IS UNIQUE")
        s.run("CREATE CONSTRAINT topic_name IF NOT EXISTS FOR (t:Topic) REQUIRE t.name IS UNIQUE")
        # rebuild only what this script owns
        s.run("MATCH (p:Person) DETACH DELETE p")
        s.run("MATCH (:Page)-[r:ABOUT]->(:Topic) DELETE r")
        s.run("MATCH (o:Organization)-[r:IS_A|PART_OF]->() DELETE r")
        s.run("MATCH (o:Organization) REMOVE o:Organization")
        s.run("MERGE (u:University {name:'Tamkang University'}) SET u.name_zh='淡江大學', u.site='tku.edu.tw' "
              "WITH u UNWIND $cats AS x MERGE (c:Category {name:x.cat}) MERGE (u)-[:HAS_CATEGORY]->(c) "
              "WITH c, x UNWIND x.topics AS t MERGE (tp:Topic {name:t}) MERGE (c)-[:HAS_TOPIC]->(tp)", cats=cats)
        for b in batches(org_rows):
            s.run("MATCH (u:University {name:'Tamkang University'}) UNWIND $r AS x MERGE (o:Site {key:x.key}) "
                  "SET o:Organization, o.name_zh=x.name_zh, o.name_en=x.name_en, o.type=x.type, o.aliases=x.aliases "
                  "MERGE (o)-[:PART_OF]->(u) WITH o, x MATCH (t:Topic {name:x.type}) MERGE (o)-[:IS_A]->(t)", r=b)
        for b in batches(person_rows):
            s.run("UNWIND $r AS x MERGE (p:Person {key:x.key}) SET p.name=x.name, p.email=x.email, p.expertise=x.expertise "
                  "WITH p, x UNWIND x.topics AS t MATCH (tp:Topic {name:t}) MERGE (p)-[:IS_A]->(tp)", r=b)
        for b in batches(members):
            s.run("UNWIND $r AS x MATCH (p:Person {key:x.person}) MATCH (o:Site {key:x.site}) "
                  "MERGE (p)-[m:MEMBER_OF]->(o) SET m.title=x.title, m.source_url=x.url", r=b)
        for b in batches(hold_rows):
            s.run("UNWIND $r AS x MATCH (p:Person {key:x.person}) MATCH (o:Site {key:x.site}) "
                  "MERGE (p)-[h:HOLDS {role:x.role}]->(o) SET h.mentions=x.mentions, h.doc_year=x.doc_year, "
                  "h.historical=x.historical, h.source_url=x.url, h.source_title=x.title", r=b)
        for b in batches(page_rows):
            s.run("UNWIND $r AS x MATCH (p:Page {url:x.url}) "
                  "SET p.crawled_at=x.crawled_at, p.last_changed=x.last_changed, p.update_schedule=x.schedule "
                  "WITH p, x UNWIND x.topics AS t MATCH (tp:Topic {name:t}) MERGE (p)-[:ABOUT]->(tp)", r=b)


def self_test():
    text = "專任師資\n陳世興 – 資工系主任\n職稱：副教授兼系主任\n電話：(02) 2621\nEmail: abc@mail.tku.edu.tw\n研究專長: 深度學習"
    assert list(faculty_blocks(text)) == [("陳世興", "副教授兼系主任", "abc@mail.tku.edu.tw", "深度學習")]
    assert list(faculty_blocks("惠 霖\n職稱：教授\n")) == [("惠霖", "教授", None, None)]
    alias = "資訊工程學系|資工系"
    got = {(n, r) for n, r, _ in leader_mentions("資訊工程學系系主任陳世興、金鷹校友 / 陳世興 （資工系主任） / 主講人：資工系 陳世興主任", alias, None)}
    assert got == {("陳世興", "系主任"), ("陳世興", "主任")}, got
    assert not list(leader_mentions("前系主任陳世興", "", "Departments"))
    assert doc_year("淡江大學校史續編1986_2000") == 2000 and doc_year("115學年度 新生手冊") == 2026 and doc_year("師資") is None
    assert page_year("新聞", "發佈日期：2024-05-01 內容") == 2024 and page_year("公告", "113.05.01 公告") == 2024
    assert not any(map(is_person_name, ["童軍團", "董事會", "歐語系"])) and is_person_name("陳世興")
    assert aliases_for("tamx.tku.edu.tw", None, "TAMX", ["淡江大學", "淡江"]) == ["TAMX"]
    assert org_type("資訊工程學系") == "Departments" and org_type("工學院") == "Colleges" and org_type("覺生紀念圖書館") == "Libraries"
    print("self-test ok")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test(); sys.exit()
    sources = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("--sources=")), "../tku/sources.json")
    pages = load_pages()
    if not pages: sys.exit("No pages: needs data/inbox/*.jsonl and data/chunks_*.jsonl")
    rows = build(pages, sources, use_llm="--no-llm" not in sys.argv and "--dry-run" not in sys.argv)
    org_rows, person_rows, members, hold_rows, page_rows = rows
    print(f"pages {len(page_rows)} | organizations {len(org_rows)} | people {len(person_rows)} | "
          f"memberships {len(members)} | leadership facts {len(hold_rows)}")
    if "--dry-run" in sys.argv:
        show = [a for a in sys.argv[1:] if not a.startswith("--")]  # e.g. csie.tku.edu.tw engineering.tku.edu.tw
        for h in sorted(hold_rows, key=lambda h: (h["site"], -(h["doc_year"] or 0), -h["mentions"])):
            if h["site"] in show or (not show and h["mentions"] >= 5):
                print("  ", h["site"], h["role"], h["person"].split("@")[0], "mentions", h["mentions"], "year", h["doc_year"],
                      "historical" if h["historical"] else "")
        sys.exit()
    write(*rows)
    print("Knowledge graph written.")
