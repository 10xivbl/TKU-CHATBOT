"""Fast check of the link rules in tku/links.py (lxml only, no Scrapy, no network).
They decide which news and attachments get crawled: a wrong rule silently drops new notices.

Run from tku/:  python test_links.py
"""
from tku.links import article_candidates, doc_candidates, doc_type_of, extract_links, fetchable_doc

PAGE = "https://csie.tku.edu.tw/news/"
HTML = """<html><body>
<nav><a href="/about">About the department</a></nav>
<div class="menu"><a href="/staff">Faculty and staff list</a></div>
<ul class="news">
 <li><a href="/news/1">115學年度獎學金申請公告</a> <span>2026-11-10</span></li>
 <li><a href="/news/2">Seminar on AI safety research</a> <span>Dec 16, 2025</span></li>
 <li><a href="/news/3">更多</a></li>
 <li><a href="/news/?page=2">Next page of the news list</a></li>
 <li><a href="https://csie.tku.edu.tw/">Department homepage link</a></li>
</ul>
<div class="content"><a href="/news/4">Workshop registration now open</a>
 <a href="/files/form.pdf">申請表下載</a> <a href="/dl?id=7">附件 schedule.docx</a>
 <a href="/old/notice.doc">舊版表格 notice</a> <a href="/img/a.jpg">photo of the event</a></div>
<footer><a href="/files/privacy.pdf">Privacy policy file</a></footer>
</body></html>"""

links = extract_links(HTML, PAGE)
path = lambda ls: [l["url"].split(".tw", 1)[1] for l in ls]

# news: no menu/nav/footer, no "more", no pagination, no homepage, no files; dated rows first
assert path(article_candidates(links, PAGE)) == ["/news/1", "/news/2", "/news/4"], path(article_candidates(links, PAGE))
# attachments: by extension, by the link text, or by a download-looking URL; images and footer files skipped
docs = doc_candidates(links)
assert path(docs) == ["/files/form.pdf", "/dl?id=7", "/old/notice.doc"], path(docs)
assert [fetchable_doc(l) for l in docs] == [True, True, False]  # legacy .doc is listed, not downloaded

# file type from Content-Type, then the download file name, then the URL
assert doc_type_of("application/pdf", None, "https://x/a") == "pdf"
assert doc_type_of("application/octet-stream", 'attachment; filename="%E8%A1%A8.docx"', "https://x/dl?id=1") == "docx"
assert doc_type_of("text/html; charset=utf-8", None, "https://x/a.aspx") == "html"
assert doc_type_of("application/msword", None, "https://x/a") == "legacy"
assert doc_type_of("image/png", None, "https://x/a.png") is None
print("links tests ok")
