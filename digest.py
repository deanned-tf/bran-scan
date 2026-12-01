"""
Daily Discord digest.

Reads the last 24 hours of messages from every channel the bot can see in one
Discord server, asks Claude for highlights / red flags / urgent items, and sends
the digest to you as a Discord DM (or to a private channel).

Runs once and exits, so it can be scheduled (GitHub Actions, cron, etc.).
"""

import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import requests
from anthropic import Anthropic

# ---------- Settings (from environment variables / GitHub secrets) ----------
DISCORD_TOKEN = os.environ["DISCORD_BOT_TOKEN"]
ANTHROPIC_KEY = os.environ["ANTHROPIC_API_KEY"]
GUILD_ID = os.environ["DISCORD_GUILD_ID"]

# Where the digest goes: set any of these (the digest is sent to each one set).
DIGEST_USER_ID = os.environ.get("DIGEST_USER_ID", "").strip()        # Discord DM to you
DIGEST_CHANNEL_ID = os.environ.get("DIGEST_CHANNEL_ID", "").strip()  # or a private Discord channel
SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "").strip()  # and/or a Slack channel

# Optional
CHANNEL_IDS = [c.strip() for c in os.environ.get("CHANNEL_IDS", "").split(",") if c.strip()]
EXCLUDE_CHANNEL_IDS = {c.strip() for c in os.environ.get("EXCLUDE_CHANNEL_IDS", "").split(",") if c.strip()}
DIGEST_LABEL = os.environ.get("DIGEST_LABEL", "").strip() or "Daily Discord digest"
LOOKBACK_HOURS = int(os.environ.get("LOOKBACK_HOURS", "24"))
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")
LOCAL_TZ_OFFSET = float(os.environ.get("LOCAL_TZ_OFFSET_HOURS", "8"))  # Manila = +8
MAX_TRANSCRIPT_CHARS = 500_000

API = "https://discord.com/api/v10"
HEADERS = {"Authorization": f"Bot {DISCORD_TOKEN}", "Content-Type": "application/json"}
DISCORD_EPOCH_MS = 1420070400000
TEXT_CHANNEL_TYPES = {0, 5}        # text, announcement
THREAD_TYPES = {10, 11, 12}        # announcement thread, public thread, private thread


# ---------- Discord helpers ----------
def discord(method, path, **kwargs):
    """Call the Discord API, waiting politely when rate-limited."""
    for _ in range(6):
        r = requests.request(method, API + path, headers=HEADERS, timeout=30, **kwargs)
        if r.status_code == 429:
            time.sleep(float(r.json().get("retry_after", 1)) + 0.25)
            continue
        return r
    r.raise_for_status()
    return r


def snowflake_from_time(dt):
    return str(int(dt.timestamp() * 1000 - DISCORD_EPOCH_MS) << 22)


def get_channels():
    r = discord("GET", f"/guilds/{GUILD_ID}/channels")
    r.raise_for_status()
    channels = {c["id"]: c for c in r.json() if c["type"] in TEXT_CHANNEL_TYPES}

    # Active threads count too: a lot of real discussion lives there.
    t = discord("GET", f"/guilds/{GUILD_ID}/threads/active")
    if t.ok:
        for th in t.json().get("threads", []):
            if th["type"] in THREAD_TYPES:
                channels[th["id"]] = th

    if CHANNEL_IDS:
        channels = {k: v for k, v in channels.items()
                    if k in CHANNEL_IDS or v.get("parent_id") in CHANNEL_IDS}
    return {k: v for k, v in channels.items()
            if k not in EXCLUDE_CHANNEL_IDS and v.get("parent_id") not in EXCLUDE_CHANNEL_IDS
            and k != DIGEST_CHANNEL_ID}


def get_messages(channel_id, after_id):
    """All messages in a channel after a given point in time, oldest first."""
    out, cursor = [], after_id
    while True:
        r = discord("GET", f"/channels/{channel_id}/messages",
                    params={"after": cursor, "limit": 100})
        if r.status_code in (403, 404):   # bot can't see this channel: skip it
            return []
        r.raise_for_status()
        batch = r.json()
        if not batch:
            break
        out.extend(batch)
        cursor = max(batch, key=lambda m: int(m["id"]))["id"]
        if len(batch) < 100:
            break
    return sorted(out, key=lambda m: int(m["id"]))


