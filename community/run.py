"""
Community-dashboard labeling job.

  python -m community.run sample    # themes + label the last 14 days (direct API, cents)
  python -m community.run backfill  # label the whole history (Batch API, half price)
  python -m community.run nightly   # label only what's new since the last run
  python -m community.run relabel   # re-label the last RELABEL_DAYS (default 30) with the
                                    # current prompt, overwriting those labels (direct API)
  python -m community.run tickets   # one-time: label the last TICKET_DAYS (default 90) of
                                    # private ticket threads (Mava), once Bran can see them

Labels are saved to data/labels/YYYY-MM.jsonl (one line per message: who, when, where,
and the labels; full text is kept only for messages marked as good example quotes).
"""

import glob
import json
import os
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from community import labeler
from community.discord_api import Discord, author_kind, snowflake_from_ms

DATA = os.environ.get("DATA_DIR", "data")  # each server keeps its own folder
LABEL_DIR = os.path.join(DATA, "labels")
STATE = os.path.join(DATA, "state.json")
THEMES = os.path.join(DATA, "themes.json")
PRICE = {"direct": (2.0, 10.0), "batch": (1.0, 5.0)}   # Sonnet 5.5 per million tokens


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)


def fetch(dc, after_ids=None, since_ms=None, only_private=False):
    """Messages per channel. after_ids: {channel_id: last_seen_id}."""
    channels = dc.channels()
    out = {}
    for cid, ch in channels.items():
        if only_private and cid not in dc.private_ids:
            continue
        after = (after_ids or {}).get(cid) or (snowflake_from_ms(since_ms) if since_ms else None)
        msgs = dc.messages(cid, after_id=after)
        if msgs:
            out[cid] = (ch["_label"], msgs)
    return out


def records(per_channel, labels, roles, staff_names, private_ids=()):
    recs = []
    for cid, (label, msgs) in per_channel.items():
        ticket = cid in private_ids
        for m in msgs:
            lab = labels.get(m["id"], {})
            rec = {
                "id": m["id"], "ch": label, "cid": cid, "ts": m["timestamp"][:19],
                "au": m["author"]["id"],
                "name": m["author"].get("global_name") or m["author"].get("username"),
                "kind": author_kind(m, roles, staff_names),
                "chars": len(m.get("content") or ""),
            }
            ref = (m.get("message_reference") or {}).get("message_id")
            if ref:
                rec["reply_to"] = ref
            rec.update(lab)
            if ticket:
                rec["src"] = "ticket"   # private support thread: never keep raw text
            elif lab.get("quote"):
                rec["text"] = (m.get("content") or "")[:240]
            if m["id"] not in labels and rec["kind"] in ("member", "staff", "mod", "ai_support"):
                rec["unlabeled"] = True
            recs.append(rec)
    return recs


def write_labels(recs, directory=LABEL_DIR):
    by_month = defaultdict(list)
    for r in recs:
        by_month[r["ts"][:7]].append(r)
    os.makedirs(directory, exist_ok=True)
    for month, new in by_month.items():
        path = os.path.join(directory, f"{month}.jsonl")
        existing = {}
        if os.path.exists(path):
            with open(path) as f:
                for line in f:
                    r = json.loads(line)
                    existing[r["id"]] = r
        for r in new:
            prev = existing.get(r["id"])
            if r.get("unlabeled") and prev and not prev.get("unlabeled"):
                continue   # a failed request (rate limit, no credit) never wipes an earlier label
            existing[r["id"]] = r
        with open(path, "w") as f:
            for r in sorted(existing.values(), key=lambda r: int(r["id"])):
                f.write(json.dumps(r, ensure_ascii=False) + "\n")


def cost(usage, mode):
    p_in, p_out = PRICE[mode]
    return round(usage[0] / 1e6 * p_in + usage[1] / 1e6 * p_out, 2)


def summary(lines):
    text = "\n".join(lines)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text + "\n")


