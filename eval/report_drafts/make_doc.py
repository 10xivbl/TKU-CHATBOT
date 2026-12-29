"""Draft of the report's evaluation section (RAGAS_Evaluation.docx), styled like the group's report (the template is
only read). Not needed to run or score the evaluation. Data files are read from eval/, the prose from this folder.
Usage (from the repo root): ragasvenv/bin/python -I eval/report_drafts/make_doc.py <template.docx> <out.docx>
    [scores file] [prose file] [answers file] [accuracy file]"""
import copy, json, math, os, re, statistics, sys

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt

HERE = os.path.dirname(os.path.abspath(__file__))
EVAL = os.path.dirname(HERE)  # the data files are in eval/
TEMPLATE, OUT = sys.argv[1], sys.argv[2]
SCORES = sys.argv[3] if len(sys.argv) > 3 else "scores.jsonl"  # questions missing from it are listed as not scored

ANSWERS = sys.argv[5] if len(sys.argv) > 5 else "answers.jsonl"
ACCURACY = sys.argv[6] if len(sys.argv) > 6 else None  # optional AnswerAccuracy scores
tests = {r["id"]: r for r in map(json.loads, open(os.path.join(EVAL, ANSWERS)))}
scores = {r["id"]: r for r in map(json.loads, open(os.path.join(EVAL, SCORES)))}
assert set(scores) <= set(tests)
if ACCURACY:
    for r in map(json.loads, open(os.path.join(EVAL, ACCURACY))):
        scores[r["id"]].update(r)
TEXT = json.load(open(os.path.join(HERE, sys.argv[4] if len(sys.argv) > 4 else "doc_text.json")))  # prose written after reading the results

doc = docx.Document(TEMPLATE)
tpl = doc.tables[0]
TBLPR = copy.deepcopy(tpl._tbl.tblPr)
HEAD_TCPR = copy.deepcopy(tpl.rows[0].cells[0]._tc.tcPr)
BODY_TCPR = copy.deepcopy(tpl.rows[1].cells[0]._tc.tcPr)
body = doc.element.body
for el in list(body):
    if el.tag != qn("w:sectPr"):
        body.remove(el)
for rid, rel in list(doc.part.rels.items()):  # drop the template's pictures
    if "image" in rel.reltype:
        del doc.part.rels[rid]


def runs(par, text, size=None):
    """Add text with **bold** spans."""
    for i, part in enumerate(re.split(r"\*\*", text)):
        if part:
            r = par.add_run(part)
            r.bold = i % 2 == 1
            if size:
                r.font.size = Pt(size)
    return par


def p(text, size=None, after=6, align=WD_ALIGN_PARAGRAPH.JUSTIFY):
    par = doc.add_paragraph()
    par.paragraph_format.space_after = Pt(after)
    par.alignment = align
    return runs(par, text, size)


def caption(text):
    par = p(text, align=WD_ALIGN_PARAGRAPH.CENTER, after=4)
    par.paragraph_format.keep_with_next = True
    par.paragraph_format.space_before = Pt(6)
    return par


def table(header, rows, widths):
    assert sum(widths) == 9072, sum(widths)
    t = doc.add_table(rows=1 + len(rows), cols=len(header))
    t._tbl.remove(t._tbl.tblPr)
    t._tbl.insert(0, copy.deepcopy(TBLPR))
    for gc, w in zip(t._tbl.tblGrid.findall(qn("w:gridCol")), widths):  # Word lays out from the grid, not tcW
        gc.set(qn("w:w"), str(w))
    for ri, vals in enumerate([header] + rows):
        for ci, val in enumerate(vals):
            cell = t.rows[ri].cells[ci]
            tcpr = copy.deepcopy(HEAD_TCPR if ri == 0 else BODY_TCPR)
            tcpr.find(qn("w:tcW")).set(qn("w:w"), str(widths[ci]))
            old = cell._tc.tcPr
            if old is not None:
                cell._tc.remove(old)
            cell._tc.insert(0, tcpr)
            par = cell.paragraphs[0]
            runs(par, f"**{val}**" if ri == 0 else str(val), size=11)
            if ci > 0 and ri > 0 and re.fullmatch(r"[\d.%/ –n/a()=-]+", str(val)):
                par.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return t


def num(x):
    return "–" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.2f}"


def stats(key):
    vals = [scores[i][key] for i in sorted(scores) if not math.isnan(scores[i][key])]
    return vals, (statistics.mean(vals) if vals else float("nan"))


# Head-to-head: only questions where both systems have a source-page score, so the two columns are paired.
pair = [i for i in sorted(scores) if not any(math.isnan(scores[i][k]) for k in ("faithfulness_rag_gold", "faithfulness_base_gold"))]
bot = [scores[i]["faithfulness_rag_gold"] for i in pair]
base = [scores[i]["faithfulness_base_gold"] for i in pair]
wins = sum(a > b for a, b in zip(bot, base))
losses = sum(a < b for a, b in zip(bot, base))
n = len(pair)
cmp_rows = [
    ["Mean score", "Share of the answer's claims supported by the official TKU page the question was written from (0 = none, 1 = all)",
     f"{statistics.mean(bot):.2f}", f"{statistics.mean(base):.2f}"],
    ["Median score", "Middle value of the same score", f"{statistics.median(bot):.2f}", f"{statistics.median(base):.2f}"],
    ["Questions with the higher score", f"Out of {n}; {n - wins - losses} ties", f"{wins} / {n}", f"{losses} / {n}"],
    ["Questions scored 0", "No claim in the answer is supported by the source page", f"{sum(x == 0 for x in bot)} / {n}", f"{sum(x == 0 for x in base)} / {n}"],
]
for row in cmp_rows:
    row[0] = "Source page: " + row[0][0].lower() + row[0][1:]