# ---------- Build the transcript ----------
def build_transcript(channels, since):
    after_id = snowflake_from_time(since)
    local = timezone(timedelta(hours=LOCAL_TZ_OFFSET))
    lines, refs, counts = [], {}, {}

    for cid, ch in channels.items():
        msgs = [m for m in get_messages(cid, after_id) if not m["author"].get("bot")]
        if not msgs:
            continue
        name = ch.get("name", cid)
        if ch["type"] in THREAD_TYPES:
            parent = channels.get(ch.get("parent_id"), {}).get("name", "thread")
            name = f"{parent} > {name}"
        counts[name] = len(msgs)
        lines.append(f"\n=== #{name} ({len(msgs)} messages) ===")
        for m in msgs:
            n = len(refs) + 1
            refs[n] = f"https://discord.com/channels/{GUILD_ID}/{cid}/{m['id']}"
            ts = datetime.fromisoformat(m["timestamp"]).astimezone(local).strftime("%H:%M")
            who = m["author"].get("global_name") or m["author"]["username"]
            text = m.get("content", "").strip()
            if m.get("attachments"):
                text += f" [+{len(m['attachments'])} attachment(s)]"
            if m.get("referenced_message"):
                text = "(reply) " + text
            lines.append(f"[{n}] {ts} {who}: {text}")

    transcript = "\n".join(lines)
    truncated = len(transcript) > MAX_TRANSCRIPT_CHARS
    if truncated:
        transcript = transcript[-MAX_TRANSCRIPT_CHARS:]
    return transcript, refs, counts, truncated


# ---------- Ask Claude ----------
SYSTEM_PROMPT = """You write a daily briefing for the head of the organization, \
based on the last 24 hours of their team's Discord server. She is busy and reads \
this on her phone first thing in the morning. Be direct and specific; name people \
and channels. Never invent anything that isn't in the transcript.

Each message has a reference number like [12]. Put the citation at the very END of \
each bullet, as (ref:12) or (ref:12,15), never in the middle of a sentence.

Your job is triage, not coverage: surface only what she must know or act on today. \
Leave out routine chatter, resolved issues, FYI items and anything that can wait.

Use exactly this structure, using Discord markdown, and skip any section that has nothing in it:

**Red flags**
Conflict, frustration, blockers going unanswered, missed deadlines, client or \
quality problems, people disengaging, risks nobody has owned yet.

**Urgent / needs you**
Decisions waiting on her, questions addressed to her or to leadership, anything \
with a deadline in the next 48 hours.

**Win**
At most ONE bullet, only if something genuinely notable happened.

Bullet style:
- Start every bullet with ONE emoji that fits its topic (e.g. 💸 payouts, 🐛 bugs, \
🎫 tickets, ⏳ waiting, 🙋 question for her, 🎉 win), then a space, then the text.
- The emoji IS the bullet: no "-" or "•" in front of it.
- No emojis anywhere else: not in headings, not mid-sentence, not at the end.
- No arrows or symbols like ↗ or →; write plain sentences.

Unanswered questions: only call something unanswered or "no reply" if it is a true question \
about the product, campaigns, payouts, accounts, rules or the community, and nobody (team or \
member) gave a real answer or next step anywhere later in the transcript, even without a reply link. \
Greetings, small talk, rhetorical or sarcastic questions, venting, banter and "anyone else?" \
chatter are not questions. Repeated pings or "check my ticket" nudges from one person are one \
item: describe them as chasing a ticket, not as new questions.

Hard limits (the whole digest must stay under 15 lines):
- At most 10 bullets in total across all sections, most urgent first. Fewer is better.
- Each bullet is a single line of no more than about 25 words. No sub-bullets.
- No blank lines, no intro, no closing remarks, no per-channel summary.
- If the same issue appears in several messages, make it one bullet with several refs.
- If nothing is urgent or concerning, reply with one line saying it was a quiet day."""

# Red-flags-only mode (set DIGEST_FOCUS=red_flags in the workflow, e.g. for ClipMarket).
DIGEST_FOCUS = os.environ.get("DIGEST_FOCUS", "").strip().lower()

