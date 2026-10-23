"""Free, no AI: an overall status snapshot of a Discord server.

Counts members and recent joins, and ranks the most active members and team
(staff and moderators/reviewers) by messages over the last 30 and 14 days.
Writes $DATA_DIR/server_stats.json.
"""
import json
import os
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from community.discord_api import Discord, author_kind
from community.run import fetch
from community import health

MANILA = timezone(timedelta(hours=8))
WINDOW_DAYS = 30
SHORT_DAYS = 14
TOP_N = 15


def display(user, nick=None):
    return nick or user.get("global_name") or user.get("username") or "unknown"


def main():
    dc = Discord(os.environ["DISCORD_BOT_TOKEN"], os.environ["DISCORD_GUILD_ID"])
    now = datetime.now(timezone.utc)

    guild = dc.get(f"/guilds/{dc.guild_id}", {"with_counts": "true"}).json()

    # Members: total, bots, join dates
    members, after = [], "0"
    while True:
        r = dc.get(f"/guilds/{dc.guild_id}/members", {"limit": 1000, "after": after})
        r.raise_for_status()
        batch = r.json()
        members += batch
        if len(batch) < 1000:
            break
        after = batch[-1]["user"]["id"]
    humans = [m for m in members if not m["user"].get("bot")]
    roles, members_ok, staff_names = dc.role_map()
    nick = {m["user"]["id"]: display(m["user"], m.get("nick")) for m in members}

    def joined(m):
        return datetime.fromisoformat(m["joined_at"].replace("Z", "+00:00"))

    day = lambda d: d.astimezone(MANILA).date().isoformat()
    cutoff_short = now - timedelta(days=SHORT_DAYS)
    new_short = [m for m in humans if joined(m) >= cutoff_short]
    new_prev = [m for m in humans if cutoff_short - timedelta(days=SHORT_DAYS) <= joined(m) < cutoff_short]
    joins_by_day = Counter(day(joined(m)) for m in new_short)
    today = now.astimezone(MANILA).date()
    join_series = [{"day": (today - timedelta(days=i)).isoformat(),
                    "joins": joins_by_day.get((today - timedelta(days=i)).isoformat(), 0)}
                   for i in range(SHORT_DAYS - 1, -1, -1)]

    # Messages in the last 30 days, per author
    per_channel = fetch(dc, since_ms=(time.time() - WINDOW_DAYS * 86400) * 1000)
    cutoff_14 = (now - timedelta(days=SHORT_DAYS)).isoformat()
    c30, c14, chan, last_seen, kinds, names = Counter(), Counter(), defaultdict(Counter), {}, {}, {}
    msgs_by_day = Counter()
    for _cid, (label, msgs) in per_channel.items():
        for m in msgs:
            k = author_kind(m, roles, staff_names)
            if k in ("bot", "ai_support"):
                continue
            a = m["author"]["id"]
            kinds[a] = k
            names[a] = nick.get(a) or display(m["author"])
            c30[a] += 1
            if m["timestamp"] >= cutoff_14:
                c14[a] += 1
            chan[a][label.split(" > ")[0]] += 1
            last_seen[a] = max(last_seen.get(a, ""), m["timestamp"])
            ts = datetime.fromisoformat(m["timestamp"].replace("Z", "+00:00"))
            if ts >= cutoff_short:
                msgs_by_day[day(ts)] += 1

    def row(a):
        return {"name": names.get(a) or nick.get(a, "unknown"), "kind": kinds.get(a) or roles.get(a, "member"),
                "msgs_30d": c30.get(a, 0), "msgs_14d": c14.get(a, 0),
                "top_channel": chan[a].most_common(1)[0][0] if chan.get(a) else None,
                "last_active": last_seen.get(a, "")[:10] or None}

    member_ids = [a for a in c30 if kinds.get(a) == "member"]
    member_ids.sort(key=lambda a: (-c30[a], -c14[a]))
    team_ids = set(a for a, k in roles.items()) | {a for a, k in kinds.items() if k in ("staff", "mod")}
    humans_ids = {m["user"]["id"] for m in humans}
    team_ids = [a for a in team_ids if a in humans_ids]
    team_ids.sort(key=lambda a: (-c30.get(a, 0), -c14.get(a, 0)))

    active_30 = len([a for a in c30 if kinds.get(a) == "member"])
    active_14 = len([a for a in c14 if kinds.get(a) == "member"])
    out = {
        "server": guild.get("name"),
        "generated_at": now.isoformat(timespec="seconds"),
        "members_total": len(humans),
        "members_reported_by_discord": guild.get("approximate_member_count"),
        "online_now": guild.get("approximate_presence_count"),
        "new_members_14d": len(new_short),
        "new_members_prev_14d": len(new_prev),
        "joins_by_day": join_series,
        "messages_by_day": [{"day": d["day"], "messages": msgs_by_day.get(d["day"], 0)} for d in join_series],
        "active_members_30d": active_30,
        "active_members_14d": active_14,
        "messages_30d": sum(c30.values()),
        "top_members": [row(a) for a in member_ids[:TOP_N]],
        "team": [row(a) for a in team_ids],
        "member_list_readable": members_ok,
    }
    out["health"] = health.compute(per_channel, roles, lambda m: author_kind(m, roles, staff_names), members,
                                   dc.guild_id, now, os.environ.get("DATA_DIR", "data"))
    d = os.environ.get("DATA_DIR", "data")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "server_stats.json"), "w") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
    print(f"{out['members_total']} members, {out['new_members_14d']} new in 14 days, "
          f"{out['messages_30d']} messages in 30 days")


if __name__ == "__main__":
    main()
