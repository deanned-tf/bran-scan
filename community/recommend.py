"""Free, no AI: picks the top recommendations for the ClipMarket health dashboard.

Each candidate is a rule over server_stats.json with a stable id (so a ticked-off
recommendation keeps its tick while it's still showing). Candidates are scored in
"members affected per week" (a moderator report counts 8x, since safety comes first)
and the top 2 are kept.

  python -m community.recommend          # prints this week's picks as JSON
"""
import json
import os

REPORT_WEIGHT = 8
TOP_N = 2


def _hour(h):
    return f"{h % 12 or 12} {'PM' if h >= 12 else 'AM'}"


def _unanswered_by_type(sup):
    """Counts by question type; older snapshots only have the 30 newest, so scale them."""
    by = sup.get("unanswered_by_type_7d")
    if by:
        return by, False
    lst, total = sup.get("unanswered_list") or [], sup.get("unanswered_7d") or 0
    by = {}
    for x in lst:
        by[x.get("type")] = by.get(x.get("type"), 0) + 1
    if lst and total > len(lst):
        by = {k: round(v * total / len(lst)) for k, v in by.items()}
    return by, bool(lst) and total > len(lst)


def _coverage_gap(hours):
    """The stretch of the day (4-9 hours) where getting the team-reply rate up to the
    rest-of-day level would answer the most extra questions."""
    best = None
    for n in range(4, 10):
        for i in range(24):
            block = [hours[(i + k) % 24] for k in range(n)]
            rest = [h for h in hours if h not in block]
            qb = sum(h["questions"] for h in block)
            qr = sum(h["questions"] for h in rest)
            if not qb or not qr:
                continue
            ab = sum(h["questions"] * (h["team_answered_pct"] or 0) / 100 for h in block)
            ar = sum(h["questions"] * (h["team_answered_pct"] or 0) / 100 for h in rest)
            gain = qb * ar / qr - ab
            if not best or gain > best["gain"]:
                best = {"gain": gain, "start": i, "hours": n, "q": qb, "rate": 100 * ab / qb,
                        "rest": 100 * ar / qr, "team_msgs": sum(h["team_msgs"] for h in block)}
    return best


