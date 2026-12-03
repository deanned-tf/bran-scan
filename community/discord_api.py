"""Small Discord REST helpers shared by the community-dashboard jobs."""

import os
import time

import requests

API = "https://discord.com/api/v10"
DISCORD_EPOCH_MS = 1420070400000
MESSAGE_CHANNEL_TYPES = {0, 5}
THREAD_PARENT_TYPES = {0, 5, 15, 16}
THREAD_TYPES = {10, 11, 12}

# Who counts as staff / volunteer moderators / AI support. Role names are
# matched case-insensitively; override with comma-separated env vars.
DEFAULT_STAFF_ROLES = ["Admin", "Payment Manager", "Support Administrator", "Support Admin",
                       "Reports Manager", "Founder's Badge", "Viral Tasks", "Developer"]
DEFAULT_MOD_ROLES = ["Moderator"]
DEFAULT_STAFF_USERNAMES = ["senshi"]
AI_SUPPORT_BOTS = ["mava"]


def _env_list(name, default):
    raw = os.environ.get(name, "").strip()
    return [x.strip().lower() for x in raw.split(",") if x.strip()] if raw else [x.lower() for x in default]


class Discord:
    def __init__(self, token, guild_id):
        self.headers = {"Authorization": f"Bot {token}"}
        self.guild_id = guild_id
        self.private_ids = set()   # private threads seen by channels(): Mava support tickets
        self.private_meta = {}

    def get(self, path, params=None):
        # Retry rate limits (429), Discord server hiccups (5xx) and network
        # timeouts with a growing wait, so one slow reply doesn't fail the run.
        r = None
        for attempt in range(8):
            try:
                r = requests.get(API + path, headers=self.headers, params=params, timeout=30)
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
                if attempt == 7:
                    raise
                time.sleep(min(2 ** attempt, 30))
                continue
            if r.status_code == 429:
                time.sleep(float(r.json().get("retry_after", 1)) + 0.25)
                continue
            if r.status_code >= 500 and attempt < 7:
                time.sleep(min(2 ** attempt, 30))
                continue
            return r
        r.raise_for_status()
        return r

    # ---- channels ----
    def channels(self):
        """Every readable text channel and thread (active + archived public)."""
        r = self.get(f"/guilds/{self.guild_id}/channels")
        r.raise_for_status()
        allc = r.json()
        by_id = {c["id"]: c for c in allc}
        out = {c["id"]: c for c in allc if c["type"] in MESSAGE_CHANNEL_TYPES}
        parents = [c["id"] for c in allc if c["type"] in THREAD_PARENT_TYPES]
        r = self.get(f"/guilds/{self.guild_id}/threads/active")
        if r.ok:
            for th in r.json().get("threads", []):
                if th["type"] in THREAD_TYPES:
                    out[th["id"]] = th
        for pid in parents:
            kinds = ["public"]
            if by_id[pid]["type"] == 0:
                # Private threads (Mava tickets) are only listed when the bot has
                # Manage Threads + Read Message History on the channel; a 403 just skips them.
                kinds.append("private")
            for kind in kinds:
                before = None
                while True:
                    params = {"limit": 100, **({"before": before} if before else {})}
                    r = self.get(f"/channels/{pid}/threads/archived/{kind}", params)
                    if not r.ok:
                        break
                    body = r.json()
                    ths = body.get("threads", [])
                    for th in ths:
                        out[th["id"]] = th
                    if not body.get("has_more") or not ths:
                        break
                    before = ths[-1]["thread_metadata"]["archive_timestamp"]
        for c in out.values():
            c["_label"] = self.label(c, by_id)
        self.private_ids = {cid for cid, c in out.items() if c["type"] == 12}
        self.private_meta = {cid: {"name": c.get("name"), "parent": c.get("parent_id"),
                                   "archived": bool((c.get("thread_metadata") or {}).get("archived")),
                                   "locked": bool((c.get("thread_metadata") or {}).get("locked")),
                                   "archived_at": (c.get("thread_metadata") or {}).get("archive_timestamp"),
                                   "last_message_id": c.get("last_message_id"),
                                   "messages": c.get("message_count")}
                             for cid, c in out.items() if c["type"] == 12}
        return out

    @staticmethod
    def label(c, by_id):
        name = c.get("name", c["id"])
        if c["type"] in THREAD_TYPES:
            parent = by_id.get(c.get("parent_id"), {})
            return f"{parent.get('name', 'thread')} > {name}"
        return name

    # ---- messages ----
    def messages(self, channel_id, after_id=None, before_id=None):
        """All messages in a channel between two snowflakes, oldest first. None if unreadable."""
        out, cursor = [], before_id
        while True:
            params = {"limit": 100, **({"before": cursor} if cursor else {})}
            r = self.get(f"/channels/{channel_id}/messages", params)
            if r.status_code in (403, 404):
                return None
            r.raise_for_status()
            batch = r.json()
            if not batch:
                break
            stop = False
            for m in batch:
                if after_id and int(m["id"]) <= int(after_id):
                    stop = True
                    continue
                out.append(m)
            cursor = batch[-1]["id"]
            if stop or len(batch) < 100:
                break
        return sorted(out, key=lambda m: int(m["id"]))

    # ---- people ----
    def role_map(self):
        """user_id -> 'staff' | 'mod'. Needs the Server Members Intent; falls back to usernames."""
        staff_roles = set(_env_list("STAFF_ROLES", DEFAULT_STAFF_ROLES))
        mod_roles = set(_env_list("MOD_ROLES", DEFAULT_MOD_ROLES))
        staff_names = set(_env_list("STAFF_USERNAMES", DEFAULT_STAFF_USERNAMES))
        r = self.get(f"/guilds/{self.guild_id}/roles")
        r.raise_for_status()
        role_names = {ro["id"]: ro["name"].lower() for ro in r.json()}
        roles, members_ok, after = {}, True, "0"
        while True:
            r = self.get(f"/guilds/{self.guild_id}/members", {"limit": 1000, "after": after})
            if r.status_code == 403:
                members_ok = False
                break
            r.raise_for_status()
            batch = r.json()
            for mem in batch:
                names = {role_names.get(x, "") for x in mem.get("roles", [])}
                u = mem["user"]
                if names & staff_roles or u.get("username", "").lower() in staff_names:
                    roles[u["id"]] = "staff"
                elif names & mod_roles:
                    roles[u["id"]] = "mod"
            if len(batch) < 1000:
                break
            after = batch[-1]["user"]["id"]
        return roles, members_ok, staff_names


def author_kind(msg, roles, staff_names):
    a = msg["author"]
    if a.get("bot"):
        return "ai_support" if a.get("username", "").lower() in AI_SUPPORT_BOTS else "bot"
    if a["id"] in roles:
        return roles[a["id"]]
    if a.get("username", "").lower() in staff_names:
        return "staff"
    return "member"


def snowflake_from_ms(ms):
    return str(int(ms - DISCORD_EPOCH_MS) << 22)