RED_FLAGS_PROMPT = """You write a daily red-flag alert for the head of the organization, \
based on the last 24 hours of a community Discord server. She reads it on her phone. \
Be direct and specific; name people and channels. Never invent anything that isn't in the transcript.

Each message has a reference number like [12]. Put the citation at the very END of \
each bullet, as (ref:12) or (ref:12,15), never in the middle of a sentence.

Report ONLY these, most urgent first, and nothing else:
1. Harassment or unsafe community behavior: slurs, racist or targeted attacks, threats, \
explicit/NSFW posts, scams or solicitations (account selling, "recovery" offers, phishing links), \
doxxing, botting or fraud admissions. Say whether any mod action is visible.
2. Escalating irate users: someone whose anger grows across messages, who threatens to quit, \
report, charge back or go public, or who rallies others against the team.
3. Long-ignored user concerns: tickets, payouts, withdrawals, verification or account problems \
chased 2+ times or described as waiting a day or more, with no real staff answer or next step \
later in the transcript. Say how long or how many times.
4. Blockers: anything stopping members from working or getting paid (campaign budget drained, \
views frozen, payouts past a promised date).

Leave out wins, hype, campaign-timing questions that are not blocking anyone, routine chatter \
and anything staff visibly resolved. Greetings, banter, venting and rhetorical questions are not \
concerns. Repeated pings from one person are one item.

Format (Discord markdown):
- No section headings. One bullet per line, starting with ONE emoji as the bullet: \
🚨 harassment or safety, 😡 escalating user, ⏳ long-ignored concern, 🧱 blocker.
- The emoji IS the bullet: no "-" or "•" before it, and no other emojis or arrows anywhere.
- Each bullet is one line of at most about 25 words: who, what, how long, what is missing.
- At most 9 bullets; fewer is better. Merge the same issue into one bullet with several refs, \
naming up to 3 people.
- Go past 9 bullets only if a genuine harassment or safety issue would otherwise be dropped.
- No blank lines, no intro, no closing remarks.
- If nothing qualifies, reply with exactly one line: ✅ No red flags in the last 24h."""

ACTIVE_PROMPT = RED_FLAGS_PROMPT if DIGEST_FOCUS == "red_flags" else SYSTEM_PROMPT

MAX_DIGEST_LINES = 12 if DIGEST_FOCUS == "red_flags" else 14   # header included; red-flag mode aims for 10 lines, 12 is the hard cap


def cap_lines(text, limit=MAX_DIGEST_LINES):
    """Safety net: drop blank lines and never post more than `limit` lines."""
    lines = [l for l in text.split("\n") if l.strip()]
    if len(lines) <= limit:
        return "\n".join(lines)
    kept = lines[:limit - 1]
    while kept and kept[-1].lstrip().startswith("**"):   # don't end on an empty heading
        kept.pop()
    return "\n".join(kept + ["_…more flags trimmed; see Discord._"])


def summarize(transcript, truncated, day_label):
    client = Anthropic(api_key=ANTHROPIC_KEY)
    note = "\n(Note: the day was very busy; only the most recent part fits.)" if truncated else ""
    resp = client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=2500,
        system=ACTIVE_PROMPT,
        messages=[{"role": "user",
                   "content": f"Discord activity for {day_label}:{note}\n{transcript}"}],
    )
    return "".join(b.text for b in resp.content if b.type == "text").strip()


EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\u2190-\u21FF\uFE0F\u200D]+")


def tidy_line(line):
    """Emoji only as the bullet: drop '-'/'•' before it and any emoji or arrow later in the line."""
    if line.lstrip().startswith("**"):                     # section heading: plain text, no emoji
        return re.sub(r"\*\*\s+", "**", re.sub(r"\s{2,}", " ", EMOJI_RE.sub("", line))).strip()
    m = re.match(r"^(\s*)(?:[-*•]\s+)?", line)
    indent, rest = m.group(1), line[m.end():]
    lead = EMOJI_RE.match(rest)
    if lead:
        head, body = lead.group(0), rest[lead.end():]
    else:
        head, body = "", rest
    body = re.sub(r"\s{2,}", " ", EMOJI_RE.sub("", body)).strip()
    if lead:
        return f"{indent}{head} {body}"
    return f"{indent}- {body}" if re.match(r"^\s*[-*•]\s+", line) else f"{indent}{body}"


