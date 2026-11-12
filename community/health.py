"""Community-health numbers for the server-status page.

Support: answer rate, time to first team reply and the unanswered list come from
Bran-Scan's labels (which messages are questions) plus Discord's own reply links,
so an answer that came in after the question was labeled still counts.
Coverage: member and team activity by hour of day in Manila.
Safety: rule-based spam and scam signals on messages that are still visible
(anything the mods already deleted isn't seen). No AI is used here.
"""
import glob
import json
import os
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

MANILA = timezone(timedelta(hours=8))
DISCORD_EPOCH_MS = 1420070400000
TEAM = {"staff", "mod", "ai_support"}
PENDING_HOURS = 12          # questions younger than this are still "waiting", not counted yet
NEW_ACCOUNT_DAYS = 7

URL_RE = re.compile(r"https?://([^/\s>]+)(/\S*)?", re.I)
INVITE_RE = re.compile(r"(discord\.gg/|discord(app)?\.com/invite/)", re.I)
OFFSITE_RE = re.compile(r"(t\.me/|wa\.me/|telegram|whatsapp|signal\.me)", re.I)
BAIT_RE = re.compile(r"(free nitro|nitro gift|steam gift|airdrop|claim (your|the) (reward|prize|gift)|double your|"
                     r"guaranteed (profit|income)|investment opportunit|dm me for|send me \$|cash ?app me|onlyfans)", re.I)
SAFE_DOMAINS = ("clipmarket.com", "viraltasks.com", "tiktok.com", "instagram.com", "youtube.com", "youtu.be", "discord.com",
                "discordapp.com", "discordapp.net", "tenor.com", "giphy.com", "x.com", "twitter.com",
                "facebook.com", "fb.watch", "google.com", "capcut.com", "aso.dev", "imgur.com",
                # GIF and meme hosts (Discord's GIF picker, meme sites)
                "klipy.com", "gfycat.com", "imgflip.com", "knowyourmeme.com", "gifdb.com", "redd.it", "reddit.com")
GIF_EMBEDS = {"gifv"}               # Discord rendered the link as a GIF
MEDIA_EMBEDS = {"gifv", "image", "video"}


def _ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if "+" in s or s.endswith("Z") \
        else datetime.fromisoformat(s).replace(tzinfo=timezone.utc)


def _created(snowflake):
    return datetime.fromtimestamp(((int(snowflake) >> 22) + DISCORD_EPOCH_MS) / 1000, tz=timezone.utc)


def _safe(host):
    host = host.lower().split(":")[0]
    return any(host == d or host.endswith("." + d) for d in SAFE_DOMAINS)


def _just_media(m, text):
    """A link Discord itself rendered as a GIF, or a bare link that is only an image/video."""
    types = {e.get("type") for e in m.get("embeds") or []}
    if not types:
        return False
    if types <= GIF_EMBEDS:
        return True
    leftover = URL_RE.sub("", text).strip()
    return types <= MEDIA_EMBEDS and not leftover


def _excerpt(text, n=90):
    t = URL_RE.sub("[link]", " ".join((text or "").split()))
    return t[:n] + ("…" if len(t) > n else "")


REPEAT_HOURS = 6   # the same member asking the same kind of thing again within this window counts once


def merge_repeats(info):
    """One member re-asking or re-pinging (same question type, within REPEAT_HOURS) is one
    question, not five. The group keeps the first ask and counts as answered if any ask was."""
    out, last = [], {}
    for q, d, any_, asked in sorted(info, key=lambda x: x[3]):
        key = (q["au"], q.get("q"))
        g = last.get(key)
        if g is not None and asked - out[g][3] <= timedelta(hours=REPEAT_HOURS):
            gq, gd, gany, gasked = out[g]
            times = [t for t in ((gasked + gd) if gd is not None else None,
                                 (asked + d) if d is not None else None) if t is not None]
            out[g] = (gq, (min(times) - gasked) if times else None, gany or any_, gasked)
            continue
        last[key] = len(out)
        out.append((q, d, any_, asked))
    return out


