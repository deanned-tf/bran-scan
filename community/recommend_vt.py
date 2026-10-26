"""Free, no AI: picks the top recommendations for the Viral Tasks Community Pulse dashboard.

Same approach as community/recommend.py (ClipMarket): each candidate is a rule over the
dashboard numbers with a stable id, so a recommendation ticked off on the dashboard keeps
its tick while it's still showing. Candidates are scored in "members affected per week"
and the top 2 are kept.

  python -m community.recommend_vt [data/dashboard.json]   # prints the picks as JSON
"""
import json
import sys

TOP_N = 2
WEEK = 7 / 30   # 30-day counts -> per week
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _hour(h):
    return f"{h % 12 or 12} {'PM' if h >= 12 else 'AM'}"


def _coverage_gap(grid):
    """The stretch of the day (4-9 hours, all days together) where getting the team-reply
    rate up to the rest-of-day level would answer the most extra questions."""
    hours = [{"questions": 0, "no_team_reply": 0, "team_msgs": 0} for _ in range(24)]
    for c in grid:
        for k in hours[c["hour"]]:
            hours[c["hour"]][k] += c.get(k) or 0
    best = None
    for n in range(4, 10):
        for i in range(24):
            idx = {(i + k) % 24 for k in range(n)}
            block = [hours[h] for h in idx]
            rest = [hours[h] for h in range(24) if h not in idx]
            qb, qr = sum(h["questions"] for h in block), sum(h["questions"] for h in rest)
            if not qb or not qr:
                continue
            ab = qb - sum(h["no_team_reply"] for h in block)
            ar = qr - sum(h["no_team_reply"] for h in rest)
            gain = qb * ar / qr - ab
            if not best or gain > best["gain"]:
                best = {"gain": gain, "start": i, "hours": n, "q": qb, "rate": 100 * ab / qb,
                        "rest": 100 * ar / qr, "team_msgs": sum(h["team_msgs"] for h in block)}
    return best


def _unanswered(sup, t):
    x = (sup.get("by_type") or {}).get(t) or {}
    return round((x.get("count") or 0) * (x.get("unanswered") or 0) / 100)


