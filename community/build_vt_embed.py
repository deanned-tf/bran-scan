"""Builds Google Sites embed code for the Viral Tasks Community Pulse dashboard.

  python -m community.build_vt_embed [OUT.html]   # default: data/vt_site_embed.html

A full HTML document with today's data/dashboard.json inlined (Sites embeds can't fetch
the data file), light palette only (Sites pages are light). It's a snapshot: re-paste it
into the site to update the numbers. Recommendation ticks only work on the Claude artifact.
"""
import json
import re
import sys

out = sys.argv[1] if len(sys.argv) > 1 else "data/vt_site_embed.html"
data = json.load(open("data/dashboard.json"))
page = open("dashboard/index.html").read()
page = re.sub(r"@media \(prefers-color-scheme: dark\) \{.*?\} \}\n", "", page, flags=re.S)
page = re.sub(r":root\[data-theme=\"dark\"\] \{.*?\}\n", "", page, flags=re.S)
blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
html = ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="robots" content="noindex, nofollow">\n</head>\n<body>\n'
        f'<script id="pulse-data" type="application/json">{blob}</script>\n'
        + page + "\n</body>\n</html>\n")
open(out, "w").write(html)
print(f"Wrote {out} ({len(html):,} bytes)")
