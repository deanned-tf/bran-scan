"""
Free dry run: counts every message in the Discord server since it began.

No AI is used, so this costs nothing. It reads the full history of every
channel and thread the bot can see, counts messages per channel and per month,
and estimates what an AI backfill would cost. Results are saved to
data/history_counts.json and shown on the GitHub Actions run page.
"""

import json
import os
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone

import requests

DISCORD_TOKEN = os.environ["DISCORD_BOT_TOKEN"]
GUILD_ID = os.environ["DISCORD_GUILD_ID"]
API = "https://discord.com/api/v10"
HEADERS = {"Authorization": f"Bot {DISCORD_TOKEN}"}

MESSAGE_CHANNEL_TYPES = {0, 5}          # text, announcement
THREAD_PARENT_TYPES = {0, 5, 15, 16}    # text, announcement, forum, media
THREAD_TYPES = {10, 11, 12}

# Pricing per million tokens, batch mode (half price), checked Oct 2026.
PRICES = {
    "Claude Haiku 5.5 (batch)": (0.05, 0.25),
    "Claude Sonnet 5.5 (batch)": (1.00, 5.00),
}
TOKENS_OUT_PER_MESSAGE = 25      # compact labels per message
OVERHEAD = 1.6                   # instructions, context, retries


def discord(path, params=None):
    for _ in range(8):
        r = requests.get(API + path, headers=HEADERS, params=params, timeout=30)
        if r.status_code == 429:
            time.sleep(float(r.json().get("retry_after", 1)) + 0.25)
            continue
        return r
    r.raise_for_status()
    return r


def get_channels():
    r = discord(f"/guilds/{GUILD_ID}/channels")
    r.raise_for_status()
    all_channels = r.json()
    categories = {c["id"]: c["name"] for c in all_channels if c["type"] == 4}
    readable, parents = {}, {}
    for c in all_channels:
        if c["type"] in MESSAGE_CHANNEL_TYPES:
            readable[c["id"]] = c
        if c["type"] in THREAD_PARENT_TYPES:
            parents[c["id"]] = c

    # Active threads.
    r = discord(f"/guilds/{GUILD_ID}/threads/active")
    if r.ok:
        for th in r.json().get("threads", []):
            if th["type"] in THREAD_TYPES:
                readable[th["id"]] = th

    # Archived public threads, per parent channel.
    for pid in parents:
        before = None
        while True:
            params = {"limit": 100}
            if before:
                params["before"] = before
            r = discord(f"/channels/{pid}/threads/archived/public", params)
            if not r.ok:
                break
            body = r.json()
            threads = body.get("threads", [])
            for th in threads:
                readable[th["id"]] = th
            if not body.get("has_more") or not threads:
                break
            before = threads[-1]["thread_metadata"]["archive_timestamp"]

    return readable, parents, categories


def channel_label(ch, parents, categories):
    if ch["type"] in THREAD_TYPES:
        parent = parents.get(ch.get("parent_id"), {})
        return f"{parent.get('name', 'unknown')} > {ch.get('name', ch['id'])}", parent.get("parent_id")
    return ch.get("name", ch["id"]), ch.get("parent_id")


def count_channel(channel_id):
    """Walk the whole history of one channel, newest to oldest."""
    stats = {"humans": 0, "bots": 0, "chars": 0, "by_month": defaultdict(int), "first": None, "last": None}
    before = None
    while True:
        params = {"limit": 100}
        if before:
            params["before"] = before
        r = discord(f"/channels/{channel_id}/messages", params)
        if r.status_code in (403, 404):
            return None   # bot can't read this one
        r.raise_for_status()
        batch = r.json()
        if not batch:
            break
        for m in batch:
            ts = m["timestamp"][:10]
            stats["first"] = ts if not stats["first"] or ts < stats["first"] else stats["first"]
            stats["last"] = ts if not stats["last"] or ts > stats["last"] else stats["last"]
            if m["author"].get("bot"):
                stats["bots"] += 1
            else:
                stats["humans"] += 1
                stats["chars"] += len(m.get("content", ""))
            stats["by_month"][ts[:7]] += 1
        before = batch[-1]["id"]
        if len(batch) < 100:
            break
    return stats