def main(mode):
    started = time.time()
    dc = Discord(os.environ["DISCORD_BOT_TOKEN"], os.environ["DISCORD_GUILD_ID"])
    roles, members_ok, staff_names = dc.role_map()
    print(f"Staff/mod accounts found: {len(roles)} (member list readable: {members_ok})", flush=True)
    client = labeler.client()
    state = load_json(STATE, {"last_id": {}})

    resume_id = os.environ.get("BATCH_ID", "").strip()
    resume_batch = None
    if mode in ("resume", "fast") and resume_id:
        resume_batch = client.messages.batches.retrieve(resume_id)

    if mode == "nightly":
        per_channel = fetch(dc, after_ids=state["last_id"],
                            since_ms=(time.time() - 3 * 86400) * 1000)
    elif mode == "tickets":
        days = int(os.environ.get("TICKET_DAYS", "90"))
        per_channel = fetch(dc, after_ids=state["last_id"],
                            since_ms=(time.time() - days * 86400) * 1000, only_private=True)
        print(f"Private ticket threads visible: {len(dc.private_ids)}", flush=True)
    elif mode in ("relabel", "sample"):
        days = int(os.environ.get("RELABEL_DAYS" if mode == "relabel" else "SAMPLE_DAYS",
                                  "30" if mode == "relabel" else "14"))
        per_channel = fetch(dc, since_ms=(time.time() - days * 86400) * 1000)
    else:
        per_channel = fetch(dc)
    if dc.private_meta:
        # Open/closed state of every ticket thread Bran can see (no message text).
        tickets = load_json(os.path.join(DATA, "tickets.json"), {})
        tickets.update(dc.private_meta)
        save_json(os.path.join(DATA, "tickets.json"), tickets)
    all_msgs = [m for _, ms in per_channel.values() for m in ms]
    print(f"Fetched {len(all_msgs):,} messages from {len(per_channel)} channels", flush=True)

    themes = load_json(THEMES, None)
    if themes is None or (mode == "sample" and os.environ.get("REDISCOVER_THEMES")):
        themes = labeler.discover_themes(client, all_msgs)
        save_json(THEMES, themes)
        print("Themes:\n" + "\n".join(f"  {t['id']} {t['name']}" for t in themes), flush=True)

    kinds = {m["id"]: author_kind(m, roles, staff_names) for m in all_msgs}

    if mode == "resume":
        # Rebuild exactly the work that was submitted: only messages that existed then.
        created = resume_batch.created_at.astimezone(timezone.utc).isoformat()
        per_channel = {cid: (lab, [m for m in ms if m["timestamp"] < created])
                       for cid, (lab, ms) in per_channel.items()}
        per_channel = {k: v for k, v in per_channel.items() if v[1]}

    chunks = []
    for cid, (lab, ms) in per_channel.items():
        chunks += labeler.build_chunks(lab, ms, kinds)
    n_msgs = sum(len(ms) for _, ms in per_channel.values())
    print(f"Labeling {n_msgs:,} messages in {len(chunks)} requests", flush=True)

    if mode == "resume":
        c = resume_batch.request_counts
        submitted = c.processing + c.succeeded + c.errored + c.canceled + c.expired
        if submitted != len(chunks):
            raise SystemExit(f"Batch {resume_id} has {submitted} requests but the rebuilt work has "
                             f"{len(chunks)}; not reusing it (would mislabel messages).")
        labels, usage = labeler.collect_batch(client, resume_id, chunks)
        price_mode = "batch"
    elif mode == "fast":
        if resume_batch and resume_batch.processing_status != "ended":
            client.messages.batches.cancel(resume_id)
            print(f"Canceled queued batch {resume_id} (unprocessed requests are not billed)", flush=True)
        labels, usage = labeler.label_direct(client, chunks, themes, workers=6)
        price_mode = "direct"
    elif mode == "backfill":
        labels, usage = labeler.label_batch(client, chunks, themes)
        price_mode = "batch"
    else:
        labels, usage = labeler.label_direct(client, chunks, themes)
        price_mode = "direct"

    recs = records(per_channel, labels, roles, staff_names, dc.private_ids)
    if mode == "sample":
        write_labels(recs, os.path.join(DATA, "sample_labels"))
    else:
        write_labels(recs)
        for cid, (_, ms) in per_channel.items():
            if ms:
                state["last_id"][cid] = ms[-1]["id"]
        state["last_run"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        save_json(STATE, state)

    unl = sum(1 for r in recs if r.get("unlabeled"))
    summary([
        f"## Community labeling: {mode}",
        f"- Messages labeled: **{len(labels):,}** of {n_msgs:,} ({unl:,} people's messages left unlabeled)",
        f"- Staff/mod accounts recognised: {len(roles)} (member list readable: {members_ok})",
        f"- Claude usage: {usage[0]:,} input / {usage[1]:,} output tokens, **about ${cost(usage, price_mode)}**",
        f"- Runtime: {round((time.time() - started) / 60, 1)} min",
    ])


if __name__ == "__main__":
    import traceback
    try:
        main(sys.argv[1] if len(sys.argv) > 1 else "nightly")
        if os.path.exists(os.path.join(DATA, "last_error.txt")):
            os.remove(os.path.join(DATA, "last_error.txt"))
    except BaseException:
        os.makedirs(DATA, exist_ok=True)
        with open(os.path.join(DATA, "last_error.txt"), "w") as f:
            f.write(datetime.now(timezone.utc).isoformat() + "\n" + traceback.format_exc())
        raise
