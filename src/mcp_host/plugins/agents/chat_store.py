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
_MSG_COLS = "id, channel, sender, text, mentions_json, reply_to, created_at, agent_id, extra_json"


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
            "channels": [("kind", f"TEXT NOT NULL DEFAULT '{CHANNEL_KIND}'")],
            "members": [("notify", "TEXT NOT NULL DEFAULT 'mentions'"), ("agent_id", "TEXT NOT NULL DEFAULT ''")],
            "messages": [("agent_id", "TEXT NOT NULL DEFAULT ''"), ("extra_json", "TEXT NOT NULL DEFAULT '{}'")],
        }
        for table, columns in additions.items():
            have = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
            for name, ddl in columns:
                if name not in have:
                    self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_members_agent ON members(agent_id)")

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

    def create_channel(self, channel: str, topic: str = "", kind: str = CHANNEL_KIND) -> dict[str, Any]:
        ch = normalize_channel(channel)
        clean_topic = (topic or "").strip()
        with self._cond:
            created = self._ensure_channel_row(ch, clean_topic, kind or CHANNEL_KIND)
            if not created and clean_topic:
                self._conn.execute("UPDATE channels SET topic = ? WHERE name = ?", (clean_topic, ch))
            self._conn.commit()
            row = self._conn.execute("SELECT name, topic, created_at, kind FROM channels WHERE name = ?", (ch,)).fetchone()
            res = {"name": row["name"], "topic": row["topic"], "created_at": row["created_at"], "kind": row["kind"],
                   "created": created}
            if created or clean_topic:
                self._emit_event("channel_changed", {"channel": ch})
        self._flush()
        return res

    def delete_channel(self, channel: str) -> bool:
        ch = normalize_channel(channel)
        if ch == "general":
            raise ValueError("The general channel cannot be deleted.")
        with self._cond:
            cur = self._conn.execute("DELETE FROM channels WHERE name = ?", (ch,))
            for table in ("members", "messages", "read_markers"):
                self._conn.execute(f"DELETE FROM {table} WHERE channel = ?", (ch,))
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
                SELECT c.name, c.topic, c.created_at, c.kind,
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
            cur = self._conn.execute(
                "INSERT INTO messages(channel, sender, text, mentions_json, reply_to, created_at, agent_id, extra_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (ch, s, clean_text, json.dumps(mentions), reply_to, now, agent_id or "", json.dumps(extra or {})),
            )
            msg_id = int(cur.lastrowid)
            self._conn.commit()
            msg = self._row_to_msg(self._conn.execute(f"SELECT {_MSG_COLS} FROM messages WHERE id = ?", (msg_id,)).fetchone())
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
        }
        if row["agent_id"]:
            msg["agent_id"] = row["agent_id"]
        try:  # open for extra fields (a future `attachments` list, ...)
            msg.update({k: v for k, v in json.loads(row["extra_json"] or "{}").items() if k not in msg})
        except ValueError:
            pass
        return msg

    def _max_id(self, channels: Iterable[str]) -> int:
        chans = list(channels)
        if not chans:
            return 0
        marks = ",".join("?" * len(chans))
        row = self._conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM messages WHERE channel IN ({marks})", chans).fetchone()
        return int(row[0])

    def read_messages(
        self, channel: str, since_id: int = 0, limit: int = 50, mention_handle: str | None = None
    ) -> dict[str, Any]:
        ch = normalize_channel(channel)
        if since_id < 0:
            raise ValueError("since_id must be >= 0.")
        if limit < 1 or limit > 500:
            raise ValueError("limit must be between 1 and 500.")
        target_handle = normalize_handle(mention_handle) if mention_handle else None
        with self._cond:
            if since_id == 0 and target_handle is None:  # latest `limit` messages for an initial backlog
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
        msgs = [self._row_to_msg(r) for r in rows]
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
                msgs = [self._row_to_msg(r) for r in rows]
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

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001
                pass
