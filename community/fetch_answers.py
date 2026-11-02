"""Free, no AI: fetches the text of team replies to member questions.

Reads $DATA_DIR/labels, finds member questions answered by staff, mods or the
AI support bot, and saves those replies' text to $DATA_DIR/team_answers.jsonl.
"""
import glob
import json
import os

from community.discord_api import Discord

d = os.environ.get("DATA_DIR", "data")
recs = [json.loads(l) for f in sorted(glob.glob(os.path.join(d, "labels", "*.jsonl"))) for l in open(f)]
by = {r["id"]: r for r in recs}
team = {"staff", "mod", "ai_support"}
want = {}
for r in recs:
    a = by.get(r.get("ans") or "")
    if r["kind"] == "member" and r.get("q") and a and a["kind"] in team and r.get("src") != "ticket":
        want[a["id"]] = a["cid"]
dc = Discord(os.environ["DISCORD_BOT_TOKEN"], os.environ["DISCORD_GUILD_ID"])
ok = 0
with open(os.path.join(d, "team_answers.jsonl"), "w") as f:
    for mid, cid in want.items():
        r = dc.get(f"/channels/{cid}/messages/{mid}")
        if r.status_code != 200:
            continue
        m = r.json()
        f.write(json.dumps({"id": mid, "text": m.get("content", "")[:1500]}, ensure_ascii=False) + "\n")
        ok += 1
print(f"Fetched {ok} of {len(want)} team replies")
