
#!/usr/bin/env python3
"""
Merge TKU JSONL crawls and prepare one RAG-ready dataset.

Usage:
    python clean.py

Optional:
    python clean.py --input pages.jsonl --input pages2.jsonl
    python clean.py --min-chars 300 --large-chars 50000

All generated files are saved in ./report/
"""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit


# ==========================================
# Configuration
# ==========================================

BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "report"
DEFAULT_OUTPUT = REPORT_DIR / "pages_rag_ready.jsonl"


# Exclude each listed domain and all subdomains.
EXCLUDED_DOMAINS = {
    "sso.tku.edu.tw",
    "webmail.tku.edu.tw",
    "eportfolio.tku.edu.tw",
    "iclass.tku.edu.tw",
    "teacher.tku.edu.tw",
    "etds.lib.tku.edu.tw",
    "exam.lib.tku.edu.tw",
    "tkutimes.tku.edu.tw",
    "tkunetnews.tku.edu.tw",
    "outnews.tku.edu.tw",
    "photo.tku.edu.tw",
    "archive.url.tku.edu.tw",
    "tkupress.tku.edu.tw",
    "info.lib.tku.edu.tw",
    "recom.lib.tku.edu.tw",
    "tkuir.lib.tku.edu.tw",
    "finearts.tku.edu.tw",
    "clc.tku.edu.tw",
    "icalendar.az.tku.edu.tw",
    "proxylog.tku.edu.tw",
    "app.tku.edu.tw",
    "wifi.tku.edu.tw",
    "mail.tku.edu.tw",
    "ftp.tku.edu.tw",
    "esquery.tku.edu.tw",
    "vdwebapi.tku.edu.tw",
    "ckaws0a.web.tku.edu.tw",
    "web2.ais.tku.edu.tw",
    "cgrc2023.tku.edu.tw",
    "iwes2014.ce.tku.edu.tw",
    "iwes2024.gms.tku.edu.tw",
}


# ==========================================
# Journal removal rules
# ==========================================

JOURNAL_SITES = {
    "journals.math.tku.edu.tw",
    "jase.tku.edu.tw",
}

ACADEMIC_RECORD_SITE = "acad.enroll.tku.edu.tw"

JOURNAL_NAMES = re.compile(
    r"淡江外語論叢|淡江理工學刊|淡江史學|"
    r"Tamkang Journal of Mathematics|"
    r"Tamkang Journal of|TAMKANG JOURNAL OF",
    re.I,
)

ISSUE_MARKERS = re.compile(
    r"\bno\.?\s*\d+|"
    r"\bvol(?:ume)?\.?\s*\d+|"
    r"第\s*\d+\s*期",
    re.I,
)

ARTICLE_URL = re.compile(
    r"/article/(?:view|download)/",
    re.I,
)


# Generated files that should not be read as raw input.
GENERATED_SUFFIXES = (
    "_rag_ready.jsonl",
    "_no_journals.jsonl",
    "_merged.jsonl",
    "_low_information.csv",
    "_exact_duplicates.csv",
    "_large_records.csv",
    "_removed_journals.csv",
)


# ==========================================
# URL Processing
# ==========================================

def normalize_url(url):
    """
    Remove URL fragments while preserving
    scheme, hostname, path and query.
    """

    parts = urlsplit(str(url).strip())

    return urlunsplit((
        parts.scheme,
        parts.netloc,
        parts.path,
        parts.query,
        ""
    ))


def normalize_text(text):
    """
    Normalize whitespace for exact-text comparison.
    """

    return re.sub(r"\s+", " ", text or "").strip()


def host_from_url(url):
    return (urlsplit(str(url)).hostname or "").lower()


def is_excluded_domain(url):
    """
    Exclude listed domains and their subdomains.
    """

    host = host_from_url(url)

    return any(
        host == domain or host.endswith("." + domain)
        for domain in EXCLUDED_DOMAINS
    )


# ==========================================
# Journal Detection
# ==========================================

