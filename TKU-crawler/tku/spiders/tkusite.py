import json
import os
from datetime import datetime, timezone
from urllib.parse import urlparse, urlsplit, urlunsplit

from scrapy import Request
from scrapy.linkextractors import LinkExtractor, IGNORED_EXTENSIONS
from scrapy.spiders import CrawlSpider, Rule


# Allow PDF links while excluding Scrapy's other ignored extensions.
KEEP_PDF = [
    extension for extension in IGNORED_EXTENSIONS
    if extension != "pdf"
]


class TkusiteSpider(CrawlSpider):
    name = "tkusite"

    def __init__(
        self,
        group="all",
        urlfile=None,
        resultfile="data/crawl_results.jsonl",
        *args,
        **kwargs,
    ):
        with open("sources.json", encoding="utf-8") as f:
            cfg = json.load(f)

        approved = cfg["approved_hosts"]
        denied = [
            urlparse("//" + str(host).strip().rstrip("/")).hostname
            for host in cfg.get("denied_hosts", [])
        ]
        denied = [host for host in denied if host]

        reserved = {"approved_hosts", "denied_hosts"}
        groups = (
            [g for g in cfg if g not in reserved]
            if group == "all"
            else [group]
        )
        urls = [url for g in groups for url in cfg.get(g, [])]

        # For retry runs, preserve URL<TAB>depth from retry_urls.txt.
        self.retry_depths = {}
        if urlfile:
            urls = []
            with open(urlfile, encoding="utf-8-sig") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue

                    parts = line.split("\t", 1)
                    url = parts[0].strip()

                    try:
                        depth = max(0, int(parts[1])) if len(parts) > 1 else 0
                    except ValueError:
                        depth = 0

                    if url:
                        urls.append(url)
                        self.retry_depths[url] = depth

        def approved_url(url):
            host = (urlparse(url).hostname or "").lower()
            return any(
                host == domain.lower()
                or host.endswith("." + domain.lower())
                for domain in approved
            )

        self.start_urls = [url for url in urls if approved_url(url)]

        for url in urls:
            if not approved_url(url):
                print(f"SKIPPED (host not approved): {url}")

        self.allowed_domains = approved
        self.resultfile = resultfile

        os.makedirs(os.path.dirname(self.resultfile) or ".", exist_ok=True)
        os.makedirs("data", exist_ok=True)

        self.failed_file = os.path.join("data", "failed_urls.txt")

        self.rules = (
            Rule(
                LinkExtractor(
                    deny_extensions=KEEP_PDF,
                    deny_domains=denied,
                    deny=(
                        r"(?i)gallery",
                        r"(?i)(login|logon|logout|signout|signin)",
                        r"(登入|登出|登錄|登录|注销|退出)",
                    ),
                ),
                callback="parse_item",
                errback="request_error",
                follow=True,
            ),
        )

        super().__init__(*args, **kwargs)

    @staticmethod
    def normalize_url(url):
        """Remove fragments but keep the path and query."""
        parts = urlsplit(url)
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, parts.query, "")
        )

    def _read_failed_urls(self):
        """Load failed URLs, preserving their saved depths."""
        failed = {}

        if not os.path.exists(self.failed_file):
            return failed

        with open(self.failed_file, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue

                parts = line.split("\t", 1)
                url = self.normalize_url(parts[0].strip())

                try:
                    depth = max(0, int(parts[1])) if len(parts) > 1 else 0
                except ValueError:
                    depth = 0

                if url:
                    failed[url] = depth

        return failed

    def _write_failed_urls(self, failed):
        """Write unique failed URLs with their recorded depths."""
        with open(self.failed_file, "w", encoding="utf-8") as f:
            for url in sorted(failed):
                f.write(f"{url}\n")
                
    def _record_failure(self, url, depth):
        """Add or update one failed URL """
        url = self.normalize_url(url)
        failed = self._read_failed_urls()
        failed[url] = 0
        self._write_failed_urls(failed)

    def _clear_failure(self, url):
        """Remove a URL from failed_urls.txt after a successful response."""
        url = self.normalize_url(url)
        failed = self._read_failed_urls()

        if url in failed:
            del failed[url]
            self._write_failed_urls(failed)

    def _write_result(self, url, status, reason=""):
        record = {
            "url": url,
            "status": status,
            "reason": str(reason)[:500],
            "time": datetime.now(timezone.utc).isoformat(),
        }

        with open(self.resultfile, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    # Scrapy 2.13+ uses start(); retain compatibility with older versions.
    async def start(self):
        for url in self.start_urls:
            depth = self.retry_depths.get(url, 0)
            yield Request(
                url,
                callback=self._parse,
                errback=self.request_error,
                dont_filter=True,
                meta={"depth": depth},
            )

    def start_requests(self):
        for url in self.start_urls:
            depth = self.retry_depths.get(url, 0)
            yield Request(
                url,
                callback=self._parse,
                errback=self.request_error,
                dont_filter=True,
                meta={"depth": depth},
            )

    def request_error(self, failure):
        request = failure.request
        depth = request.meta.get("depth", 0)

        self.logger.warning("ERRBACK EXECUTED: %s", request.url)
        self.logger.warning(
            "FAILED FILE PATH: %s",
            os.path.abspath(self.failed_file),
        )

        self._record_failure(request.url, depth)
        self._write_result(request.url, "failed", failure.value)

        self.logger.warning(
            "Final request failure at depth %s: %s (%s)",
            depth,
            request.url,
            failure.value,
        )

    def parse_start_url(self, response):
        return self.parse_item(response)

    def parse_item(self, response):
        # Successful response: remove any earlier failure entry.
        self._clear_failure(response.url)
        self._write_result(response.url, "success")

        content_type = response.headers.get(
            "Content-Type", b""
        ).decode("utf-8", errors="ignore").lower()

        base = {
            "url": response.url,
            "site": urlparse(response.url).hostname or "",
            "depth": response.meta.get("depth", 0),
        }

        if "pdf" in content_type or response.url.lower().endswith(".pdf"):
            yield {
                **base,
                "type": "pdf",
                "body": response.body,
            }
        elif "html" in content_type:
            yield {
                **base,
                "type": "html",
                "html": response.text,
                "title": response.css("title::text").get(),
            }