"""Builds the Viral Tasks Community Pulse embed code for the Google Site.

  python -m community.build_vt_embed data/vt_site_embed.html

Takes dashboard/index.html (which normally fetches ./dashboard.json), inlines
data/dashboard.json so the page works inside a Google Sites embed, and adds a
"Safety this week" panel from data/server_stats.json (health.safety, refreshed
by the weekly "Viral Tasks server status" job).
"""
import json
import re
import sys
from datetime import datetime, timezone, timedelta

from community.build_site import HEAD

MANILA = timezone(timedelta(hours=8))
FETCH_RE = re.compile(
    r'fetch\("\./dashboard\.json"[^)]*\)\s*\.then\(\s*r\s*=>\s*\{[^}]*\}\s*\)', re.S)
CONTENT_RE = re.compile(r'(<div id="content">.*?</div>)', re.S)

SAFETY_CSS = """<style>
#safety .kpis { display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:12px; margin:12px 0 4px; }
#safety .kpi { background:var(--soft); border-radius:12px; padding:12px 14px; }
#safety .kpi b { display:block; font-family:var(--display); font-size:28px; line-height:1.1; color:var(--ink); }
#safety .kpi span { color:var(--ink-2); font-size:13px; }
#safety .kpi.bad b { color:var(--rise); }
#safety h3 { font-size:14px; margin:16px 0 6px; color:var(--ink-2); }
#safety ul { list-style:none; margin:0; padding:0; }
#safety li { padding:8px 0; border-top:1px solid var(--line); font-size:14px; }
#safety li .meta { display:block; color:var(--ink-3); font-size:12.5px; margin-top:2px; }
#safety .pill { display:inline-block; border-radius:999px; padding:1px 8px; font-size:12px; margin-right:6px; background:var(--soft); }
#safety .pill.bad { background:#FBE6DC; color:var(--rise); }
#safety .pill.ok { background:#DDF0E7; color:var(--good); }
#safety .pill.warn { background:#FBEBD6; color:var(--warn); }
#safety a { color:var(--accent); }
</style>
"""

SAFETY_JS = r"""<script>
(function () {
  var S = JSON.parse(document.getElementById("vt-safety").textContent);
  var el = document.getElementById("safety");
  if (!S || !S.safety) { el.remove(); return; }
  var F = S.safety, esc = function (s) { return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) { return {"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;"}[c]; }); };
  var a = function (url, text) { return /^https:\/\//.test(url || "") ? '<a href="' + esc(url) + '" target="_blank" rel="noopener">' + esc(text) + '</a>' : esc(text); };
  var reports = F.reports_list || [], flags = F.list || [];
  var reasons = Object.entries(F.by_reason_7d || {}).sort(function (x, y) { return y[1] - x[1]; })
    .map(function (r) { return esc(r[0]) + " " + r[1]; }).join(" · ");
  var weekly = (F.weekly || []).slice().reverse().join(", ");
  var rep = reports.slice(0, 10).map(function (r) {
    var st = r.status === "team replied" ? ["ok", "Team replied"] : r.status === "no reply" ? ["bad", "No reply"] : ["warn", "Only a member replied"];
    return '<li>' + a(r.link, r.q || "Report") + '<span class="meta"><span class="pill ' + st[0] + '">' + st[1] + '</span>#' + esc(r.channel) + (r.when ? " · " + esc(String(r.when).slice(0, 10)) : "") + '</span></li>';
  }).join("") || '<li>No members asked the mods to step in this week.</li>';
  var fl = flags.slice(0, 10).map(function (r) {
    return '<li>' + a(r.link, r.excerpt || "(no text)") + '<span class="meta">' + (r.reasons || []).map(function (x) { return '<span class="pill bad">' + esc(x) + '</span>'; }).join("") + esc(r.author || "") + ' in #' + esc(r.channel) + (r.when ? " · " + esc(String(r.when).slice(0, 10)) : "") + '</span></li>';
  }).join("") || '<li>Nothing flagged in the last 7 days.</li>';
  el.innerHTML =
    '<div class="panel-head"><span class="eyebrow">Safety · updated weekly</span><h2>Is the server safe?</h2></div>' +
    '<p class="muted">Server snapshot ' + esc(S.as_of) + '. Spam and scam signals are rule-based, on messages still visible.</p>' +
    '<div class="kpis">' +
      '<div class="kpi' + (F.flags_7d ? " bad" : "") + '"><b>' + (F.flags_7d || 0) + '</b><span>spam or scam signals, last 7 days</span></div>' +
      '<div class="kpi"><b>' + (F.reports_7d || 0) + '</b><span>member reports to mods, last 7 days</span></div>' +
      '<div class="kpi' + (F.reports_no_team_reply ? " bad" : "") + '"><b>' + (F.reports_no_team_reply || 0) + '</b><span>reports with no team reply</span></div>' +
    '</div>' +
    (weekly ? '<p class="muted">Signals per week, oldest first: ' + esc(weekly) + (reasons ? '. This week by reason: ' + reasons : '') + '.</p>' : '') +
    '<h3>Member reports to mods</h3><ul>' + rep + '</ul>' +
    '<h3>Flagged messages</h3><ul>' + fl + '</ul>';
})();
</script>
"""


def _inline_json(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def main(out):
    page = open("dashboard/index.html", encoding="utf-8").read()
    dash = json.load(open("data/dashboard.json", encoding="utf-8"))

    page, n = FETCH_RE.subn(
        'Promise.resolve(JSON.parse(document.getElementById("vt-data").textContent))', page)
    if n != 1:
        sys.exit("build_vt_embed: couldn't find the dashboard.json fetch in dashboard/index.html")

    safety = None
    try:
        stats = json.load(open("data/server_stats.json", encoding="utf-8"))
        gen = datetime.fromisoformat(stats["generated_at"]).astimezone(MANILA)
        safety = {"as_of": gen.strftime("%b %-d, %Y"), "safety": stats["health"]["safety"]}
    except (OSError, KeyError, ValueError) as e:
        print(f"build_vt_embed: no Safety panel ({e})")

    if safety:
        page, n = CONTENT_RE.subn(r'\1\n  <section class="panel" id="safety"></section>', page, count=1)
        if n != 1:
            sys.exit("build_vt_embed: couldn't find the content block in dashboard/index.html")
        page += SAFETY_CSS + f'<script id="vt-safety" type="application/json">{_inline_json(safety)}</script>\n' + SAFETY_JS

    doc = (HEAD + "</head>\n<body>\n"
           + f'<script id="vt-data" type="application/json">{_inline_json(dash)}</script>\n'
           + page + "\n</body>\n</html>\n")
    with open(out, "w", encoding="utf-8") as f:
        f.write(doc)
    print(f"Wrote {out} ({len(doc.encode('utf-8')):,} bytes); data through {dash.get('data_through')}"
          + (f"; safety as of {safety['as_of']}" if safety else "; no safety panel"))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/vt_site_embed.html")
