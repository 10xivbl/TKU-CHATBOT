@echo off
del /q data\pages.jsonl seen.db crawl_*.log data\skipped_pdfs.txt 2>nul
rmdir /s /q crawls 2>nul
rmdir /s /q data\scanned_pdfs 2>nul
echo Reset done.