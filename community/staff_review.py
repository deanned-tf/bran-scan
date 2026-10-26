"""One-off, free (no AI): raw material for reviewing a team member's presence and the server's bots.

Writes $OUT_DIR/review.json (uploaded as a short-lived workflow artifact, never committed):
  messages      every readable message: id, ts, channel, author, kind, text, reply_to, reactions, invoked_by
  integrations  installed bots/apps and who added them
  audit         recent bot-add and channel/role changes from the audit log (if the bot can read it)
"""
import json
import os

from community.discord_api import Discord, author_kind


def text_of(m):
    t = m.get("content") or ""
    for e in m.get("embeds") or []:
        t += " [embed] " + " | ".join(x for x in (e.get("title"), e.get("description")) if x)
        for f in e.get("fields") or []:
            t += f" | {f.get('name')}: {f.get('value')}"
    if m.get("attachments"):
        t += f" [{len(m['attachments'])} attachment(s)]"
    for c in m.get("components") or []:
        for b in c.get("components") or []:
            if b.get("label"):
                t += f" [button: {b['label']}]"
    return t[:1500]


def main():
    dc = Discord(os.environ["DISCORD_BOT_TOKEN"], os.environ["DISCORD_GUILD_ID"])
    roles, _ok, staff_names = dc.role_map()
    out = {"messages": [], "channels_unreadable": []}
    for cid, ch in dc.channels().items():
        msgs = dc.messages(cid)
        if msgs is None:
            out["channels_unreadable"].append(ch["_label"])
            continue
        for m in msgs:
            a = m["author"]
            im = m.get("interaction_metadata") or m.get("interaction") or {}
            out["messages"].append({
                "id": m["id"], "ts": m["timestamp"][:19], "ch": ch["_label"],
                "au": a["id"], "user": a.get("username"), "name": a.get("global_name") or a.get("username"),
                "kind": author_kind(m, roles, staff_names), "text": text_of(m),
                "reply_to": (m.get("message_reference") or {}).get("message_id"),
                "reactions": sum(r.get("count", 0) for r in m.get("reactions") or []),
                "type": m.get("type"),
                "invoked_by": (im.get("user") or {}).get("username"),
                "command": im.get("name"),
            })
    r = dc.get(f"/guilds/{dc.guild_id}/integrations")
    out["integrations"] = [{"name": i.get("name"), "type": i.get("type"), "enabled": i.get("enabled"),
                            "added_by": (i.get("user") or {}).get("username"),
                            "application": (i.get("application") or {}).get("description", "")[:300]}
                           for i in (r.json() if r.ok else [])]
    out["integrations_status"] = r.status_code
    audit = []
    for t in (28, 80, 10, 11, 12, 30, 31, 32):   # bot add, integration create, channel create/update/delete, role create/update/delete
        r = dc.get(f"/guilds/{dc.guild_id}/audit-logs", {"action_type": t, "limit": 100})
        if not r.ok:
            out["audit_status"] = r.status_code
            break
        body = r.json()
        users = {u["id"]: u.get("username") for u in body.get("users", [])}
        for e in body.get("audit_log_entries", []):
            audit.append({"action": t, "by": users.get(e.get("user_id")), "target": e.get("target_id"),
                          "changes": [c.get("key") for c in e.get("changes") or []],
                          "name": next((c.get("new_value") or c.get("old_value") for c in e.get("changes") or [] if c.get("key") == "name"), None)})
    out["audit"] = audit
    d = os.environ.get("OUT_DIR", "review_out")
    os.makedirs(d, exist_ok=True)
    json.dump(out, open(os.path.join(d, "review.json"), "w"), ensure_ascii=False)
    print(len(out["messages"]), "messages;", len(out["integrations"]), "integrations;", len(audit), "audit entries;",
          "unreadable:", out["channels_unreadable"])


if __name__ == "__main__":
    main()
