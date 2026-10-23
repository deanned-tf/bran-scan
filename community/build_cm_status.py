"""Builds the ClipMarket server-status page from $DATA_DIR/server_stats.json.

  python -m community.build_cm_status OUT.html          # page body (for an artifact)
  python -m community.build_cm_status OUT.html --full   # full HTML document (for Google Sites embed code)
"""
import json
import os
import sys

d = os.environ.get("DATA_DIR", "data/clipmarket")
stats = json.load(open(os.path.join(d, "server_stats.json")))
page = open("dashboard/clipmarket_status.html").read()
page = page.replace("__STATS__", json.dumps(stats, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/"))
if "--full" in sys.argv:
    # Google Sites pages are light, so the embed keeps the light palette only.
    import re
    page = re.sub(r"@media \(prefers-color-scheme: dark\) \{.*?\} \}\n", "", page, flags=re.S)
    page = re.sub(r":root\[data-theme=\"dark\"\] \{.*?\}\n", "", page, flags=re.S)
    page = re.sub(r"\n[ \t]+", "\n", page)   # compact: the code gets pasted into a text box
    page = ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n</head>\n<body>\n'
            + page + "\n</body>\n</html>\n")
open(sys.argv[1], "w").write(page)
print(f"Wrote {sys.argv[1]} ({len(page):,} bytes)")