def journal_removal_reason(record):

    site = str(record.get("site", "")).lower()
    url = str(record.get("url", ""))
    kind = str(record.get("type", "")).lower()
    title = str(record.get("title", ""))

    text = record.get("text", "")
    text = text if isinstance(text, str) else ""

    decoded = unquote(
        " ".join((title, url, text[:12000]))
    )

    # Dedicated academic journal websites.
    if site in JOURNAL_SITES:
        return "dedicated academic journal website"

    # Individual academic publication records.
    if (
        site == ACADEMIC_RECORD_SITE
        and "index_detail.aspx" in url.lower()
    ):
        return "individual academic publication record"

    # Journal article pages or downloads.
    if (
        ARTICLE_URL.search(url)
        and (
            "journal" in site
            or "journal" in url.lower()
        )
    ):
        return "journal article page or download"

    # PDFs explicitly identifying a journal and issue/volume.
    if (
        kind == "pdf"
        and JOURNAL_NAMES.search(decoded)
        and ISSUE_MARKERS.search(decoded)
    ):
        return "PDF explicitly identifies a journal and volume/issue"

    return ""


# ==========================================
# CSV Report Writer
# ==========================================

def write_csv(path, rows, fields):

    with path.open(
        "w",
        encoding="utf-8-sig",
        newline=""
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=fields,
            extrasaction="ignore"
        )

        writer.writeheader()
        writer.writerows(rows)


# ==========================================
# Find Raw Input Files
# ==========================================

def discover_inputs(output_path):

    paths = sorted(BASE_DIR.glob("pages*.jsonl"))

    output_resolved = output_path.resolve()

    selected = []

    for p in paths:

        if p.resolve() == output_resolved:
            continue

        if any(
            p.name.endswith(suffix)
            for suffix in GENERATED_SUFFIXES
        ):
            continue

        # Avoid reading known merged/cleaned derivatives.
        if p.name in {
            "pages_merged.jsonl",
            "pages_merged_cleaned.jsonl"
        }:
            continue

        selected.append(p)

    return selected


# ==========================================
# Main Function
# ==========================================