def candidates(s):
    h = s.get("health") or {}
    sup, saf = h.get("support") or {}, h.get("safety") or {}
    w0 = (sup.get("weeks") or [{}])[0]
    weekly_q = w0.get("questions") or 0
    out = []

    # 1. Member reports to moderators with no team reply
    nr, rep = saf.get("reports_no_team_reply") or 0, saf.get("reports_7d") or 0
    if nr:
        out.append({
            "id": "mod-reports",
            "title": "Give every member report a moderator reply",
            "action": "Name one on-duty moderator per shift who owns reports, and give members one place to send them "
                      "(a #report-to-mods channel or ticket button) instead of asking in #general-chat. Target: a mod reply within 1 hour.",
            "why": f"{nr} of {rep} members who asked the mods to step in this week got no team reply. "
                   "Unanswered reports about conduct and scams are what make a server feel unsafe.",
            "expected": f"All {rep} weekly reports answered, most within an hour, and fewer public call-outs in #general-chat.",
            "watch": "Reports to moderators: \"without a team reply\" goes to 0.",
            "score": nr * REPORT_WEIGHT,
        })

    by, est = _unanswered_by_type(sup)
    about = "About " if est else ""

    # 2. Members chasing tickets/DMs in public chat ("please check my ticket"), plus account questions left unanswered
    chases, chasers = sup.get("chases_7d") or 0, sup.get("chasing_members_7d") or 0
    acc = by.get("account") or 0
    if chases >= 5 or acc >= 5:
        why = (f"{chasers} members posted {chases} \"check my ticket / DM\" nudges in public chat this week"
               if chases else "")
        if acc:
            why += (" and " if why else "") + f"{about.lower()}{acc} account questions got no reply from anyone"
        out.append({
            "id": "ticket-followups",
            "title": "Close the loop on support tickets",
            "action": "Have a mod sweep #general-chat twice a day for \"check my ticket / DM\" messages and reply with the ticket's status, "
                      "and pin one message saying where tickets go and how long they take.",
            "why": why[0].upper() + why[1:] + ". These are members with a real problem waiting on the team.",
            "expected": "Fewer public ticket chases, and members with account problems hear back the same day.",
            "watch": "Ticket chases (7 days) and the \"Account\" items in the no-reply list both shrink.",
            "score": max(chasers, acc),
        })

    # 3. Repeat FAQs left without a reply
    faq = by.get("faq") or 0
    if faq >= 5:
        out.append({
            "id": "faq-autoreply",
            "title": "Answer the repeat questions once, for good",
            "action": "Pin the top FAQ answers (payout timing, review and payout view thresholds, campaign drops) in #general-chat "
                      "and have mods reply with a link to them.",
            "why": f"{about}{faq} general questions this week got no reply, mostly ones the FAQ already answers.",
            "expected": f"{about}{faq} fewer unanswered questions a week, and less mod time spent repeating themselves.",
            "watch": "No reply from anyone, 7 days: the \"General\" items in the list shrink.",
            "score": faq,
        })

    # 4. The weakest stretch of the day
    gap = _coverage_gap(h.get("coverage") or [])
    if gap and gap["gain"] >= 20:
        per_week = round(gap["gain"] * 7 / 30)
        end = (gap["start"] + gap["hours"]) % 24
        out.append({
            "id": "coverage-gap",
            "title": f"Cover {_hour(gap['start'])} to {_hour(end)} Manila",
            "action": f"Put a moderator on shift from {_hour(gap['start'])} to {_hour(end)}, where the team is mostly offline.",
            "why": f"In that window only {round(gap['rate'])}% of member questions get a team reply, vs {round(gap['rest'])}% the rest of the day "
                   f"({gap['team_msgs']:,} team messages in 30 days against {gap['q']:,} member questions).",
            "expected": f"About {per_week} more questions a week answered by the team.",
            "watch": "The \"Team\" row in the hours chart fills in for that window.",
            "score": per_week,
        })

    # 5. Too much of the work on two people
    team = sorted((t for t in s.get("team") or [] if t.get("msgs_30d")), key=lambda t: -t["msgs_30d"])
    total = sum(t["msgs_30d"] for t in team)
    if len(team) >= 3 and total:
        share = 100 * (team[0]["msgs_30d"] + team[1]["msgs_30d"]) / total
        if share >= 75:
            out.append({
                "id": "team-load",
                "title": "Spread the moderation load",
                "action": f"Get the quieter mods and reviewers posting daily so {team[0]['name']} and {team[1]['name']} aren't the whole team.",
                "why": f"{team[0]['name']} and {team[1]['name']} wrote {round(share)}% of all team messages in 30 days.",
                "expected": "Less burnout risk, and coverage that doesn't drop when either of them is away.",
                "watch": "Team and reviewers table: more names with messages in the last 14 days.",
                "score": round(share / 6),
            })

    # 6. Spam and scam signals building up
    fl = saf.get("flags_7d") or 0
    if fl >= 5:
        out.append({
            "id": "spam",
            "title": "Tighten spam and scam filters",
            "action": "Turn on Discord AutoMod for invite links and off-platform contact, and limit links from accounts under 7 days old.",
            "why": f"{fl} spam or scam signals are still visible from this week.",
            "expected": "Spam and scam signals back near zero.",
            "watch": "Spam and scam signals count.",
            "score": fl * 3,
        })
    return out


def pick(s, n=TOP_N):
    return sorted(candidates(s), key=lambda r: -r["score"])[:n]


if __name__ == "__main__":
    d = os.environ.get("DATA_DIR", "data/clipmarket")
    import sys
    s = json.load(open(os.path.join(d, "server_stats.json")))
    picks = {"generated_at": s.get("generated_at"), "recommendations": pick(s)}
    if "--write" in sys.argv:
        with open(os.path.join(d, "recommendations.json"), "w") as f:
            json.dump(picks, f, indent=1, ensure_ascii=False)
    print(json.dumps(picks, indent=1, ensure_ascii=False))