def candidates(d):
    w = (d.get("windows") or {}).get("30d") or {}
    sup, pulse = w.get("support") or {}, w.get("pulse") or {}
    out = []

    # 1. Account / payout questions that only the team can answer, left without a reply
    acc = _unanswered(sup, "account")
    if acc * WEEK >= 3:
        out.append({
            "id": "account-followups",
            "title": "Reply to every account and payout question",
            "action": "Have someone on the team sweep the public channels twice a day for \"check my account / payout / ticket\" "
                      "messages and reply with the status, or point the member to a ticket. Pin one message saying where "
                      "account issues go and how long they take.",
            "why": f"{acc} member questions in the last 30 days needed an account lookup and got no reply from anyone. "
                   "These are members with a real problem waiting on the team.",
            "expected": f"About {round(acc * WEEK)} fewer unanswered questions a week, and fewer repeat \"any update?\" posts.",
            "watch": "Decision 1: \"Needs an account lookup\" unanswered share goes down.",
            "score": round(acc * WEEK),
        })

    # 2. Repeat FAQs left without a reply
    faq = _unanswered(sup, "faq")
    if faq * WEEK >= 3:
        top = [g["label"] for g in (d.get("recurring_questions") or [])[:3]]
        out.append({
            "id": "faq-answers",
            "title": "Answer the repeat questions once, for good",
            "action": "Pin short answers to the top repeat questions" + (f" ({'; '.join(top)})" if top else "") +
                      " and have the team reply with a link to them. Feed the same answers to Mava.",
            "why": f"{faq} questions in the last 30 days could have been answered from the FAQ or docs but got no reply.",
            "expected": f"About {round(faq * WEEK)} fewer unanswered questions a week, and less team time spent repeating answers.",
            "watch": "Decision 1: \"Answerable from FAQ or docs\" unanswered share goes down.",
            "score": round(faq * WEEK),
        })

    # 3. Questions needing judgment (disputes, upset members) left without a reply
    jd = _unanswered(sup, "judgment")
    if jd * WEEK >= 2:
        out.append({
            "id": "judgment-escalation",
            "title": "Make sure disputes reach a person",
            "action": "Give members one place to raise disputes and complaints (a ticket button or a #support channel), and "
                      "name one person per shift who owns them. Target: a human reply within a few hours.",
            "why": f"{jd} questions in the last 30 days needed human judgment (disputes, upset members, edge cases) and got no reply.",
            "expected": "Fewer public complaints in chat, and upset members heard before they leave.",
            "watch": "Decision 1: \"Needs human judgment\" unanswered share goes down.",
            # Upset members cost more than a missed FAQ, so they count double.
            "score": round(jd * WEEK * 2),
        })

    # 4. The weakest stretch of the day
    gap = _coverage_gap(d.get("coverage_week") or [])
    if gap and gap["gain"] * 7 / (d.get("coverage_week_days") or 30) >= 2:
        days = d.get("coverage_week_days") or 30
        per_week = round(gap["gain"] * 7 / days)
        end = (gap["start"] + gap["hours"]) % 24
        out.append({
            "id": "coverage-gap",
            "title": f"Cover {_hour(gap['start'])} to {_hour(end)} Manila",
            "action": f"Put someone from the team on shift from {_hour(gap['start'])} to {_hour(end)}, when the team is mostly offline.",
            "why": f"In that window only {round(gap['rate'])}% of member questions get a team reply, vs {round(gap['rest'])}% the rest "
                   f"of the day ({gap['team_msgs']:,} team messages in {d.get('coverage_week_days') or 30} days against {gap['q']:,} member questions).",
            "expected": f"About {per_week} more questions a week answered by the team.",
            "watch": "The day-by-hour heatmap: \"Questions without a team reply\" gets lighter in that window.",
            "score": per_week,
        })

    # 5. A product area most members are unhappy about
    for a in d.get("product_90d") or []:
        neg = round((a.get("mentions") or 0) * (a.get("negative") or 0) / 100)
        if (a.get("negative") or 0) >= 40 and neg >= 30:
            out.append({
                "id": f"product-{a['area'].lower().replace(' ', '-').replace('&', 'and')}",
                "title": f"Get ahead of frustration about {a['area'].lower()}",
                "action": f"Post a short weekly update on {a['area'].lower()} (what's normal, what's delayed and why, what's being fixed) "
                          "in #announcements and pin it, so members get the answer before they ask.",
                "why": f"{a['negative']}% of {a['mentions']:,} member messages about {a['area'].lower()} in the last 90 days were negative.",
                "expected": f"Fewer complaints and \"is it just me?\" questions about {a['area'].lower()}.",
                "watch": f"Decision 2: the negative share for {a['area']} goes down.",
                "score": round(neg / 13),   # 90 days -> per week
            })
            break

    # 6. Activity falling fast
    act = pulse.get("active_members") or {}
    if (act.get("change") or 0) <= -25 and act.get("value"):
        before = round(act["value"] / (1 + act["change"] / 100))
        lost = before - act["value"]
        out.append({
            "id": "activity-drop",
            "title": "Win back the members who went quiet",
            "action": "DM the regulars listed under \"Gone quiet\" with a personal note and a new task or campaign, "
                      "and post something worth replying to (a new campaign, a payout milestone, a Q&A).",
            "why": f"Active members fell {abs(act['change'])}% in the last 30 days ({act['value']} vs {before}).",
            "expected": "Active members back toward last month's level; the regulars are the ones who answer others' questions.",
            "watch": "Active members tile, and the \"Gone quiet\" list shrinking.",
            "score": round(lost * WEEK),
        })
    return out


def pick(d, n=TOP_N):
    return sorted(candidates(d), key=lambda r: -r["score"])[:n]


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "data/dashboard.json"
    print(json.dumps(pick(json.load(open(path))), indent=1, ensure_ascii=False))
