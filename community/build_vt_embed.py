"""Builds the Viral Tasks Community Pulse page as one self-contained HTML document,
with data/dashboard.json baked in, for the Google Site's Insert > Embed > Embed code box.

  python -m community.build_vt_embed data/vt_site_embed.html
"""
import json
import re
import sys

FETCH = re.compile(r'fetch\("\./dashboard\.json".*?\.catch\(.*?\);\n', re.S)


def main(out):
    page = open("dashboard/index.html").read()
    data = json.load(open("data/dashboard.json"))
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    page, n = FETCH.subn(
        'try { D = JSON.parse(document.getElementById("vt-data").textContent); '
        'if (!D.windows[range]) range = "30d"; render(); }\n'
        '  catch (e) { document.getElementById("content").innerHTML = '
        '`<p class="state">The community data couldn\'t be read.</p>`; }\n', page)
    if n != 1:
        sys.exit("build_vt_embed: couldn't find the dashboard.json fetch in dashboard/index.html")
    # Google Sites pages are light, so the embed keeps the light palette only.
    page = re.sub(r"@media \(prefers-color-scheme: dark\) \{.*?\} \}\n", "", page, flags=re.S)
    page = re.sub(r":root\[data-theme=\"dark\"\] \{.*?\}\n", "", page, flags=re.S)
    page = re.sub(r"\n[ \t]+", "\n", page)   # compact: the code gets pasted into a text box
    page = ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            '<meta name="robots" content="noindex, nofollow">\n</head>\n<body>\n'
            f'<script id="vt-data" type="application/json">{blob}</script>\n'
            + page + "\n</body>\n</html>\n")
    open(out, "w").write(page)
    print(f"Wrote {out} ({len(page):,} bytes, data through {data.get('data_through')})")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/vt_site_embed.html")
