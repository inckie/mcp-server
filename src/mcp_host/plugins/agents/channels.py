"""ChannelService: the only way the manager (and everything above it) touches channels.

Wraps the SQLite chat store with agent identity, membership, delivery of channel messages to agents
as user messages, and the per-agent rate cap. Keep it the single entry point: the next phase
(collaboration pods: a channel plus a blackboard of data items) extends this class and the
`kind` column of channels, and messages may already carry extra fields (e.g. `attachments`).
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp_host.plugins.agents.chat_store import (
    AgentChatStore,
    handle_for_name,
    mentions_handle,
    normalize_channel,
    normalize_handle,
    normalize_notify,
)

if TYPE_CHECKING:
    from mcp_host.plugins.agents.manager import Agent, AgentManager

RATE_LIMIT = 20  # deliveries per agent per window
RATE_WINDOW = 60.0
MAX_AGENT_WAIT = 25.0
_DELIVERABLE = ("starting", "idle", "working", "waiting_approval")


def creator_handle() -> str:
    return normalize_handle(os.environ.get("AGENTS_CREATOR_HANDLE", "") or "you")


class ChannelService:
    def __init__(self, manager: "AgentManager", db_path: str | Path | None = None) -> None:
        self._m = manager
        self.rate_limit = RATE_LIMIT
        self.rate_window = RATE_WINDOW
        self.creator = creator_handle()
        self._rate_lock = threading.Lock()
        self._sent: dict[str, deque[float]] = {}
        self._suppressed: dict[str, dict[str, int]] = {}
        self._timers: dict[str, threading.Timer] = {}
        self.store = AgentChatStore(db_path, on_event=self._on_store_event)

    def close(self) -> None:
        with self._rate_lock:
            for timer in self._timers.values():
                timer.cancel()
            self._timers.clear()
        self.store.close()

    # ---- identity -------------------------------------------------------------------
    @staticmethod
    def handle_of(agent: "Agent") -> str:
        return handle_for_name(agent.name)

    def check_name(self, name: str, exclude_id: str = "") -> str:
        """Validate an agent name (usable as a handle, not the creator's, unique); returns the handle."""
        handle = handle_for_name(name)
        if handle == self.creator:
            raise ValueError(f"'{name}' is reserved for the creator")
        for other in list(self._m._agents.values()):
            if other.id != exclude_id and other.name.strip().lower() == name.strip().lower():
                raise ValueError(f"An agent named '{name}' already exists")
            if other.id != exclude_id and handle_for_name(other.name) == handle:
                raise ValueError(f"Agent name '{name}' clashes with '{other.name}' (same chat handle '{handle}')")
        return handle

    # ---- views ----------------------------------------------------------------------
    @staticmethod
    def _public_member(m: dict[str, Any]) -> dict[str, Any]:
        out = {"handle": m["handle"], "notify": m["notify"]}
        if m.get("agent_id"):
            out["agent_id"] = m["agent_id"]
        return out

    def members(self, channel: str) -> list[dict[str, Any]]:
        return [self._public_member(m) for m in self.store.list_members(channel)]

    def state(self) -> list[dict[str, Any]]:
        """[{name, topic, kind, members:[{handle, agent_id?, notify}], last_id, unread}]"""
        out = []
        for ch in self.store.list_channels(self.creator):
            out.append({"name": ch["name"], "topic": ch["topic"], "kind": ch["kind"], "members": self.members(ch["name"]),
                        "last_id": ch["last_id"], "unread": ch["unread"]})
        return out

    def channels_of(self, agent_id: str) -> list[str]:
        return [m["channel"] for m in self.store.memberships(agent_id)]

    def messages(self, channel: str, since_id: int = 0, limit: int = 200) -> dict[str, Any]:
        self._require_channel(channel)
        res = self.store.read_messages(channel, since_id=since_id, limit=max(1, min(int(limit), 500)))
        return {"channel": res["channel"], "messages": res["messages"], "last_id": res["last_id"]}

    def _require_channel(self, channel: str) -> str:
        ch = normalize_channel(channel)
        if not self.store.channel_exists(ch):
            raise KeyError(f"Unknown channel '{ch}'")
        return ch

    # ---- creator / admin operations -----------------------------------------------------
    def create_channel(self, name: str, topic: str = "") -> dict[str, Any]:
        return self.store.create_channel(name, topic)

    def delete_channel(self, name: str) -> bool:
        self._require_channel(name)
        return self.store.delete_channel(name)

    def post_as_creator(self, channel: str, text: str, reply_to: int | None = None) -> dict[str, Any]:
        ch = self._require_channel(channel)
        return self.store.post_message(ch, self.creator, text, reply_to)

    def mark_read(self, channel: str, last_id: int) -> dict[str, Any]:
        ch = self._require_channel(channel)
        marker = self.store.mark_read(ch, last_id)
        self._m.bump()
        return {"channel": ch, "last_read": marker}

    def add_agent(self, agent_id: str, channel: str, notify: str = "mentions") -> dict[str, Any]:
        agent = self._m.get(agent_id)
        return self.store.join_channel(channel, self.handle_of(agent), notify=normalize_notify(notify), agent_id=agent.id)

    def remove_agent(self, agent_id: str, channel: str) -> dict[str, Any]:
        agent = self._m.get(agent_id)
        return self.store.leave_channel(channel, self.handle_of(agent))

    def forget_agent(self, agent_id: str) -> None:
        self.store.remove_agent(agent_id)
        with self._rate_lock:
            self._sent.pop(agent_id, None)
            self._suppressed.pop(agent_id, None)
            timer = self._timers.pop(agent_id, None)
        if timer:
            timer.cancel()

    @staticmethod
    def parse_channel_specs(channels: Any) -> list[tuple[str, str]]:
        """[name | {name, notify}] -> [(channel, notify)], validated."""
        out: list[tuple[str, str]] = []
        for entry in channels or []:
            if isinstance(entry, str):
                name, notify = entry, "mentions"
            elif isinstance(entry, dict):
                name, notify = entry.get("name", ""), entry.get("notify") or "mentions"
            else:
                raise ValueError("each channel must be a name or {name, notify}")
            out.append((normalize_channel(name), normalize_notify(notify)))
        return out

    # ---- agent-facing operations (identity bound to the agent) -------------------------
    def _membership(self, agent: "Agent", channel: str) -> tuple[str, dict[str, Any]]:
        ch = normalize_channel(channel)
        for m in self.store.memberships(agent.id):
            if m["channel"] == ch:
                return ch, m
        raise ValueError(f"You are not a member of #{ch}. Ask the creator to add you, or use chat_join if allowed.")

    def agent_list(self, agent: "Agent") -> dict[str, Any]:
        mine = {m["channel"] for m in self.store.memberships(agent.id)}
        channels = [{**c, "member": c["name"] in mine} for c in self.state()]
        return {"you": self.handle_of(agent), "creator": self.creator, "channels": channels,
                "your_channels": sorted(mine)}

    def agent_read(self, agent: "Agent", channel: str, since_id: int = 0, limit: int = 50) -> dict[str, Any]:
        ch, _ = self._membership(agent, channel)
        res = self.store.read_messages(ch, since_id=max(int(since_id), 0), limit=max(1, min(int(limit), 500)))
        return {"channel": ch, "messages": res["messages"], "last_id": res["last_id"]}

    def agent_post(self, agent: "Agent", channel: str, text: str, reply_to: int | None = None) -> dict[str, Any]:
        ch, _ = self._membership(agent, channel)
        msg = self.store.post_message(ch, self.handle_of(agent), text, reply_to, agent_id=agent.id)
        return {"posted": True, "message": msg}

    def agent_wait(self, agent: "Agent", channel: str = "", since_id: int = 0, timeout_sec: float = 25) -> dict[str, Any]:
        mine = self.store.memberships(agent.id)
        if channel:
            ch, _ = self._membership(agent, channel)
            mine = [m for m in mine if m["channel"] == ch]
        scope = {m["channel"]: (m["handle"], m["notify"] != "all") for m in mine}
        return self.store.wait_new(scope, max(int(since_id), 0), min(float(timeout_sec), MAX_AGENT_WAIT))

    def agent_join(self, agent: "Agent", channel: str) -> dict[str, Any]:
        ch = self._require_channel(channel)
        return self.store.join_channel(ch, self.handle_of(agent), notify="mentions", agent_id=agent.id)

    def agent_leave(self, agent: "Agent", channel: str) -> dict[str, Any]:
        self._membership(agent, channel)
        return self.store.leave_channel(channel, self.handle_of(agent))

    # ---- store events -> bus, delivery -------------------------------------------------------
    def _on_store_event(self, event: dict[str, Any]) -> None:
        kind = event["type"]
        if kind == "message_posted":
            self._m._emit({"type": "channel_message", "channel": event["channel"], "message": event["message"]})
            self._deliver(event["message"])
        elif kind == "channel_changed":
            ch = event["channel"]
            try:
                members = self.members(ch)
            except Exception:  # noqa: BLE001 - channel vanished meanwhile
                return
            self._m._emit({"type": "channel_members", "channel": ch, "members": members})
        elif kind == "channel_deleted":
            self._m._emit({"type": "channel_deleted", "channel": event["channel"]})
        self._m.bump()

    def _deliver(self, msg: dict[str, Any]) -> None:
        ch = msg["channel"]
        for member in self.store.list_members(ch):
            aid = member["agent_id"]
            if not aid or msg.get("agent_id") == aid or msg["sender"] == member["handle"]:
                continue  # never to the sender itself
            mode = member["notify"]
            if mode == "none" or (mode == "mentions" and not mentions_handle(msg["mentions"], member["handle"])):
                continue
            agent = self._m._agents.get(aid)
            if agent is None or agent.status not in _DELIVERABLE:
                continue
            if not self._allow(aid, ch):
                continue
            mine = ", ".join(f"#{c}" for c in self.channels_of(aid))
            text = f"[#{ch}] {msg['sender']}: {msg['text']}\n(message id {msg['id']}; reply with chat_post; your channels: {mine})"
            try:
                self._m.send_message(aid, text)
            except (ValueError, KeyError):
                pass

    def _allow(self, agent_id: str, channel: str) -> bool:
        now = time.monotonic()
        with self._rate_lock:
            sent = self._sent.setdefault(agent_id, deque())
            while sent and now - sent[0] > self.rate_window:
                sent.popleft()
            if len(sent) < self.rate_limit:
                sent.append(now)
                return True
            counts = self._suppressed.setdefault(agent_id, {})
            counts[channel] = counts.get(channel, 0) + 1
            if agent_id not in self._timers:
                timer = threading.Timer(max(self.rate_window - (now - sent[0]), 0.0) + 0.05, self._flush_suppressed, (agent_id,))
                timer.daemon = True
                self._timers[agent_id] = timer
                timer.start()
            return False

    def _flush_suppressed(self, agent_id: str) -> None:
        with self._rate_lock:
            counts = self._suppressed.pop(agent_id, {})
            self._timers.pop(agent_id, None)
        for channel, n in counts.items():
            try:
                self._m.send_message(
                    agent_id, f"[#{channel}] {n} more message{'s' if n != 1 else ''} in #{channel} were not delivered "
                              f"(rate limit); use chat_read to catch up.")
            except (ValueError, KeyError):
                pass
