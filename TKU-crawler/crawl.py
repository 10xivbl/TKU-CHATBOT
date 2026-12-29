"""Usage: python crawl.py <mode> [group]

Modes:
  test        crawl up to 50 pages
  full        run a fresh crawl to completion
  resume      continue a resumable crawl
  resume-new  reset and start a fresh resumable crawl
  retry       retry URLs currently listed in data/failed_urls.txt

Groups: all (default), P0, P1, daily, weekly, monthly

Examples:
  python crawl.py test P0
  python crawl.py resume P0
  python crawl.py resume P1
  python crawl.py resume-new P0
  python crawl.py resume R
"""

import os
import shutil
import subprocess
import sys

# Always run from the directory containing this script.
os.chdir(os.path.dirname(os.path.abspath(__file__)))

mode = sys.argv[1] if len(sys.argv) > 1 else ""
group = sys.argv[2] if len(sys.argv) > 2 else "all"

os.makedirs("data", exist_ok=True)

VALID_MODES = {
    "test",
    "full",
    "resume",
    "resume-new",
    "retry",
}

if mode not in VALID_MODES:
    print(__doc__)
    raise SystemExit(1)

if mode == "retry":
    # Build retry_urls.txt from the current failed URL list.
    subprocess.run(
        [sys.executable, "retry.py"],
        check=True,
    )

    if (
        not os.path.exists("retry_urls.txt")
        or os.path.getsize("retry_urls.txt") == 0
    ):
        print("No failed URLs to retry.")
        raise SystemExit(0)

    resultfile = "data/crawl_results_retry.jsonl"
    log = "crawl_retry.log"

    # This result file is only for the current retry batch.
    if os.path.exists(resultfile):
        os.remove(resultfile)

    cmd = [
        sys.executable, "-m", "scrapy", "crawl", "tkusite",
        "-a", "urlfile=retry_urls.txt",
        "-a", f"resultfile={resultfile}",
        "-s", "DEPTH_LIMIT=2",
        "-s", "CLOSESPIDER_PAGECOUNT=0",
        "-s", f"LOG_FILE={log}",
    ]

else:
    log = f"crawl_{group}.log"
    resultfile = f"data/crawl_results_{group}.jsonl"
    jobdir = os.path.join("crawls", group)

    if mode == "resume-new":
        # Start a new resumable crawl for this group.
        shutil.rmtree(jobdir, ignore_errors=True)

        if os.path.exists(resultfile):
            os.remove(resultfile)

    elif mode in {"test", "full"}:
        # Fresh non-resumable runs start with an empty result file.
        if os.path.exists(resultfile):
            os.remove(resultfile)

    # Do not override DEPTH_LIMIT, RETRY_TIMES, or DOWNLOAD_TIMEOUT.
    # Scrapy reads those settings from settings.py.
    cmd = [
        sys.executable,
        "-m",
        "scrapy",
        "crawl",
        "tkusite",
        "-a",
        f"group={group}",
        "-a",
        f"resultfile={resultfile}",
    ]

    if mode == "test":
        # Override the page count only for test mode.
        cmd += [
            "-s",
            "CLOSESPIDER_PAGECOUNT=50",
        ]

    elif mode == "full":
        cmd += [
            "-s",
            "CLOSESPIDER_PAGECOUNT=0",
        ]

    else:
        # Resumable crawl.
        cmd += [
            "-s",
            "CLOSESPIDER_PAGECOUNT=0",
            "-s",
            f"JOBDIR={jobdir}",
        ]

    cmd += [
        "-s",
        f"LOG_FILE={log}",
    ]

print(f"Mode: {mode}; group: {group}; log: {log}")
print(f"Watch log: Get-Content {log} -Tail 3 -Wait")

proc = subprocess.Popen(cmd)

while True:
    try:
        proc.wait()
        break
    except KeyboardInterrupt:
        print(
            "Stopping cleanly; wait and do not press Ctrl+C again..."
        )

print(f"Finished with exit code {proc.returncode}.")

# Update the failed URL list based on the crawl results.
if os.path.exists(resultfile):
    subprocess.run(
        [
            sys.executable,
            "retry.py",
            "--update",
            resultfile,
        ],
        check=False,
    )

print(
    f'Summary: Select-String '
    f'"item_scraped_count|finish_reason" {log}'
)

raise SystemExit(proc.returncode or 0)