def estimate_cost(messages, chars):
    tokens_in = (chars / 3.5 + 15 * messages) * OVERHEAD
    tokens_out = TOKENS_OUT_PER_MESSAGE * messages * OVERHEAD
    return {
        name: round(tokens_in / 1e6 * p_in + tokens_out / 1e6 * p_out, 2)
        for name, (p_in, p_out) in PRICES.items()
    }


def main():
    started = time.time()
    channels, parents, categories = get_channels()
    print(f"Found {len(channels)} channels and threads to check.", flush=True)

    rows, by_month = [], defaultdict(int)
    skipped = 0
    for i, (cid, ch) in enumerate(channels.items(), 1):
        name, category_id = channel_label(ch, parents, categories)
        stats = count_channel(cid)
        if stats is None:
            skipped += 1
            continue
        total = stats["humans"] + stats["bots"]
        if total == 0:
            continue
        for k, v in stats["by_month"].items():
            by_month[k] += v
        rows.append({
            "channel": name,
            "category": categories.get(category_id, ""),
            "is_thread": ch["type"] in THREAD_TYPES,
            "messages": total,
            "from_people": stats["humans"],
            "from_bots": stats["bots"],
            "chars_from_people": stats["chars"],
            "first_message": stats["first"],
            "last_message": stats["last"],
        })
        if i % 25 == 0:
            print(f"  checked {i}/{len(channels)}...", flush=True)

    rows.sort(key=lambda r: r["messages"], reverse=True)
    people = sum(r["from_people"] for r in rows)
    bots = sum(r["from_bots"] for r in rows)
    chars = sum(r["chars_from_people"] for r in rows)
    first = min((r["first_message"] for r in rows), default=None)
    ticket_like = [r for r in rows if "ticket" in (r["channel"] + " " + r["category"]).lower()]

    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "server_first_message": first,
        "totals": {"messages": people + bots, "from_people": people, "from_bots": bots,
                   "channels_and_threads_counted": len(rows), "not_readable": skipped},
        "ticket_like_channels": {"count": len(ticket_like),
                                 "messages": sum(r["messages"] for r in ticket_like)},
        # Labels apply to every message in a conversation (bot answers too, e.g. Mava).
        "estimated_backfill_cost_usd": estimate_cost(people + bots, chars + bots * 200),
        "by_month": dict(sorted(by_month.items())),
        "channels": rows,
        "runtime_minutes": round((time.time() - started) / 60, 1),
    }

    os.makedirs("data", exist_ok=True)
    out_dir = os.environ.get("DATA_DIR", "data")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "history_counts.json"), "w") as f:
        json.dump(result, f, indent=2)

    # Human-readable summary on the Actions run page.
    lines = [
        "## Discord history count",
        f"- Server's first message: **{first}**",
        f"- Total messages: **{people + bots:,}** ({people:,} from people, {bots:,} from bots)",
        f"- Channels and threads with messages: **{len(rows)}** (could not read: {skipped})",
        f"- Ticket-like channels: {len(ticket_like)} with {sum(r['messages'] for r in ticket_like):,} messages",
        "",
        "### Estimated one-time backfill cost",
    ]
    for model, usd in result["estimated_backfill_cost_usd"].items():
        lines.append(f"- {model}: **about ${usd:,.2f}**")
    lines += ["", "### Busiest channels", "| Channel | Messages | Since |", "|---|---|---|"]
    for r in rows[:15]:
        lines.append(f"| {r['channel']} | {r['messages']:,} | {r['first_message']} |")
    summary = "\n".join(lines)
    print(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(summary + "\n")


if __name__ == "__main__":
    main()
