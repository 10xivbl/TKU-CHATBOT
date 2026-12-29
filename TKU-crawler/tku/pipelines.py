# Define your item pipelines here
#
# Don't forget to add your pipeline to the ITEM_PIPELINES setting
# See: https://docs.scrapy.org/en/latest/topics/item-pipeline.html

import datetime
import hashlib
import os
import re
import sqlite3

import pymupdf
import trafilatura
from scrapy.exceptions import DropItem

# Repeated footer and menu lines.
BOILER = re.compile(
    r"^(Copyright©.*|No\.151, Yingzhuan.*|\+886-2-2621-5656|Last Updated.*|"
    r"Privacy & Security|Information Statement|Personal Information Declaration|:{3})\s*$", re.M)

# Page titles that mean "error page served with a normal 200 status".
SOFT_404 = ("Page not found", "404 Not Found", "File or directory not found", "找不到")

MIN_CHARS_HTML = 100
MIN_CHARS_PDF = 50


def save_scanned_pdf(url: str, data: bytes) -> None:
    #Keep scanned PDFs (no text layer) so they can be OCR'd later
    os.makedirs("data/scanned_pdfs", exist_ok=True)
    name = hashlib.sha256(data).hexdigest()[:16]
    path = f"data/scanned_pdfs/{name}.pdf"
    if not os.path.exists(path):
        with open(path, "wb") as f:
            f.write(data)
        with open("data/skipped_pdfs.txt", "a", encoding="utf-8") as f:
            f.write(f"{url}\t{path}\n")


class CleanPipeline:
    def process_item(self, item, spider):
        # Get the title and tidy its whitespace
        title = " ".join((item.get("title") or "").split())
        if any(s in title for s in SOFT_404):
            raise DropItem(f"soft 404: {item['url']}")

        # Extract the text
        is_pdf = item["type"] == "pdf"
        if is_pdf:
            pdf_bytes = item.pop("body", b"")
            if not pdf_bytes:
                raise DropItem("PDF body missing")
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
            text = "\n".join(p.get_text() for p in doc)
            title = item["url"].rsplit("/", 1)[-1]
        else:
            text = trafilatura.extract(item.pop("html", ""), include_tables=True,
                                       favor_recall=True) or ""

        # Clean first, then check the length of what is left
        text = re.sub(r"[ \t\u3000]+", " ", text)
        text = BOILER.sub("", text)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()

        if len(text) < (MIN_CHARS_PDF if is_pdf else MIN_CHARS_HTML):
            if is_pdf:
                save_scanned_pdf(item["url"], pdf_bytes)
            raise DropItem(f"too short: {item['url']}")

        # Fill in the fields
        item["title"] = title
        item["heading"] = text.split("\n", 1)[0][:80]
        cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
        item["lang"] = "zh" if cjk / len(text) > 0.1 else "en"
        item["text"] = text
        return item

class ChangePipeline:
    def open_spider(self, spider):
        self.db = sqlite3.connect("seen.db")
        self.db.execute("CREATE TABLE IF NOT EXISTS pages (url TEXT PRIMARY KEY, hash TEXT)")
        self.n = 0

    def close_spider(self, spider):
        self.db.commit()
        self.db.close()

    def process_item(self, item, spider):
        # Ignore daily-changing dates so a date change alone doesn't count as an update
        norm = re.sub(r"Last Updated\s*:\s*\S+", "", item["text"])
        h = hashlib.sha256(norm.encode("utf-8")).hexdigest()

        row = self.db.execute("SELECT hash FROM pages WHERE url=?", (item["url"],)).fetchone()
        if row and row[0] == h:
            raise DropItem("unchanged")

        self.db.execute("REPLACE INTO pages VALUES (?, ?)", (item["url"], h))
        self.n += 1
        if self.n % 50 == 0:
            self.db.commit()

        item["hash"] = h
        item["crawled_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        return item