def link_refs(text, refs):
    """Gather every (ref:..) in a line into ONE link at the end of that line."""
    out = []
    for line in text.split("\n"):
        nums = []
        for grp in re.findall(r"\(ref:\s*([\d,\s]+)\)", line):
            nums += [int(n) for n in re.findall(r"\d+", grp) if int(n) in refs]
        line = re.sub(r"\s*\(ref:\s*[\d,\s]+\)", "", line)
        line = tidy_line(line).rstrip(" .,;") + ("." if nums and not line.rstrip().endswith(("?", "!", ".")) else "")
        nums = list(dict.fromkeys(nums))
        if nums:
            line += f" [view]({refs[nums[0]]})"
            if len(nums) > 1:
                line += f" (+{len(nums) - 1} more)"
        out.append(line)
    return "\n".join(out)


# ---------- Send it ----------
def chunk(text, limit=1900):
    parts, buf = [], ""
    for line in text.split("\n"):
        while len(line) > limit:          # very long single line
            parts.append(buf) if buf else None
            buf = ""
            parts.append(line[:limit])
            line = line[limit:]
        if len(buf) + len(line) + 1 > limit:
            parts.append(buf)
            buf = line
        else:
            buf = f"{buf}\n{line}" if buf else line
    if buf:
        parts.append(buf)
    return parts


def send_discord(text):
    if DIGEST_CHANNEL_ID:
        target = DIGEST_CHANNEL_ID
    else:
        r = discord("POST", "/users/@me/channels", json={"recipient_id": DIGEST_USER_ID})
        r.raise_for_status()
        target = r.json()["id"]
    for part in chunk(text):
        r = discord("POST", f"/channels/{target}/messages",
                    json={"content": part, "flags": 4})  # 4 = no link previews
        r.raise_for_status()


def to_slack(text):
    """Convert the Discord-style formatting to Slack's formatting."""
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"<\2|\1>", text)   # links
    text = re.sub(r"^#{1,6}\s*(.+)$", r"*\1*", text, flags=re.M)            # headings
    text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)                          # bold
    text = re.sub(r"^(\s*)[-*]\s+", r"\1• ", text, flags=re.M)              # bullets
    return text


def send_slack(text):
    for part in chunk(to_slack(text), limit=3500):
        r = requests.post(SLACK_WEBHOOK_URL, timeout=30,
                          json={"text": part, "unfurl_links": False, "unfurl_media": False})
        r.raise_for_status()


def send(text):
    if not (DIGEST_CHANNEL_ID or DIGEST_USER_ID or SLACK_WEBHOOK_URL):
        sys.exit("Set DIGEST_USER_ID, DIGEST_CHANNEL_ID or SLACK_WEBHOOK_URL.")
    errors = []
    if DIGEST_CHANNEL_ID or DIGEST_USER_ID:
        try:
            send_discord(text)
        except Exception as e:
            errors.append(f"Discord: {e}")
    if SLACK_WEBHOOK_URL:
        try:
            send_slack(text)
        except Exception as e:
            errors.append(f"Slack: {e}")
    if errors:   # one failing destination doesn't stop the other
        sys.exit("Could not deliver to: " + "; ".join(errors))


def main():
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=LOOKBACK_HOURS)
    local = timezone(timedelta(hours=LOCAL_TZ_OFFSET))
    day_label = f"{since.astimezone(local):%a %b %d %H:%M} – {now.astimezone(local):%a %b %d %H:%M}"

    channels = get_channels()
    transcript, refs, counts, truncated = build_transcript(channels, since)

    header = f"**{DIGEST_LABEL}** · _{day_label} · {sum(counts.values())} msgs in {len(counts)} channels_"
    if not counts:
        send(header + "\nQuiet day: no messages from people in the last 24 hours.")
        return

    summary = link_refs(summarize(transcript, truncated, day_label), refs)
    send(cap_lines(header + "\n" + summary))
    print(f"Sent digest: {sum(counts.values())} messages across {len(counts)} channels.")


if __name__ == "__main__":
    main()
