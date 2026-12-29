"""Draft of the test-question table (testset_table.docx), styled like the group's report (the template is only read).
Not needed to run or score the evaluation.
Usage (from the repo root): ragasvenv/bin/python -I eval/report_drafts/make_table.py <template.docx> <out.docx>"""
import copy, json, os, sys

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt

HERE = os.path.dirname(os.path.abspath(__file__))
EVAL = os.path.dirname(HERE)  # testset.jsonl is in eval/
TEMPLATE, OUT = sys.argv[1], sys.argv[2]
tests = [json.loads(l) for l in open(os.path.join(EVAL, "testset.jsonl"))]
assert len(tests) == 50 and [t["id"] for t in tests] == list(range(1, 51))

doc = docx.Document(TEMPLATE)
tpl = doc.tables[0]
TBLPR = copy.deepcopy(tpl._tbl.tblPr)
HEAD_TCPR = copy.deepcopy(tpl.rows[0].cells[0]._tc.tcPr)
BODY_TCPR = copy.deepcopy(tpl.rows[1].cells[0]._tc.tcPr)
body = doc.element.body
for el in list(body):
    if el.tag != qn("w:sectPr"):
        body.remove(el)
for rid, rel in list(doc.part.rels.items()):
    if "image" in rel.reltype:
        del doc.part.rels[rid]

cap = doc.add_paragraph()
cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
cap.paragraph_format.keep_with_next = True
cap.add_run("Table 7 The 50 test questions and their reference answers.")

header = ["#", "Topic", "Question", "Reference answer"]
widths = [450, 1250, 3500, 3872]
assert sum(widths) == 9072
t = doc.add_table(rows=1 + len(tests), cols=4)
t._tbl.remove(t._tbl.tblPr)
t._tbl.insert(0, copy.deepcopy(TBLPR))
for gc, w in zip(t._tbl.tblGrid.findall(qn("w:gridCol")), widths):  # Word lays out from the grid, not tcW
    gc.set(qn("w:w"), str(w))
rows = [header] + [[str(r["id"]), r["topic"], r["question"], r["reference"]] for r in tests]
for ri, vals in enumerate(rows):
    tr = t.rows[ri]
    if ri == 0:  # repeat the header row on every page
        trpr = tr._tr.get_or_add_trPr()
        trpr.append(trpr.makeelement(qn("w:tblHeader"), {}))
    for ci, val in enumerate(vals):
        cell = tr.cells[ci]
        tcpr = copy.deepcopy(HEAD_TCPR if ri == 0 else BODY_TCPR)
        tcpr.find(qn("w:tcW")).set(qn("w:w"), str(widths[ci]))
        if cell._tc.tcPr is not None:
            cell._tc.remove(cell._tc.tcPr)
        cell._tc.insert(0, tcpr)
        par = cell.paragraphs[0]
        if ci == 0:
            par.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = par.add_run(val)
        run.bold = ri == 0
        run.font.size = Pt(10)

doc.save(OUT)
print("saved", OUT, len(tests), "rows")
