from __future__ import annotations

import datetime as dt
import json
import os
import queue
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_MENTION_RE = re.compile(r"(?<![a-zA-Z0-9_])@([a-zA-Z0-9_-]{1,48})")
_BROADCAST_HANDLES = frozenset({"all", "everyone", "channel"})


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
        raise ValueError(
            "channel must be 1-48 chars matching [a-z0-9_-], starting with a letter or digit."
        )
    return clean


def normalize_handle(handle: str) -> str:
    if not isinstance(handle, str):
        raise ValueError("handle must be a string.")
    clean = handle.strip().lstrip("@").lower()
    if not _NAME_RE.match(clean):
        raise ValueError(
            "handle must be 1-48 chars matching [a-z0-9_-], starting with a letter or digit."
        )
    return clean


def extract_mentions(text: str) -> list[str]:
    seen: list[str] = []
    for match in _MENTION_RE.finditer(text):
        h = match.group(1).lower()
        if h not in seen:
            seen.append(h)
    return seen


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class AgentChatStore:
    """Thread-safe SQLite store + condition-variable pub/sub for Slack-like agent channels."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._cond = threading.Condition(threading.RLock())
        self._closed = False
        self._sse_subscribers: list[queue.Queue[dict[str, Any] | None]] = []

        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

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
                CREATE INDEX IF NOT EXISTS idx_messages_chan_id
                    ON messages(channel, id);
                """
            )
            now = _utc_now_iso()
            self._conn.execute(
                "INSERT OR IGNORE INTO channels(name, topic, created_at) VALUES (?, ?, ?)",
                ("general", "Cross-project agent coordination channel", now),
            )
            self._conn.commit()

    def _emit_event(self, event_type: str, payload: dict[str, Any]) -> None:
        event = {"type": event_type, "timestamp": _utc_now_iso(), **payload}
        for q in list(self._sse_subscribers):
            try:
                q.put_nowait(event)
            except Exception:
                pass
        self._cond.notify_all()

    def subscribe_events(self) -> queue.Queue[dict[str, Any] | None]:
        q: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=256)
        with self._cond:
            self._sse_subscribers.append(q)
        return q

    def unsubscribe_events(self, q: queue.Queue[dict[str, Any] | None]) -> None:
        with self._cond:
            if q in self._sse_subscribers:
                self._sse_subscribers.remove(q)

    def _ensure_channel_row(self, ch: str, topic: str = "") -> bool:
        now = _utc_now_iso()
        cur = self._conn.execute(
            "INSERT OR IGNORE INTO channels(name, topic, created_at) VALUES (?, ?, ?)",
            (ch, topic.strip(), now),
        )
        return cur.rowcount > 0

    def create_channel(self, channel: str, topic: str = "") -> dict[str, Any]:
        ch = normalize_channel(channel)
        clean_topic = (topic or "").strip()
        with self._cond:
            created = self._ensure_channel_row(ch, clean_topic)
            if not created and clean_topic:
                self._conn.execute(
                    "UPDATE channels SET topic = ? WHERE name = ?",
                    (clean_topic, ch),
                )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT name, topic, created_at FROM channels WHERE name = ?", (ch,)
            ).fetchone()
            res = {"name": row["name"], "topic": row["topic"], "created_at": row["created_at"], "created": created}
            if created or clean_topic:
                self._emit_event("channel_created", {"channel": res})
            return res

    def list_channels(self) -> list[dict[str, Any]]:
        with self._cond:
            rows = self._conn.execute(
                """
                SELECT c.name, c.topic, c.created_at,
                       (SELECT COUNT(*) FROM members m WHERE m.channel = c.name) AS member_count,
                       (SELECT COUNT(*) FROM messages msg WHERE msg.channel = c.name) AS message_count,
                       COALESCE((SELECT MAX(msg.id) FROM messages msg WHERE msg.channel = c.name), 0) AS last_id
                FROM channels c
                ORDER BY CASE WHEN c.name = 'general' THEN 0 ELSE 1 END, c.name
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def join_channel(
        self,
        channel: str,
        handle: str,
        project: str = "",
        description: str = "",
    ) -> dict[str, Any]:
        ch = normalize_channel(channel)
        h = normalize_handle(handle)
        now = _utc_now_iso()
        with self._cond:
            created = self._ensure_channel_row(ch)
            self._conn.execute(
                """
                INSERT INTO members(channel, handle, project, description, status, last_seen)
                VALUES (?, ?, ?, ?, 'online', ?)
                ON CONFLICT(channel, handle) DO UPDATE SET
                    project = CASE WHEN excluded.project != '' THEN excluded.project ELSE members.project END,
                    description = CASE WHEN excluded.description != '' THEN excluded.description ELSE members.description END,
                    status = 'online',
                    last_seen = excluded.last_seen
                """,
                (ch, h, (project or "").strip(), (description or "").strip(), now),
            )
            self._conn.commit()
            if created:
                ch_row = self._conn.execute(
                    "SELECT name, topic, created_at FROM channels WHERE name = ?", (ch,)
                ).fetchone()
                self._emit_event("channel_created", {"channel": dict(ch_row)})
            members = self.list_members(ch)
            self._emit_event("member_joined", {"channel": ch, "handle": h, "members": members})
            return {
                "channel": ch,
                "handle": h,
                "members": members,
            }

    def leave_channel(self, channel: str, handle: str) -> dict[str, Any]:
        ch = normalize_channel(channel)
        h = normalize_handle(handle)
        with self._cond:
            cur = self._conn.execute(
                "DELETE FROM members WHERE channel = ? AND handle = ?", (ch, h)
            )
            self._conn.commit()
            members = self.list_members(ch)
            if cur.rowcount > 0:
                self._emit_event("member_left", {"channel": ch, "handle": h, "members": members})
            return {"channel": ch, "handle": h, "removed": cur.rowcount > 0, "members": members}

    def list_members(self, channel: str) -> list[dict[str, Any]]:
        ch = normalize_channel(channel)
        with self._cond:
            rows = self._conn.execute(
                """
                SELECT handle, project, description, status, last_seen
                FROM members WHERE channel = ?
                ORDER BY handle
                """,
                (ch,),
            ).fetchall()
            return [dict(r) for r in rows]

    def post_message(
        self,
        channel: str,
        sender: str,
        text: str,
        reply_to: int | None = None,
    ) -> dict[str, Any]:
        ch = normalize_channel(channel)
        s = normalize_handle(sender)
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text must be a non-empty string.")
        if reply_to is not None and (not isinstance(reply_to, int) or reply_to <= 0):
            raise ValueError("reply_to must be a positive integer message id or None.")

        clean_text = text.strip()
        mentions = extract_mentions(clean_text)
        now = _utc_now_iso()

        with self._cond:
            created = self._ensure_channel_row(ch)
            self._conn.execute(
                """
                INSERT INTO members(channel, handle, project, description, status, last_seen)
                VALUES (?, ?, '', '', 'online', ?)
                ON CONFLICT(channel, handle) DO UPDATE SET
                    status = 'online',
                    last_seen = excluded.last_seen
                """,
                (ch, s, now),
            )
            cur = self._conn.execute(
                """
                INSERT INTO messages(channel, sender, text, mentions_json, reply_to, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (ch, s, clean_text, json.dumps(mentions), reply_to, now),
            )
            msg_id = int(cur.lastrowid)
            self._conn.commit()
            msg = {
                "id": msg_id,
                "channel": ch,
                "sender": s,
                "text": clean_text,
                "mentions": mentions,
                "reply_to": reply_to,
                "created_at": now,
            }
            if created:
                ch_row = self._conn.execute(
                    "SELECT name, topic, created_at FROM channels WHERE name = ?", (ch,)
                ).fetchone()
                self._emit_event("channel_created", {"channel": dict(ch_row)})
            self._emit_event("message_posted", {"channel": ch, "message": msg})
            return msg

    @staticmethod
    def _row_to_msg(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "channel": row["channel"],
            "sender": row["sender"],
            "text": row["text"],
            "mentions": json.loads(row["mentions_json"] or "[]"),
            "reply_to": row["reply_to"],
            "created_at": row["created_at"],
        }

    def read_messages(
        self,
        channel: str,
        since_id: int = 0,
        limit: int = 50,
        mention_handle: str | None = None,
    ) -> dict[str, Any]:
        ch = normalize_channel(channel)
        if since_id < 0:
            raise ValueError("since_id must be >= 0.")
        if limit < 1 or limit > 500:
            raise ValueError("limit must be between 1 and 500.")
        target_handle = normalize_handle(mention_handle) if mention_handle else None

        with self._cond:
            if since_id == 0 and target_handle is None:
                # Latest `limit` messages when fetching initial backlog
                rows = self._conn.execute(
                    """
                    SELECT * FROM (
                        SELECT id, channel, sender, text, mentions_json, reply_to, created_at
                        FROM messages
                        WHERE channel = ?
                        ORDER BY id DESC
                        LIMIT ?
                    ) ORDER BY id ASC
                    """,
                    (ch, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT id, channel, sender, text, mentions_json, reply_to, created_at
                    FROM messages
                    WHERE channel = ? AND id > ?
                    ORDER BY id ASC
                    LIMIT 500
                    """,
                    (ch, since_id),
                ).fetchall()

            last_row = self._conn.execute(
                "SELECT COALESCE(MAX(id), 0) AS max_id FROM messages WHERE channel = ?",
                (ch,),
            ).fetchone()
            max_id = int(last_row["max_id"]) if last_row else 0

        msgs = [self._row_to_msg(r) for r in rows]
        if target_handle:
            msgs = [
                m
                for m in msgs
                if m["sender"] != target_handle
                and (
                    target_handle in m["mentions"]
                    or any(b in m["mentions"] for b in _BROADCAST_HANDLES)
                )
            ][-limit:]

        return {
            "channel": ch,
            "since_id": since_id,
            "last_id": msgs[-1]["id"] if msgs else max(since_id, max_id),
            "messages": msgs,
        }

    def wait_for_messages(
        self,
        channel: str,
        handle: str,
        since_id: int = 0,
        timeout_sec: int = 240,
        only_mentions: bool = True,
    ) -> dict[str, Any]:
        ch = normalize_channel(channel)
        h = normalize_handle(handle)
        if since_id < 0:
            raise ValueError("since_id must be >= 0.")
        timeout_clamped = max(1, min(300, int(timeout_sec)))
        deadline = time.monotonic() + timeout_clamped

        with self._cond:
            self._conn.execute(
                "UPDATE members SET status = 'listening', last_seen = ? WHERE channel = ? AND handle = ?",
                (_utc_now_iso(), ch, h),
            )
            self._conn.commit()

            while not self._closed:
                rows = self._conn.execute(
                    """
                    SELECT id, channel, sender, text, mentions_json, reply_to, created_at
                    FROM messages
                    WHERE channel = ? AND id > ?
                    ORDER BY id ASC
                    LIMIT 200
                    """,
                    (ch, since_id),
                ).fetchall()
                msgs = [self._row_to_msg(r) for r in rows]
                if only_mentions:
                    matched = [
                        m
                        for m in msgs
                        if m["sender"] != h
                        and (h in m["mentions"] or any(b in m["mentions"] for b in _BROADCAST_HANDLES))
                    ]
                else:
                    matched = [m for m in msgs if m["sender"] != h]

                if matched:
                    return {
                        "timed_out": False,
                        "channel": ch,
                        "handle": h,
                        "last_id": msgs[-1]["id"],
                        "messages": matched,
                    }

                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    last_row = self._conn.execute(
                        "SELECT COALESCE(MAX(id), 0) AS max_id FROM messages WHERE channel = ?",
                        (ch,),
                    ).fetchone()
                    max_id = max(since_id, int(last_row["max_id"]) if last_row else 0)
                    return {
                        "timed_out": True,
                        "channel": ch,
                        "handle": h,
                        "last_id": max_id,
                        "messages": [],
                    }
                self._cond.wait(timeout=min(remaining, 15.0))

        return {
            "timed_out": True,
            "closed": True,
            "channel": ch,
            "handle": h,
            "last_id": since_id,
            "messages": [],
        }

    def close(self) -> None:
        with self._cond:
            self._closed = True
            for q in list(self._sse_subscribers):
                try:
                    q.put_nowait(None)
                except Exception:
                    pass
            self._sse_subscribers.clear()
            self._cond.notify_all()
            try:
                self._conn.close()
            except Exception:
                pass