def main():

    parser = argparse.ArgumentParser(
        description=(
            "Merge TKU crawls, clean records, "
            "and remove journal content for RAG."
        )
    )

    parser.add_argument(
        "--input",
        action="append",
        dest="inputs",
        help=(
            "Input JSONL file. Repeat this option "
            "for multiple files."
        )
    )

    parser.add_argument(
        "--min-chars",
        type=int,
        default=300
    )

    parser.add_argument(
        "--large-chars",
        type=int,
        default=50000
    )

    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT)
    )

    args = parser.parse_args()

    if args.min_chars < 0 or args.large_chars < 1:
        raise SystemExit(
            "--min-chars must be >= 0 and "
            "--large-chars must be >= 1."
        )

    output = Path(args.output).resolve()

    # All reports are saved beside the output file.
    low_csv = output.with_name(
        "pages_low_information.csv"
    )

    url_dup_csv = output.with_name(
        "pages_duplicate_urls.csv"
    )

    text_dup_csv = output.with_name(
        "pages_exact_duplicates.csv"
    )

    excluded_csv = output.with_name(
        "pages_excluded_domains.csv"
    )

    journal_csv = output.with_name(
        "pages_removed_journals.csv"
    )

    large_csv = output.with_name(
        "pages_large_records.csv"
    )

    error_report = output.with_name(
        "pages_processing_errors.txt"
    )

    summary_file = output.with_name(
        "pages_rag_summary.txt"
    )

    # Get input files.
    if args.inputs:

        input_paths = [
            Path(p).resolve()
            for p in args.inputs
        ]

    else:

        input_paths = discover_inputs(output)

    input_paths = [
        p for p in input_paths
        if p != output
    ]

    missing = [
        p for p in input_paths
        if not p.is_file()
    ]

    if missing:

        raise SystemExit(
            "Input file(s) not found:\n"
            + "\n".join(map(str, missing))
        )

    if not input_paths:

        raise SystemExit(
            "No input files found. Put raw pages*.jsonl "
            "files beside this script, or pass --input."
        )

    # ======================================
    # Initialize counters and reports
    # ======================================

    seen_urls = set()
    seen_text = {}

    counts = Counter()

    low_rows = []
    url_dup_rows = []
    text_dup_rows = []
    excluded_rows = []
    journal_rows = []
    large_rows = []
    errors = []

    # Automatically create report directory.
    output.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    # ======================================
    # Process JSONL files
    # ======================================

    with output.open("w", encoding="utf-8") as out:

        for path in input_paths:

            print(f"Reading: {path.name}")

            with path.open(
                "r",
                encoding="utf-8-sig"
            ) as src:

                for line_no, line in enumerate(src, 1):

                    if not line.strip():
                        continue

                    counts["input_lines"] += 1

                    # Parse JSON.
                    try:

                        record = json.loads(line)

                    except json.JSONDecodeError as exc:

                        counts["malformed"] += 1

                        errors.append(
                            f"{path}:{line_no}: "
                            f"JSON error: {exc.msg}"
                        )

                        continue

                    if not isinstance(record, dict):

                        counts["malformed"] += 1

                        errors.append(
                            f"{path}:{line_no}: "
                            "JSON record is not an object"
                        )

                        continue

                    counts["valid_objects"] += 1

                    # Check URL.
                    url = record.get("url")

                    if not url:

                        counts["missing_url"] += 1

                        errors.append(
                            f"{path}:{line_no}: "
                            "missing URL field"
                        )

                        continue

                    # Exclude domains.
                    if is_excluded_domain(url):

                        counts["excluded_domains"] += 1

                        excluded_rows.append({
                            "source_file": path.name,
                            "line": line_no,
                            "site": record.get("site", ""),
                            "title": record.get("title", ""),
                            "url": url,
                            "reason": "excluded domain or subdomain",
                        })

                        continue

                    # Deduplicate URLs.
                    normalized_url = normalize_url(url)

                    if normalized_url in seen_urls:

                        counts["duplicate_urls"] += 1

                        url_dup_rows.append({
                            "source_file": path.name,
                            "line": line_no,
                            "title": record.get("title", ""),
                            "url": url,
                            "normalized_url": normalized_url,
                        })

                        continue

                    seen_urls.add(normalized_url)

                    # Get text and metadata.
                    text = record.get("text")

                    text = (
                        text if isinstance(text, str)
                        else ""
                    )

                    char_count = len(text)

                    kind = record.get("type", "")
                    site = record.get("site", "")
                    title = record.get("title", "")

                    # Flag large records, but keep them.
                    if char_count >= args.large_chars:

                        counts["large_flagged"] += 1

                        large_rows.append({
                            "source_file": path.name,
                            "line": line_no,
                            "chars": char_count,
                            "type": kind,
                            "site": site,
                            "title": title,
                            "url": url,
                            "text_preview": re.sub(
                                r"\s+", " ", text
                            )[:500],
                        })

                    # Remove low-information records.
                    if char_count < args.min_chars:

                        counts["low_information"] += 1

                        low_rows.append({
                            "source_file": path.name,
                            "line": line_no,
                            "chars": char_count,
                            "type": kind,
                            "site": site,
                            "title": title,
                            "url": url,
                            "text_preview": re.sub(
                                r"\s+", " ", text
                            )[:500],
                        })

                        continue

                    # Exact text deduplication.
                    normalized_text = normalize_text(text)

                    digest = hashlib.sha256(
                        normalized_text.encode("utf-8")
                    ).hexdigest()

                    if digest in seen_text:

                        counts["duplicate_text"] += 1

                        first = seen_text[digest]

                        text_dup_rows.append({
                            "source_file": path.name,
                            "line": line_no,
                            "first_source_file": first["source_file"],
                            "first_line": first["line"],
                            "chars": char_count,
                            "site": site,
                            "title": title,
                            "url": url,
                            "first_url": first["url"],
                            "text_preview": normalized_text[:500],
                        })

                        continue

                    seen_text[digest] = {
                        "source_file": path.name,
                        "line": line_no,
                        "url": url
                    }

                    # Remove journal/article content.
                    reason = journal_removal_reason(record)

                    if reason:

                        counts["journals_articles"] += 1

                        journal_rows.append({
                            "source_file": path.name,
                            "line": line_no,
                            "reason": reason,
                            "type": kind,
                            "site": site,
                            "title": title,
                            "url": url,
                            "text_preview": re.sub(
                                r"\s+", " ", text
                            )[:500],
                        })

                        continue

                    # Write final RAG-ready record.
                    out.write(
                        json.dumps(
                            record,
                            ensure_ascii=False
                        ) + "\n"
                    )

                    counts["rag_ready"] += 1

    # ======================================
    # Write CSV reports
    # ======================================

    write_csv(
        low_csv,
        low_rows,
        [
            "source_file", "line", "chars",
            "type", "site", "title", "url",
            "text_preview"
        ]
    )

    write_csv(
        url_dup_csv,
        url_dup_rows,
        [
            "source_file", "line", "title",
            "url", "normalized_url"
        ]
    )

    write_csv(
        text_dup_csv,
        text_dup_rows,
        [
            "source_file", "line",
            "first_source_file", "first_line",
            "chars", "site", "title",
            "url", "first_url", "text_preview"
        ]
    )

    write_csv(
        excluded_csv,
        excluded_rows,
        [
            "source_file", "line", "site",
            "title", "url", "reason"
        ]
    )

    write_csv(
        journal_csv,
        journal_rows,
        [
            "source_file", "line", "reason",
            "type", "site", "title", "url",
            "text_preview"
        ]
    )

    write_csv(
        large_csv,
        sorted(
            large_rows,
            key=lambda x: x["chars"],
            reverse=True
        ),
        [
            "source_file", "line", "chars",
            "type", "site", "title", "url",
            "text_preview"
        ]
    )

    # Error report.
    error_report.write_text(
        "\n".join(errors)
        + (
            "\n" if errors
            else "No malformed records or missing URLs.\n"
        ),
        encoding="utf-8"
    )

    # ======================================
    # Summary
    # ======================================

    summary = [
        "TKU RAG dataset preparation summary",
        "===================================",
        "Input files: " + ", ".join(
            p.name for p in input_paths
        ),
        f"Input non-empty lines: {counts['input_lines']}",
        f"Valid JSON objects: {counts['valid_objects']}",
        f"Malformed records skipped: {counts['malformed']}",
        f"Missing URL records skipped: {counts['missing_url']}",
        f"Excluded-domain records: {counts['excluded_domains']}",
        f"Duplicate URLs removed: {counts['duplicate_urls']}",
        f"Low-information records (< {args.min_chars} chars): {counts['low_information']}",
        f"Exact text duplicates removed: {counts['duplicate_text']}",
        f"Journal/article records removed: {counts['journals_articles']}",
        f"Large records flagged (>= {args.large_chars} chars, retained): {counts['large_flagged']}",
        f"Final RAG-ready records: {counts['rag_ready']}",
        "",
        "Processing order:",
        "domain exclusion -> URL deduplication -> short-text removal",
        "-> exact-text deduplication -> journal/article removal.",
        "",
        "Large records are retained. Split them into semantic chunks before embedding.",
        "All input files remain unchanged.",
        "Review the CSV audit reports before deleting anything.",
        "",
        "Output: " + str(output),
        "Error report: " + str(error_report),
    ]

    summary_file.write_text(
        "\n".join(summary) + "\n",
        encoding="utf-8"
    )

    print("\n" + "\n".join(summary))

    print("\nCreated reports:")

    for p in (
        low_csv,
        url_dup_csv,
        text_dup_csv,
        excluded_csv,
        journal_csv,
        large_csv,
        error_report,
        summary_file
    ):

        print(f"  {p.name}")


# ==========================================
# Run Script
# ==========================================

if __name__ == "__main__":
    main()
