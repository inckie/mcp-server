"""SQLite store for channels, members and messages (absorbed from the old agent_chat plugin).

Same schema and default DB file as before, so existing history loads. Newer columns are added by
`_migrate`. Events are queued while the lock is held and handed to `on_event` after it is released,
so a listener may call back into the store (or anywhere else) without lock-order trouble.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_MENTION_RE = re.compile(r"(?<![a-zA-Z0-9_])@([a-zA-Z0-9_-]{1,48})")
BROADCAST_HANDLES = frozenset({"all", "everyone", "channel"})
NOTIFY_MODES = ("mentions", "all", "none")
CHANNEL_KIND = "channel"
POD_KIND = "pod"
CHANNEL_KINDS = (CHANNEL_KIND, POD_KIND)
BOARD_KINDS = ("note", "data")
BOARD_STATUSES = ("open", "claimed", "done", "archived")
_MSG_COLS = "id, channel, sender, text, mentions_json, reply_to, created_at, agent_id, extra_json, thread_id"
_BOARD_COLS = ("id, pod, kind, title, note, uri, mime, size, tags_json, author, agent_id, created_at, updated_at, "
               "status, claimed_by, for_json, thread_id")


def default_db_path() -> Path:
    env_path = os.environ.get("AGENT_CHAT_DB_PATH", "").strip()
    if env_path:
        return Path(env_path)
    repo_root = Path(__file__).resolve().parents[4]
    return repo_root / ".data" / "agent_chat.db"


def normalize_channel(channel: str) -> str:
    if not isinstance(channel, str):
        raise ValueError("channel must be a string.")
    clean = channel.strip().lstrip("#").lower()
    if not _NAME_RE.match(clean):
        raise ValueError("channel must be 1-48 chars matching [a-z0-9_-], starting with a letter or digit.")
    return clean


def normalize_handle(handle: str) -> str:
    if not isinstance(handle, str):
        raise ValueError("handle must be a string.")
    clean = handle.strip().lstrip("@").lower()
    if not _NAME_RE.match(clean):
        raise ValueError("handle must be 1-48 chars matching [a-z0-9_-], starting with a letter or digit.")
    return clean


def handle_for_name(name: str) -> str:
    """Handle of an agent: its name lower-cased with anything outside [a-z0-9_-] turned into '-'."""
    slug = re.sub(r"[^a-z0-9_-]+", "-", (name or "").strip().lower()).strip("-_")[:48].strip("-_")
    return normalize_handle(slug)


def normalize_notify(notify: Any) -> str:
    notify = str(notify or "mentions").strip().lower()
    if notify not in NOTIFY_MODES:
        raise ValueError(f"notify must be one of {NOTIFY_MODES}")
    return notify


def extract_mentions(text: str) -> list[str]:
    seen: list[str] = []
    for match in _MENTION_RE.finditer(text):
        h = match.group(1).lower()
        if h not in seen:
            seen.append(h)
    return seen


def mentions_handle(mentions: Iterable[str], handle: str) -> bool:
    mentions = list(mentions)
    return handle in mentions or any(b in mentions for b in BROADCAST_HANDLES)


def normalize_handles(handles: Any) -> list[str]:
    """A list of handles (or one string) -> unique normalized handles."""
    if handles is None or handles == "":
        return []
    if isinstance(handles, str):
        handles = [handles]
    if not isinstance(handles, (list, tuple)):
        raise ValueError("for must be a list of handles")
    out: list[str] = []
    for h in handles:
        h = normalize_handle(str(h))
        if h not in out:
            out.append(h)
    return out


def normalize_tags(tags: Any) -> list[str]:
    if tags is None or tags == "":
        return []
    if isinstance(tags, str):
        tags = [t for t in re.split(r"[,\s]+", tags) if t]
    if not isinstance(tags, (list, tuple)):
        raise ValueError("tags must be a list of strings")
    out: list[str] = []
    for t in tags:
        t = str(t).strip().lstrip("#").lower()[:40]
        if t and t not in out:
            out.append(t)
    return out[:20]


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class AgentChatStore:
    """Thread-safe SQLite store + condition-variable wakeups for Slack-like channels."""

    def __init__(self, db_path: str | Path | None = None, on_event: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.on_event = on_event
        self._cond = threading.Condition(threading.RLock())
        self._closed = False
        self._outbox: list[dict[str, Any]] = []
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    # ---- schema ---------------------------------------------------------------------
    def _init_schema(self) -> None:
        with self._cond:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS channels (
                    name TEXT PRIMARY KEY,
                    topic TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS members (
                    channel TEXT NOT NULL,
                    handle TEXT NOT NULL,
                    project TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'online',
                    last_seen TEXT NOT NULL,
                    PRIMARY KEY (channel, handle)
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    text TEXT NOT NULL,
                    mentions_json TEXT NOT NULL,
                    reply_to INTEGER,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_chan_id ON messages(channel, id);
                CREATE TABLE IF NOT EXISTS read_markers (
                    channel TEXT PRIMARY KEY,
                    last_id INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS board_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pod TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    uri TEXT NOT NULL DEFAULT '',
                    mime TEXT NOT NULL DEFAULT '',
                    size INTEGER,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    author TEXT NOT NULL,
                    agent_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    claimed_by TEXT NOT NULL DEFAULT '',
                    for_json TEXT NOT NULL DEFAULT '[]',
                    thread_id INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_board_pod_id ON board_items(pod, id);
                """
            )
            self._migrate()
            self._conn.execute(
                "INSERT OR IGNORE INTO channels(name, topic, created_at) VALUES (?, ?, ?)",
                ("general", "Cross-project agent coordination channel", _utc_now_iso()),
            )
            self._conn.commit()

    def _migrate(self) -> None:
        """Add columns newer than the original agent_chat schema (idempotent)."""
        additions = {
            "channels": [("kind", f"TEXT NOT NULL DEFAULT '{CHANNEL_KIND}'"), ("goal", "TEXT NOT NULL DEFAULT ''"),
                         ("created_by", "TEXT NOT NULL DEFAULT ''")],
            "members": [("notify", "TEXT NOT NULL DEFAULT 'mentions'"), ("agent_id", "TEXT NOT NULL DEFAULT ''")],
            "messages": [("agent_id", "TEXT NOT NULL DEFAULT ''"), ("extra_json", "TEXT NOT NULL DEFAULT '{}'"),
                         ("thread_id", "INTEGER")],
        }
        added_thread = False
        for table, columns in additions.items():
            have = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
            for name, ddl in columns:
                if name not in have:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
                    added_thread = added_thread or (table, name) == ("messages", "thread_id")
        if added_thread:  # history from before threads: a reply joins the thread of its parent
            threads: dict[int, int] = {}
            for r in self._conn.execute("SELECT id, reply_to FROM messages ORDER BY id").fetchall():
                tid = threads.get(r["reply_to"], r["reply_to"]) if r["reply_to"] else r["id"]
                threads[r["id"]] = tid
                self._conn.execute("UPDATE messages SET thread_id = ? WHERE id = ?", (tid, r["id"]))
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_members_agent ON members(agent_id)")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages(channel, thread_id)")

    # ---- events ---------------------------------------------------------------------
    def _emit_event(self, event_type: str, payload: dict[str, Any]) -> None:
        """Queue an event (call with the lock held); `_flush` delivers it after the lock is released."""
        self._outbox.append({"type": event_type, **payload})
        self._cond.notify_all()

    def _flush(self) -> None:
        with self._cond:
            events, self._outbox = self._outbox, []
        if self.on_event is None:
            return
        for event in events:
            try:
                self.on_event(event)
            except Exception:  # noqa: BLE001 - a listener must never break the store
                pass

    # ---- channels -------------------------------------------------------------------
    def _ensure_channel_row(self, ch: str, topic: str = "", kind: str = CHANNEL_KIND) -> bool:
        cur = self._conn.execute(
            "INSERT OR IGNORE INTO channels(name, topic, created_at, kind) VALUES (?, ?, ?, ?)",
            (ch, topic.strip(), _utc_now_iso(), kind),
        )
        return cur.rowcount > 0

    def channel_exists(self, channel: str) -> bool:
        ch = normalize_channel(channel)
        with self._cond:
            return self._conn.execute("SELECT 1 FROM channels WHERE name = ?", (ch,)).fetchone() is not None

    def create_channel(
        self, channel: str, topic: str = "", kind: str = CHANNEL_KIND, goal: str | None = None, created_by: str = ""
    ) -> dict[str, Any]:
        """Create a channel or pod (or update the topic / pod goal). A regular channel cannot become a pod."""
        ch = normalize_channel(channel)
        clean_topic = (topic or "").strip()
        kind = (kind or CHANNEL_KIND).strip().lower()
        if kind not in CHANNEL_KINDS:
            raise ValueError(f"kind must be one of {CHANNEL_KINDS}")
        clean_goal = (goal or "").strip() if goal is not None else None
        with self._cond:
            existing = self._conn.execute("SELECT kind FROM channels WHERE name = ?", (ch,)).fetchone()
            if existing is not None and existing["kind"] != kind and kind == POD_KIND:
                raise ValueError(f"#{ch} already exists and is not a pod")
            created = self._ensure_channel_row(ch, clean_topic, kind)
            if created and kind == POD_KIND:
                self._conn.execute("UPDATE channels SET goal = ?, created_by = ? WHERE name = ?",
                                   (clean_goal or "", created_by or "", ch))
            elif not created:
                if clean_topic:
                    self._conn.execute("UPDATE channels SET topic = ? WHERE name = ?", (clean_topic, ch))
                if clean_goal is not None and existing["kind"] == POD_KIND:
                    self._conn.execute("UPDATE channels SET goal = ? WHERE name = ?", (clean_goal, ch))
            self._conn.commit()
            res = self._channel_row(ch)
            res["created"] = created
            if created or clean_topic or clean_goal is not None:
                self._emit_event("channel_changed", {"channel": ch})
        self._flush()
        return res

    def _channel_row(self, ch: str) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT name, topic, created_at, kind, goal, created_by FROM channels WHERE name = ?", (ch,)).fetchone()
        if row is None:
            raise KeyError(f"Unknown channel '{ch}'")
        return dict(row)

    def get_channel(self, channel: str) -> dict[str, Any]:
        ch = normalize_channel(channel)
        with self._cond:
            return self._channel_row(ch)

    def delete_channel(self, channel: str) -> bool:
        ch = normalize_channel(channel)
        if ch == "general":
            raise ValueError("The general channel cannot be deleted.")
        with self._cond:
            cur = self._conn.execute("DELETE FROM channels WHERE name = ?", (ch,))
            for table in ("members", "messages", "read_markers"):
                self._conn.execute(f"DELETE FROM {table} WHERE channel = ?", (ch,))
            self._conn.execute("DELETE FROM board_items WHERE pod = ?", (ch,))
            self._conn.commit()
            if cur.rowcount > 0:
                self._emit_event("channel_deleted", {"channel": ch})
        self._flush()
        return cur.rowcount > 0

    def list_channels(self, creator: str = "") -> list[dict[str, Any]]:
        """Channels with counts, `last_id` and `unread` (messages after the read marker not sent by `creator`)."""
        with self._cond:
            rows = self._conn.execute(
                """
                SELECT c.name, c.topic, c.created_at, c.kind, c.goal, c.created_by,
                       (SELECT COUNT(*) FROM board_items b WHERE b.pod = c.name) AS board_count,
                       (SELECT COUNT(*) FROM board_items b WHERE b.pod = c.name
                            AND b.status IN ('open', 'claimed')) AS open_items,
                       (SELECT COUNT(*) FROM members m WHERE m.channel = c.name) AS member_count,
                       (SELECT COUNT(*) FROM messages msg WHERE msg.channel = c.name) AS message_count,
                       COALESCE((SELECT MAX(msg.id) FROM messages msg WHERE msg.channel = c.name), 0) AS last_id,
                       (SELECT COUNT(*) FROM messages msg WHERE msg.channel = c.name AND msg.sender != ?
                            AND msg.id > COALESCE((SELECT last_id FROM read_markers r WHERE r.channel = c.name), 0)) AS unread
                FROM channels c
                ORDER BY CASE WHEN c.name = 'general' THEN 0 ELSE 1 END, c.name
                """,
                (creator,),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_read(self, channel: str, last_id: int) -> int:
        ch = normalize_channel(channel)
        with self._cond:
            self._conn.execute(
                "INSERT INTO read_markers(channel, last_id) VALUES (?, ?) "
                "ON CONFLICT(channel) DO UPDATE SET last_id = MAX(read_markers.last_id, excluded.last_id)",
                (ch, int(last_id)),
            )
            self._conn.commit()
            return int(self._conn.execute("SELECT last_id FROM read_markers WHERE channel = ?", (ch,)).fetchone()[0])

    # ---- members --------------------------------------------------------------------
    def join_channel(
        self,
        channel: str,
        handle: str,
        project: str = "",
        description: str = "",
        notify: str | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        ch = normalize_channel(channel)
        h = normalize_handle(handle)
        mode = normalize_notify(notify) if notify is not None else None
        now = _utc_now_iso()
        with self._cond:
            self._ensure_channel_row(ch)
            self._conn.execute(
                """
                INSERT INTO members(channel, handle, project, description, status, last_seen, notify, agent_id)
                VALUES (?, ?, ?, ?, 'online', ?, ?, ?)
                ON CONFLICT(channel, handle) DO UPDATE SET
                    project = CASE WHEN excluded.project != '' THEN excluded.project ELSE members.project END,
                    description = CASE WHEN excluded.description != '' THEN excluded.description ELSE members.description END,
                    notify = CASE WHEN ? THEN excluded.notify ELSE members.notify END,
                    agent_id = CASE WHEN excluded.agent_id != '' THEN excluded.agent_id ELSE members.agent_id END,
                    status = 'online',
                    last_seen = excluded.last_seen
                """,
                (ch, h, (project or "").strip(), (description or "").strip(), now, mode or "mentions", agent_id or "",
                 1 if mode else 0),
            )
            self._conn.commit()
            members = self.list_members(ch)
            self._emit_event("channel_changed", {"channel": ch})
        self._flush()
        return {"channel": ch, "handle": h, "members": members}

    def leave_channel(self, channel: str, handle: str) -> dict[str, Any]:
        ch = normalize_channel(channel)
        h = normalize_handle(handle)
        with self._cond:
            cur = self._conn.execute("DELETE FROM members WHERE channel = ? AND handle = ?", (ch, h))
            self._conn.commit()
            members = self.list_members(ch)
            if cur.rowcount > 0:
                self._emit_event("channel_changed", {"channel": ch})
        self._flush()
        return {"channel": ch, "handle": h, "removed": cur.rowcount > 0, "members": members}

    def remove_agent(self, agent_id: str) -> list[str]:
        """Drop every membership of an agent; returns the channels it left."""
        with self._cond:
            chans = [r[0] for r in self._conn.execute("SELECT channel FROM members WHERE agent_id = ?", (agent_id,))]
            self._conn.execute("DELETE FROM members WHERE agent_id = ?", (agent_id,))
            self._conn.commit()
            for ch in chans:
                self._emit_event("channel_changed", {"channel": ch})
        self._flush()
        return chans

    def list_members(self, channel: str) -> list[dict[str, Any]]:
        ch = normalize_channel(channel)
        with self._cond:
            rows = self._conn.execute(
                "SELECT handle, project, description, status, last_seen, notify, agent_id FROM members "
                "WHERE channel = ? ORDER BY handle",
                (ch,),
            ).fetchall()
            return [dict(r) for r in rows]

    def memberships(self, agent_id: str) -> list[dict[str, Any]]:
        with self._cond:
            rows = self._conn.execute(
                "SELECT channel, handle, notify FROM members WHERE agent_id = ? ORDER BY channel", (agent_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    # ---- messages -------------------------------------------------------------------
    def post_message(
        self,
        channel: str,
        sender: str,
        text: str,
        reply_to: int | None = None,
        agent_id: str = "",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ch = normalize_channel(channel)
        s = normalize_handle(sender)
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a non-empty string.")
        if reply_to is not None and (not isinstance(reply_to, int) or isinstance(reply_to, bool) or reply_to <= 0):
            raise ValueError("reply_to must be a positive integer message id or None.")
        clean_text = text.strip()
        mentions = extract_mentions(clean_text)
        now = _utc_now_iso()
        with self._cond:
            created = self._ensure_channel_row(ch)
            self._conn.execute(
                """
                INSERT INTO members(channel, handle, project, description, status, last_seen, agent_id)
                VALUES (?, ?, '', '', 'online', ?, ?)
                ON CONFLICT(channel, handle) DO UPDATE SET status = 'online', last_seen = excluded.last_seen
                """,
                (ch, s, now, agent_id or ""),
            )
            thread_id = None
            if reply_to is not None:
                parent = self._conn.execute("SELECT thread_id FROM messages WHERE id = ? AND channel = ?",
                                            (reply_to, ch)).fetchone()
                thread_id = (parent["thread_id"] if parent is not None else None) or reply_to
            cur = self._conn.execute(
                "INSERT INTO messages(channel, sender, text, mentions_json, reply_to, created_at, agent_id, extra_json, "
                "thread_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ch, s, clean_text, json.dumps(mentions), reply_to, now, agent_id or "", json.dumps(extra or {}),
                 thread_id),
            )
            msg_id = int(cur.lastrowid)
            if thread_id is None:
                self._conn.execute("UPDATE messages SET thread_id = ? WHERE id = ?", (msg_id, msg_id))
            self._conn.commit()
            msg = self._row_to_msg(self._conn.execute(f"SELECT {_MSG_COLS} FROM messages WHERE id = ?", (msg_id,)).fetchone())
            self._with_reply_counts([msg])
            if created:
                self._emit_event("channel_changed", {"channel": ch})
            self._emit_event("message_posted", {"channel": ch, "message": msg})
        self._flush()
        return msg

    @staticmethod
    def _row_to_msg(row: sqlite3.Row) -> dict[str, Any]:
        msg: dict[str, Any] = {
            "id": row["id"],
            "channel": row["channel"],
            "sender": row["sender"],
            "text": row["text"],
            "mentions": json.loads(row["mentions_json"] or "[]"),
            "reply_to": row["reply_to"],
            "created_at": row["created_at"],
            "thread_id": row["thread_id"] or row["id"],
        }
        if row["agent_id"]:
            msg["agent_id"] = row["agent_id"]
        try:  # open for extra fields (a future `attachments` list, ...)
            msg.update({k: v for k, v in json.loads(row["extra_json"] or "{}").items() if k not in msg})
        except ValueError:
            pass
        return msg

    def _with_reply_counts(self, msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Thread roots get `reply_count` and `last_reply_at` (call with the lock held)."""
        roots = [m["id"] for m in msgs if m["thread_id"] == m["id"]]
        stats: dict[int, sqlite3.Row] = {}
        if roots:
            marks = ",".join("?" * len(roots))
            stats = {r["thread_id"]: r for r in self._conn.execute(
                f"SELECT thread_id, COUNT(*) AS n, MAX(created_at) AS last FROM messages "
                f"WHERE thread_id IN ({marks}) AND id != thread_id GROUP BY thread_id", roots)}
        for m in msgs:
            if m["thread_id"] == m["id"]:
                st = stats.get(m["id"])
                m["reply_count"] = int(st["n"]) if st else 0
                m["last_reply_at"] = st["last"] if st else None
        return msgs

    def _max_id(self, channels: Iterable[str]) -> int:
        chans = list(channels)
        if not chans:
            return 0
        marks = ",".join("?" * len(chans))
        row = self._conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM messages WHERE channel IN ({marks})", chans).fetchone()
        return int(row[0])

    def read_messages(
        self, channel: str, since_id: int = 0, limit: int = 50, mention_handle: str | None = None,
        thread_id: int | None = None,
    ) -> dict[str, Any]:
        ch = normalize_channel(channel)
        if since_id < 0:
            raise ValueError("since_id must be >= 0.")
        if limit < 1 or limit > 500:
            raise ValueError("limit must be between 1 and 500.")
        target_handle = normalize_handle(mention_handle) if mention_handle else None
        with self._cond:
            if thread_id is not None:  # one thread: its root and replies, oldest first
                rows = self._conn.execute(
                    f"SELECT {_MSG_COLS} FROM messages WHERE channel = ? AND thread_id = ? AND id > ? ORDER BY id ASC LIMIT ?",
                    (ch, int(thread_id), since_id, limit)).fetchall()
            elif since_id == 0 and target_handle is None:  # latest `limit` messages for an initial backlog
                rows = self._conn.execute(
                    f"SELECT * FROM (SELECT {_MSG_COLS} FROM messages WHERE channel = ? ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
                    (ch, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    f"SELECT {_MSG_COLS} FROM messages WHERE channel = ? AND id > ? ORDER BY id ASC LIMIT 500",
                    (ch, since_id),
                ).fetchall()
            max_id = self._max_id([ch])
            msgs = self._with_reply_counts([self._row_to_msg(r) for r in rows])
        if target_handle:
            msgs = [m for m in msgs if m["sender"] != target_handle and mentions_handle(m["mentions"], target_handle)][-limit:]
        return {"channel": ch, "since_id": since_id,
                "last_id": msgs[-1]["id"] if msgs else max(since_id, max_id), "messages": msgs}

    def wait_for_messages(
        self, channel: str, handle: str, since_id: int = 0, timeout_sec: float = 25, only_mentions: bool = True
    ) -> dict[str, Any]:
        """Long-poll one channel for messages from others (to `handle` only when only_mentions)."""
        ch, h = normalize_channel(channel), normalize_handle(handle)
        result = self.wait_new({ch: (h, only_mentions)}, since_id, timeout_sec, mark_listening=True)
        return {**result, "channel": ch, "handle": h}

    def wait_new(
        self,
        scope: dict[str, tuple[str, bool]],
        since_id: int = 0,
        timeout_sec: float = 25,
        mark_listening: bool = False,
    ) -> dict[str, Any]:
        """Wait for messages with id > since_id in the channels of `scope` ({channel: (my handle, only_mentions)}).

        Message ids are global, so one cursor serves all channels. Never returns my own messages.
        """
        if since_id < 0:
            raise ValueError("since_id must be >= 0.")
        deadline = time.monotonic() + max(0.05, min(300.0, float(timeout_sec)))
        chans = list(scope)
        with self._cond:
            if mark_listening:
                for ch, (h, _) in scope.items():
                    self._conn.execute("UPDATE members SET status = 'listening', last_seen = ? WHERE channel = ? AND handle = ?",
                                       (_utc_now_iso(), ch, h))
                self._conn.commit()
            while not self._closed and chans:
                marks = ",".join("?" * len(chans))
                rows = self._conn.execute(
                    f"SELECT {_MSG_COLS} FROM messages WHERE channel IN ({marks}) AND id > ? ORDER BY id ASC LIMIT 200",
                    (*chans, since_id),
                ).fetchall()
                msgs = self._with_reply_counts([self._row_to_msg(r) for r in rows])
                matched = [
                    m for m in msgs
                    if m["sender"] != scope[m["channel"]][0]
                    and (not scope[m["channel"]][1] or mentions_handle(m["mentions"], scope[m["channel"]][0]))
                ]
                if matched:
                    return {"timed_out": False, "last_id": msgs[-1]["id"], "messages": matched}
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {"timed_out": True, "last_id": max(since_id, self._max_id(chans)), "messages": []}
                self._cond.wait(timeout=min(remaining, 15.0))
        return {"timed_out": True, "closed": True, "last_id": since_id, "messages": []}

    # ---- blackboard -----------------------------------------------------------------
    def _require_pod(self, pod: str) -> str:
        ch = normalize_channel(pod)
        row = self._conn.execute("SELECT kind FROM channels WHERE name = ?", (ch,)).fetchone()
        if row is None:
            raise KeyError(f"Unknown pod '{ch}'")
        if row["kind"] != POD_KIND:
            raise ValueError(f"#{ch} is a channel, not a pod")
        return ch

    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> dict[str, Any]:
        item = {
            "id": row["id"], "pod": row["pod"], "kind": row["kind"], "title": row["title"], "note": row["note"],
            "uri": row["uri"], "mime": row["mime"], "size": row["size"], "tags": json.loads(row["tags_json"] or "[]"),
            "author": row["author"], "created_at": row["created_at"], "updated_at": row["updated_at"],
            "status": row["status"], "claimed_by": row["claimed_by"], "for": json.loads(row["for_json"] or "[]"),
            "thread_id": row["thread_id"],
        }
        if row["agent_id"]:
            item["agent_id"] = row["agent_id"]
        return item

    def add_board_item(
        self, pod: str, kind: str, author: str, title: str = "", note: str = "", uri: str = "", mime: str = "",
        size: int | None = None, tags: Any = None, for_: Any = None, agent_id: str = "",
    ) -> dict[str, Any]:
        a = normalize_handle(author)
        if kind not in BOARD_KINDS:
            raise ValueError(f"kind must be one of {BOARD_KINDS}")
        title, note = (title or "").strip(), (note or "").strip()
        if len(title) > 200:
            raise ValueError("title must be at most 200 characters.")
        if len(note) > 20000:
            raise ValueError("note must be at most 20000 characters.")
        if kind == "note" and not note:
            raise ValueError("A note item needs text.")
        if kind == "data" and (not title or not note or not uri):
            raise ValueError("A data item needs a title, a note (what it is, format, size, who it is for) and a uri.")
        clean_tags, clean_for = normalize_tags(tags), normalize_handles(for_)
        now = _utc_now_iso()
        with self._cond:
            ch = self._require_pod(pod)
            cur = self._conn.execute(
                "INSERT INTO board_items(pod, kind, title, note, uri, mime, size, tags_json, author, agent_id, created_at, "
                "updated_at, for_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ch, kind, title, note, uri or "", mime or "", size, json.dumps(clean_tags), a, agent_id or "", now, now,
                 json.dumps(clean_for)))
            self._conn.commit()
            item = self.get_board_item(int(cur.lastrowid))
            self._emit_event("board_item", {"pod": ch, "item": item})
        self._flush()
        return item

    def get_board_item(self, item_id: int) -> dict[str, Any]:
        with self._cond:
            row = self._conn.execute(f"SELECT {_BOARD_COLS} FROM board_items WHERE id = ?", (int(item_id),)).fetchone()
            if row is None:
                raise KeyError(f"Unknown board item {item_id}")
            return self._row_to_item(row)

    def list_board_items(
        self, pod: str, since_id: int = 0, kind: str = "", status: str = "", tag: str = "", limit: int = 50
    ) -> dict[str, Any]:
        if limit < 1 or limit > 500:
            raise ValueError("limit must be between 1 and 500.")
        for value, allowed, label in ((kind, BOARD_KINDS, "kind"), (status, BOARD_STATUSES, "status")):
            if value and value not in allowed:
                raise ValueError(f"{label} must be one of {allowed}")
        clean_tag = normalize_tags(tag)[0] if tag else ""
        with self._cond:
            ch = self._require_pod(pod)
            rows = self._conn.execute(
                f"SELECT {_BOARD_COLS} FROM board_items WHERE pod = ? AND id > ? ORDER BY id ASC", (ch, int(since_id))
            ).fetchall()
            max_id = self._conn.execute("SELECT COALESCE(MAX(id), 0) FROM board_items WHERE pod = ?", (ch,)).fetchone()[0]
        items = [self._row_to_item(r) for r in rows]
        items = [i for i in items if (not kind or i["kind"] == kind) and (not status or i["status"] == status)
                 and (not clean_tag or clean_tag in i["tags"])]
        last_id = int(max_id)
        if int(since_id) == 0:
            items = items[-limit:]  # the latest `limit` for a first look
        elif len(items) > limit:
            items = items[:limit]
            last_id = items[-1]["id"]  # more to come: continue from here
        return {"pod": ch, "items": items, "last_id": last_id}

    def update_board_item(
        self, item_id: int, status: str | None = None, note: str | None = None, tags: Any = None,
        title: str | None = None, claimed_by: str | None = None,
    ) -> dict[str, Any]:
        if status is not None and status not in BOARD_STATUSES:
            raise ValueError(f"status must be one of {BOARD_STATUSES}")
        if note is not None and len(note) > 20000:
            raise ValueError("note must be at most 20000 characters.")
        if title is not None and len(title) > 200:
            raise ValueError("title must be at most 200 characters.")
        sets: list[str] = []
        args: list[Any] = []
        for col, val in (("status", status), ("note", None if note is None else note.strip()),
                         ("title", None if title is None else title.strip()), ("claimed_by", claimed_by),
                         ("tags_json", None if tags is None else json.dumps(normalize_tags(tags)))):
            if val is not None:
                sets.append(f"{col} = ?")
                args.append(val)
        with self._cond:
            before = self.get_board_item(item_id)
            if sets:
                sets.append("updated_at = ?")
                args += [_utc_now_iso(), int(item_id)]
                self._conn.execute(f"UPDATE board_items SET {', '.join(sets)} WHERE id = ?", args)
                self._conn.commit()
            item = self.get_board_item(item_id)
            if item != before:
                self._emit_event("board_item_updated", {"pod": item["pod"], "item": item})
        self._flush()
        return item

    def set_item_thread(self, item_id: int, thread_id: int) -> dict[str, Any]:
        with self._cond:
            self._conn.execute("UPDATE board_items SET thread_id = ? WHERE id = ?", (int(thread_id), int(item_id)))
            self._conn.commit()
            item = self.get_board_item(item_id)
            self._emit_event("board_item_updated", {"pod": item["pod"], "item": item})
        self._flush()
        return item

    def delete_board_item(self, item_id: int) -> dict[str, Any]:
        with self._cond:
            item = self.get_board_item(item_id)
            self._conn.execute("DELETE FROM board_items WHERE id = ?", (int(item_id),))
            self._conn.commit()
            self._emit_event("board_item_deleted", {"pod": item["pod"], "item": item})
        self._flush()
        return item

    def board_uri_in_use(self, uri: str) -> bool:
        with self._cond:
            return self._conn.execute("SELECT 1 FROM board_items WHERE uri = ?", (uri,)).fetchone() is not None

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001
                pass
