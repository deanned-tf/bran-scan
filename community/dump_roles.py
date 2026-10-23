"""Free, no AI: lists the server's roles and who holds the small ones.

Used to work out which roles are staff or moderators on a new server.
Writes $DATA_DIR/roles.json.
"""
import json
import os
from collections import defaultdict

from community.discord_api import Discord

dc = Discord(os.environ["DISCORD_BOT_TOKEN"], os.environ["DISCORD_GUILD_ID"])
roles = {r["id"]: r for r in dc.get(f"/guilds/{dc.guild_id}/roles").json()}
holders, members_ok, after = defaultdict(list), True, "0"
while True:
    r = dc.get(f"/guilds/{dc.guild_id}/members", {"limit": 1000, "after": after})
    if r.status_code == 403:
        members_ok = False
        break
    batch = r.json()
    for m in batch:
        for rid in m.get("roles", []):
            holders[rid].append({"id": m["user"]["id"], "username": m["user"].get("username", "")})
    if len(batch) < 1000:
        break
    after = batch[-1]["user"]["id"]

out = {"members_readable": members_ok, "roles": []}
for rid, ro in sorted(roles.items(), key=lambda kv: -kv[1]["position"]):
    h = holders.get(rid, [])
    out["roles"].append({"name": ro["name"], "members": len(h),
                         "admin_like": bool(int(ro["permissions"]) & (0x8 | 0x2000 | 0x10000000)),
                         "holders": h if len(h) <= 60 else []})
d = os.environ.get("DATA_DIR", "data")
os.makedirs(d, exist_ok=True)
with open(os.path.join(d, "roles.json"), "w") as f:
    json.dump(out, f, indent=1, ensure_ascii=False)
print(f"{len(out['roles'])} roles, member list readable: {members_ok}")
