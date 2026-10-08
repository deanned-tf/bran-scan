"""Builds the static site folder for Cloudflare Pages.

  python -m community.build_site            # real dashboard + data
  python -m community.build_site placeholder  # a page with no data (for first setup)
"""
import os
import shutil
import sys

HEAD = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex, nofollow">
"""


def main(placeholder=False):
    shutil.rmtree("site", ignore_errors=True)
    os.makedirs("site")
    if placeholder:
        page = ("<title>Community Pulse</title><style>body{font:16px system-ui;margin:0;padding:48px 20px;"
                "background:#F3F4F7;color:#14161C}</style><p>Community Pulse is being set up.</p>")
    else:
        with open("dashboard/index.html") as f:
            page = f.read()
        shutil.copy("data/dashboard.json", "site/dashboard.json")
    with open("site/index.html", "w") as f:
        f.write(HEAD + "</head>\n<body>\n" + page + "\n</body>\n</html>\n")
    # Keep the data file from being cached anywhere along the way.
    with open("site/_headers", "w") as f:
        f.write("/*\n  Cache-Control: no-store\n  X-Robots-Tag: noindex\n")


if __name__ == "__main__":
    main(len(sys.argv) > 1 and sys.argv[1] == "placeholder")