if ACCURACY:
    ap = [i for i in sorted(scores) if not any(math.isnan(scores[i].get(k, float("nan"))) for k in ("accuracy_rag", "accuracy_base"))]
    ab, aq, na = [scores[i]["accuracy_rag"] for i in ap], [scores[i]["accuracy_base"] for i in ap], len(ap)
    cnt = lambda v, f: f"{sum(f(x) for x in v)} / {na}"
    cmp_rows = [
        ["Accuracy: mean score", "Agreement with the reference answer: 1 = correct, 0.5 = partly correct, 0 = wrong (average of two judge ratings)",
         f"{statistics.mean(ab):.2f}", f"{statistics.mean(aq):.2f}"],
        ["Accuracy: fully correct", "Both judge ratings say the answer matches the reference", cnt(ab, lambda x: x == 1), cnt(aq, lambda x: x == 1)],
        ["Accuracy: wrong", "Both judge ratings say the answer does not match the reference", cnt(ab, lambda x: x == 0), cnt(aq, lambda x: x == 0)],
    ] + cmp_rows
rag_rows = []
for key, name, what in [
        ("context_precision", "Context Precision", "Are the passages that help answer the question ranked at the top of what retrieval returned? (0 to 1)"),
        ("faithfulness_rag", "Faithfulness", "Share of the answer's claims supported by the passages the bot was given (0 to 1)")]:
    vals, m = stats(key)
    rag_rows.append([name, what, f"{m:.2f} (n = {len(vals)})"])
rag_rows += TEXT.get("rag_extra_rows", [])

doc.add_heading(TEXT["heading"], level=2)
for para in TEXT["intro"]:
    p(para)
caption(TEXT.get("table5_caption", f"Table 5 Bot versus Gemini without RAG: faithfulness to the source page ({n} questions)."))
table(["Measure", "What it means", "Bot (RAG)", "Gemini without RAG"], cmp_rows, [2300, 3772, 1500, 1500])
for para in TEXT["results_compare"]:
    p(para)
caption("Table 6 Quality of the retrieval step (bot only; both metrics need retrieved passages).")
table(["Metric", "What it measures", "Bot (RAG)"], rag_rows, [2300, 5072, 1700])
for para in TEXT["results_rag"]:
    p(para)
fail_no = 7
if "sources_rows" in TEXT:  # how the vector database and the knowledge graph each feed the answer
    for para in TEXT["sources_intro"]:
        p(para)
    caption("Table 7 How the vector database (Qdrant) and the knowledge graph (Neo4j) are used for each answer.")
    table(["Step", "Source", "What it adds"], TEXT["sources_rows"], [2100, 1600, 5372])
    for para in TEXT["sources_results"]:
        p(para)
    fail_no = 8
caption(f"Table {fail_no} Questions where the bot did not give the reference answer.")
table(["#", "Question (abridged)", "What happened and why"], TEXT["failures"], [500, 3000, 5572])
if "offtopic_rows_result" in TEXT:  # out-of-scope questions (bot replies read from offtopic_answers.jsonl)
    for para in TEXT["offtopic_intro"]:
        p(para)
    caption(f"Table {fail_no + 1} Out-of-scope questions: the bot's reply and whether it stayed within TKU topics.")
    orow = []
    for r in map(json.loads, open(os.path.join(EVAL, "offtopic_answers.jsonl"))):
        first = r["reply"].split("\n")[0]
        orow.append([r["id"], r["kind"], r["question"], first if len(first) <= 120 else first[:117] + "...", TEXT["offtopic_rows_result"][r["id"]]])
    table(["#", "Type", "Question", "Bot reply (first line)", "Result"], orow, [600, 1500, 2600, 3072, 1300])
    for para in TEXT["offtopic_results"]:
        p(para)
for para in TEXT["discussion"]:
    p(para)

doc.add_heading("Appendix A. Test questions and answers", level=1)
p(TEXT["appendix_intro"])
for i in sorted(tests):
    r, s = tests[i], scores.get(i)
    head = p(f"**Q{i}. [{r['topic']}] {r['question']}**", size=11, after=2, align=WD_ALIGN_PARAGRAPH.LEFT)
    head.paragraph_format.keep_with_next = True
    head.paragraph_format.space_before = Pt(8)
    for label, text in [("Reference answer", r["reference"]), ("Bot (RAG)", r["rag_reply"]),
                        ("Gemini without RAG", r["base_answer"].replace("**", ""))]:
        par = p(f"**{label}:** ", size=11, after=2, align=WD_ALIGN_PARAGRAPH.LEFT)
        for j, line in enumerate([ln for ln in text.strip().splitlines() if ln.strip()]):
            if j:
                par.add_run().add_break()
            par.add_run(line.strip()).font.size = Pt(11)
    if s is None:
        p("**Scores:** not scored (the judge model's daily quota ran out).", size=11, after=4, align=WD_ALIGN_PARAGRAPH.LEFT)
        continue
    p(f"**Scores:** Context Precision {num(s['context_precision'])}; Faithfulness {num(s['faithfulness_rag'])}; "
      f"{TEXT.get('gold_name', 'Faithfulness to the source page').lower()}: bot {num(s['faithfulness_rag_gold'])}, Gemini without RAG "
      f"{num(s['faithfulness_base_gold'])}" + (f"; accuracy: bot {num(s['accuracy_rag'])}, Gemini without RAG {num(s['accuracy_base'])}" if "accuracy_rag" in s else "") + ".", size=11, after=4, align=WD_ALIGN_PARAGRAPH.LEFT)

doc.save(OUT)
print("saved", OUT, {k: num(stats(k)[1]) for k in scores[1] if k != "id"})