def compute(per_channel, roles, kind_of, members, guild_id, now, data_dir):
    link = lambda cid, mid: f"https://discord.com/channels/{guild_id}/{cid}/{mid}"
    joined = {m["user"]["id"]: _ts(m["joined_at"]) for m in members if m.get("joined_at")}

    # Every visible message from the last 30 days
    msgs = {}
    for cid, (label, ms) in per_channel.items():
        for m in ms:
            msgs[m["id"]] = {"m": m, "cid": cid, "ch": label.split(" > ")[0], "kind": kind_of(m),
                             "ts": _ts(m["timestamp"]), "au": m["author"]["id"]}

    # Questions from the labels (last 30 days, asked by members)
    since = now - timedelta(days=30)
    labels = {}
    for f in glob.glob(os.path.join(data_dir, "labels", "*.jsonl")):
        for line in open(f):
            r = json.loads(line)
            labels[r["id"]] = r
    questions = [r for r in labels.values()
                 if r.get("q") and r["kind"] == "member" and r["au"] not in roles and _ts(r["ts"] + "+00:00") >= since
                 and r.get("src") != "ticket"]   # private Mava tickets belong to the concerns report, not server health

    # Discord reply links: who replied to which message
    replies = defaultdict(list)
    for x in msgs.values():
        ref = (x["m"].get("message_reference") or {}).get("message_id")
        if ref:
            replies[ref].append(x)

    def answers(q):
        """(first team reply time or None, answered by anyone?)"""
        asked = _ts(q["ts"] + "+00:00")
        team_times, anyone = [], False
        a = q.get("ans")
        if a:
            ar = msgs.get(a) or labels.get(a)
            if ar:
                k = ar["kind"]
                au = ar["au"]
                t = ar["ts"] if isinstance(ar["ts"], datetime) else _ts(ar["ts"] + "+00:00")
                if au != q["au"]:
                    anyone = True
                    if k in TEAM:
                        team_times.append(t)
        for x in replies.get(q["id"], []):
            if x["au"] == q["au"] or x["kind"] == "bot":
                continue
            anyone = True
            if x["kind"] in TEAM:
                team_times.append(x["ts"])
        first = min(team_times) if team_times else None
        return (first - asked if first and first >= asked else None), anyone, asked

    info = merge_repeats([(q, *answers(q)) for q in questions])
    ready = [(q, d, any_, asked) for q, d, any_, asked in info if asked <= now - timedelta(hours=PENDING_HOURS)]

    def window(lo_days, hi_days):
        lo, hi = now - timedelta(days=lo_days), now - timedelta(days=hi_days)
        rows = [x for x in ready if lo <= x[3] < hi]
        n = len(rows)
        team = [x for x in rows if x[1] is not None]
        mins = [x[1].total_seconds() / 60 for x in team]
        return {"questions": n,
                "team_answered_pct": round(100 * len(team) / n) if n else None,
                "anyone_answered_pct": round(100 * sum(1 for x in rows if x[2]) / n) if n else None,
                "unanswered_pct": round(100 * sum(1 for x in rows if not x[2]) / n) if n else None,
                "median_team_reply_min": round(statistics.median(mins)) if mins else None,
                "within_1h_pct": round(100 * sum(1 for m in mins if m <= 60) / n) if n else None,
                "start": lo.astimezone(MANILA).date().isoformat(),
                "end": (hi - timedelta(seconds=1)).astimezone(MANILA).date().isoformat()}

    weeks = [window(7 * (i + 1), 7 * i) for i in range(4)]   # weeks[0] = last 7 days

    week_ago = now - timedelta(days=7)
    unanswered = sorted([x for x in ready if x[3] >= week_ago and not x[2]], key=lambda x: x[3], reverse=True)
    unanswered_list = [{"q": x[0].get("qt"), "type": x[0].get("q"), "channel": x[0]["ch"].split(" > ")[0],
                        "asked": x[3].astimezone(MANILA).isoformat(timespec="minutes"),
                        "link": link(x[0]["cid"], x[0]["id"])} for x in unanswered[:30]]
    # Nudges about a ticket or DM ("please check my ticket"): not questions, but a sign support is slow
    chases = [r for r in labels.values()
              if r.get("chase") and r["kind"] == "member" and r["au"] not in roles and r.get("src") != "ticket"
              and _ts(r["ts"] + "+00:00") >= week_ago]
    waiting = sum(1 for q, d, any_, asked in info if asked > now - timedelta(hours=PENDING_HOURS) and not any_)

    # Coverage by hour of day (Manila), last 30 days
    mem_h, team_h, q_h, q_team_h = Counter(), Counter(), Counter(), Counter()
    for x in msgs.values():
        h = x["ts"].astimezone(MANILA).hour
        if x["kind"] == "member":
            mem_h[h] += 1
        elif x["kind"] in ("staff", "mod"):
            team_h[h] += 1
    for q, d, any_, asked in ready:
        h = asked.astimezone(MANILA).hour
        q_h[h] += 1
        if d is not None:
            q_team_h[h] += 1
    # Same, split by day of week (0 = Monday), so staffing can be planned per day and hour
    wk = defaultdict(lambda: Counter())
    for x in msgs.values():
        t = x["ts"].astimezone(MANILA)
        if x["kind"] == "member":
            wk[(t.weekday(), t.hour)]["member_msgs"] += 1
        elif x["kind"] in ("staff", "mod"):
            wk[(t.weekday(), t.hour)]["team_msgs"] += 1
    for q, d, any_, asked in ready:
        t = asked.astimezone(MANILA)
        c = wk[(t.weekday(), t.hour)]
        c["questions"] += 1
        if d is None:
            c["no_team_reply"] += 1
    week_grid = [{"dow": dw, "hour": h, "member_msgs": wk[(dw, h)]["member_msgs"], "team_msgs": wk[(dw, h)]["team_msgs"],
                  "questions": wk[(dw, h)]["questions"], "no_team_reply": wk[(dw, h)]["no_team_reply"]}
                 for dw in range(7) for h in range(24)]
    hours = [{"hour": h, "member_msgs": mem_h[h], "team_msgs": team_h[h], "questions": q_h[h],
              "team_answered_pct": round(100 * q_team_h[h] / q_h[h]) if q_h[h] >= 5 else None}
             for h in range(24)]

    # Safety signals (messages still visible, from people outside the team)
    flags = []
    by_author_text = defaultdict(list)
    for x in msgs.values():
        if x["kind"] != "member":
            continue
        m, text = x["m"], x["m"].get("content") or ""
        au = x["au"]
        new = (x["ts"] - _created(au)).days < NEW_ACCOUNT_DAYS or \
              (au in joined and timedelta(0) <= x["ts"] - joined[au] < timedelta(days=NEW_ACCOUNT_DAYS))
        reasons = []
        if INVITE_RE.search(text):
            reasons.append("Server invite link")
        if OFFSITE_RE.search(text):
            reasons.append("Off-platform contact")
        if BAIT_RE.search(text):
            reasons.append("Scam bait wording")
        if new and any(not _safe(h.group(1)) for h in URL_RE.finditer(text)) and not _just_media(m, text):
            reasons.append("Link from a new account")
        norm = re.sub(r"\W+", " ", text.lower()).strip()
        if len(norm) >= 20:
            by_author_text[(au, norm)].append(x)
        if reasons:
            flags.append((x, reasons))
    for (_au, _t), xs in by_author_text.items():
        chans = {x["cid"] for x in xs}
        if len(chans) >= 3:
            for x in xs:
                flags.append((x, ["Same message in 3+ channels"]))
    seen, items = set(), []
    for x, reasons in sorted(flags, key=lambda f: f[0]["ts"], reverse=True):
        if x["m"]["id"] in seen:
            continue
        seen.add(x["m"]["id"])
        items.append((x, reasons))
    weekly_flags = []
    for i in range(4):
        lo, hi = now - timedelta(days=7 * (i + 1)), now - timedelta(days=7 * i)
        weekly_flags.append(sum(1 for x, _ in items if lo <= x["ts"] < hi))
    reason_counts = Counter(r for x, rs in items if x["ts"] >= week_ago for r in rs)
    flag_list = [{"reasons": rs, "channel": x["ch"], "author": x["m"]["author"].get("global_name")
                  or x["m"]["author"].get("username"), "when": x["ts"].astimezone(MANILA).isoformat(timespec="minutes"),
                  "excerpt": _excerpt(x["m"].get("content")), "link": link(x["cid"], x["m"]["id"])}
                 for x, rs in items if x["ts"] >= week_ago][:30]

    # Members asking moderators to step in (conduct, scams, harassment), from the labeled questions
    report_re = re.compile(r"(kick|mute|\bban|racis|harass|scam|spam|disruptive|arguing|toxic|report|threat|insult|"
                           r"bully|abus|curse|fake|impersonat|fraud|stolen|bott)", re.I)
    reports = [(q, d, any_, asked) for q, d, any_, asked in info
               if asked >= week_ago and report_re.search(q.get("qt") or "") and q.get("t") in ("T16", "T12", "T17", "T1", "T2")]
    reports_list = [{"q": q.get("qt"), "channel": q["ch"].split(" > ")[0],
                     "asked": asked.astimezone(MANILA).isoformat(timespec="minutes"),
                     "status": "team replied" if d is not None else ("someone replied" if any_ else "no reply"),
                     "link": link(q["cid"], q["id"])} for q, d, any_, asked in sorted(reports, key=lambda x: x[3], reverse=True)]

    return {
        "support": {"weeks": weeks, "unanswered_7d": len(unanswered), "unanswered_list": unanswered_list,
                    "unanswered_by_type_7d": dict(Counter(x[0].get("q") for x in unanswered)),
                    "waiting_under_12h": waiting,
                    "chases_7d": len(chases), "chasing_members_7d": len({r["au"] for r in chases}), "labels_through": max((r["ts"] for r in labels.values()), default=None)},
        "coverage": hours,
        "coverage_week": week_grid,
        "safety": {"flags_7d": sum(1 for x, _ in items if x["ts"] >= week_ago), "weekly": weekly_flags,
                   "by_reason_7d": dict(reason_counts), "list": flag_list,
                   "reports_7d": len(reports_list), "reports_no_team_reply": sum(1 for r in reports_list if r["status"] != "team replied"),
                   "reports_list": reports_list[:20]},
    }
