"""Builds the ClipMarket clipper-concerns page from $DATA_DIR/concerns_report.json.

  python -m community.build_concerns OUT.html          # page body (for an artifact or preview)
  python -m community.build_concerns OUT.html --full   # full HTML document (for Google Sites embed code)
"""
import json
import os
import re
import sys

d = os.environ.get("DATA_DIR", "data/clipmarket")
report = json.load(open(os.path.join(d, "concerns_report.json")))
page = open("dashboard/clipmarket_concerns.html").read()
page = page.replace("__DATA__", json.dumps(report, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"))
if "--full" in sys.argv:
    # Google Sites pages are light, so the embed keeps the light palette only.
    page = re.sub(r"@media \(prefers-color-scheme: dark\) \{.*?\} \}\n", "", page, flags=re.S)
    page = re.sub(r":root\[data-theme=\"dark\"\] \{.*?\}\n", "", page, flags=re.S)
    page = re.sub(r"\n[ \t]+", "\n", page)   # compact: the code gets pasted into a text box
    page = ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n</head>\n<body>\n'
            + page + "\n</body>\n</html>\n")
open(sys.argv[1], "w").write(page)
print(f"Wrote {sys.argv[1]} ({len(page):,} bytes)")
