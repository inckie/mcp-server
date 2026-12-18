"""ChannelService: the only way the manager (and everything above it) touches channels.

Wraps the SQLite chat store with agent identity, membership, delivery of channel messages to agents
as user messages, and the per-agent rate cap. Keep it the single entry point. Collaboration pods
(a channel of kind "pod" with a goal and a blackboard of notes and data items, see providers.py for
the URI handles) live here too.
"""
from __future__ import annotations

import os
import shutil
import threading
import time
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp_host.plugins.agents.chat_store import (
    POD_KIND,
    AgentChatStore,
    extract_mentions,
    handle_for_name,
    mentions_handle,
    normalize_channel,
    normalize_handle,
    normalize_notify,
)
from mcp_host.plugins.agents.policy import granted_dirs
from mcp_host.plugins.agents.providers import (
    AccessDenied,
    Providers,
    ProviderError,
    Reader,
    decode_content,
    guess_mime,
    read_slice,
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
    def __init__(
        self,
        manager: "AgentManager",
        db_path: str | Path | None = None,
        pod_data_dir: str | Path | None = None,
        pod_max_bytes: int | None = None,
    ) -> None:
        self._m = manager
        self.rate_limit = RATE_LIMIT
        self.rate_window = RATE_WINDOW
        self.creator = creator_handle()
        self._rate_lock = threading.Lock()
        self._sent: dict[str, deque[float]] = {}
        self._suppressed: dict[str, dict[str, int]] = {}
        self._timers: dict[str, threading.Timer] = {}
        self.providers = Providers(pod_data_dir, pod_max_bytes)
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
        """[{name, topic, kind, goal, created_by, members:[{handle, agent_id?, notify}], last_id, unread,
        board_count, open_items}]; open_items counts board items that are open or claimed."""
        out = []
        for ch in self.store.list_channels(self.creator):
            out.append({"name": ch["name"], "topic": ch["topic"], "kind": ch["kind"], "goal": ch["goal"],
                        "created_by": ch["created_by"], "members": self.members(ch["name"]),
                        "last_id": ch["last_id"], "unread": ch["unread"], "board_count": ch["board_count"],
                        "open_items": ch["open_items"]})
        return out

    def channels_of(self, agent_id: str) -> list[str]:
        return [m["channel"] for m in self.store.memberships(agent_id)]

    def messages(self, channel: str, since_id: int = 0, limit: int = 200, thread_id: int | None = None) -> dict[str, Any]:
        self._require_channel(channel)
        res = self.store.read_messages(channel, since_id=since_id, limit=max(1, min(int(limit), 500)),
                                       thread_id=thread_id)
        return {"channel": res["channel"], "messages": res["messages"], "last_id": res["last_id"]}

    def _require_channel(self, channel: str) -> str:
        ch = normalize_channel(channel)
        if not self.store.channel_exists(ch):
            raise KeyError(f"Unknown channel '{ch}'")
        return ch

    # ---- creator / admin operations -----------------------------------------------------
    def create_channel(self, name: str, topic: str = "", kind: str = "channel", goal: str | None = None) -> dict[str, Any]:
        if kind == POD_KIND:
            return self.create_pod(name, goal or "", topic=topic)["pod"]
        return self.store.create_channel(name, topic)

    def delete_channel(self, name: str) -> bool:
        self._require_channel(name)
        deleted = self.store.delete_channel(name)
        if deleted:
            self.providers.pods.delete_pod(normalize_channel(name))
        return deleted

    def _resolve_agent(self, spec: Any) -> tuple["Agent", str]:
        """A pod member spec (agent id, name or handle, or {agent|name|id, notify}) -> (agent, notify)."""
        notify = "mentions"
        if isinstance(spec, dict):
            notify = spec.get("notify") or "mentions"
            spec = spec.get("agent") or spec.get("agent_id") or spec.get("id") or spec.get("name") or ""
        key = str(spec).strip()
        agents = list(self._m._agents.values())
        for a in agents:
            if a.id == key:
                return a, normalize_notify(notify)
        for a in agents:
            if a.name.strip().lower() == key.lower() or handle_for_name(a.name) == key.lstrip("@").lower():
                return a, normalize_notify(notify)
        raise KeyError(f"Unknown agent '{key}'")

    def create_pod(self, name: str, goal: str = "", members: Any = None, topic: str = "") -> dict[str, Any]:
        """Create a pod (or update the goal of an existing one) and add the given agents as members."""
        pod = self.store.create_channel(name, topic, POD_KIND, goal, self.creator)
        if pod["created"]:
            self.store.join_channel(pod["name"], self.creator, notify="none")
        for spec in members or []:
            agent, notify = self._resolve_agent(spec)
            self.add_agent(agent.id, pod["name"], notify)
        return {"pod": self.store.get_channel(pod["name"]) | {"created": pod["created"]},
                "members": self.members(pod["name"])}

    def set_goal(self, pod: str, goal: str) -> dict[str, Any]:
        self._require_pod(pod)
        return self.store.create_channel(pod, "", POD_KIND, goal)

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

    def agent_read(self, agent: "Agent", channel: str, since_id: int = 0, limit: int = 50,
                   thread_id: int | None = None) -> dict[str, Any]:
        ch, _ = self._membership(agent, channel)
        res = self.store.read_messages(ch, since_id=max(int(since_id), 0), limit=max(1, min(int(limit), 500)),
                                       thread_id=thread_id)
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
        elif kind in ("board_item", "board_item_updated", "board_item_deleted"):
            self._m._emit({"type": kind, "pod": event["pod"], "item": event["item"]})
            if kind == "board_item":  # status changes are events only
                self._deliver_item(event["item"])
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
        tid = msg.get("thread_id")
        if tid and tid != msg["id"]:  # a reply in a thread
            where = f"#{msg['channel']} \u203a thread {tid}"
            foot = f"message id {msg['id']} in thread {tid}; reply with chat_post(reply_to={tid})"
        else:
            where, foot = f"#{msg['channel']}", f"message id {msg['id']}; reply with chat_post"
        self._deliver_to_members(msg["channel"], msg["sender"], msg.get("agent_id"), msg["mentions"],
                                 f"[{where}] {msg['sender']}: {msg['text']}", foot)

    def _deliver_item(self, item: dict[str, Any]) -> None:
        title = f' "{item["title"]}"' if item["title"] else ""
        uri = f" ({item['uri']})" if item["uri"] else ""
        head = f"[#{item['pod']} board] {item['author']} posted {item['kind']} #{item['id']}{title}: {item['note']}{uri}"
        mentions = list(dict.fromkeys([*item["for"], *extract_mentions(item["note"])]))
        self._deliver_to_members(item["pod"], item["author"], item.get("agent_id"), mentions, head,
                                 f"board item {item['id']}; use board_read, board_fetch, board_update")

    def _deliver_to_members(self, ch: str, sender: str, sender_agent: str | None, mentions: list[str],
                            head: str, foot: str) -> None:
        for member in self.store.list_members(ch):
            aid = member["agent_id"]
            if not aid or sender_agent == aid or sender == member["handle"]:
                continue  # never to the sender itself
            mode = member["notify"]
            if mode == "none" or (mode == "mentions" and not mentions_handle(mentions, member["handle"])):
                continue
            agent = self._m._agents.get(aid)
            if agent is None or agent.status not in _DELIVERABLE:
                continue
            if not self._allow(aid, ch):
                continue
            mine = ", ".join(f"#{c}" for c in self.channels_of(aid))
            try:
                self._m.send_message(aid, f"{head}\n({foot}; your channels: {mine})")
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


    # ---- pods: blackboard ---------------------------------------------------------------------------
    def _require_pod(self, pod: str) -> str:
        info = self.store.get_channel(pod)
        if info["kind"] != POD_KIND:
            raise ValueError(f"#{info['name']} is a channel, not a pod")
        return info["name"]

    def creator_reader(self) -> Reader:
        """The human creator, and orchestrators acting for them: every pod, every file."""
        return Reader(self.creator, creator=True)

    def agent_reader(self, agent: "Agent") -> Reader:
        pods = frozenset(m["channel"] for m in self.store.memberships(agent.id))
        return Reader(self.handle_of(agent), pods=pods, grants=granted_dirs(agent.access, agent.cwd))

    def _agent_pod(self, agent: "Agent", pod: str) -> str:
        ch, _ = self._membership(agent, pod)
        return self._require_pod(ch)

    def board_list(self, pod: str, since_id: int = 0, kind: str = "", status: str = "", tag: str = "",
                   limit: int = 50) -> dict[str, Any]:
        return self.store.list_board_items(self._require_pod(pod), max(int(since_id), 0), kind or "", status or "",
                                           tag or "", max(1, min(int(limit), 500)))

    def post_item(
        self, pod: str, author: str, kind: str, reader: Reader, *, agent_id: str = "", title: str = "", note: str = "",
        content: Any = None, encoding: str = "text", path: str | None = None, uri: str | None = None, mime: str = "",
        tags: Any = None, for_: Any = None, filename: str = "", cwd: str = "",
    ) -> dict[str, Any]:
        """Post a note or a data item. Data comes from exactly one of content (-> pod store), path (a file the reader
        may read, copied into the pod store) or uri (kept as a reference)."""
        pod = self._require_pod(pod)
        author = normalize_handle(author)
        if kind == "note":
            if content is not None or path or uri:
                raise ValueError("A note carries text only; post data with kind 'data'.")
            return self.store.add_board_item(pod, "note", author, title, note, tags=tags, for_=for_, agent_id=agent_id)
        if kind != "data":
            raise ValueError("kind must be 'note' or 'data'.")
        sources = [n for n, v in (("content", content), ("path", path), ("uri", uri)) if v not in (None, "")]
        if len(sources) != 1:
            raise ValueError("Give exactly one of content, path or uri.")
        if not (title or "").strip() or not (note or "").strip():
            raise ValueError("A data item needs a title and a note saying what it is, its format and size, and who it is for.")
        minted = ""
        if content not in (None, ""):
            data = decode_content(content, encoding)
            mime = mime or ("text/plain" if encoding == "text" else guess_mime(filename))
            minted = self.providers.mint(pod, data, mime, author, filename)
            ref, size = minted, len(data)
        elif path:
            if not os.path.isabs(path) and cwd:
                path = os.path.join(cwd, path)
            ref = minted = self.providers.mint_from_file(pod, os.path.abspath(path), reader, author)
            meta = self.providers.pods.meta(ref)
            mime, size = mime or meta["mime"], meta["size"]
        else:
            ref = str(uri).strip()
            info = self.providers.describe(ref, reader)  # raises when the poster cannot see it themselves
            mime, size = mime or info.get("mime", ""), info.get("size")
        try:
            return self.store.add_board_item(pod, "data", author, title, note, ref, mime, size, tags, for_, agent_id)
        except Exception:
            if minted:
                self.providers.pods.delete(minted, self.creator_reader())
            raise

    def _may_change(self, item: dict[str, Any], who: str, creator: bool) -> bool:
        return creator or who in (item["author"], item["claimed_by"])

    def update_item(
        self, item_id: int, who: str, creator: bool = False, status: str | None = None, note: str | None = None,
        tags: Any = None, title: str | None = None,
    ) -> dict[str, Any]:
        """Change a board item. `claimed` is open to any member (never over someone else's claim); everything else
        to the author, the claimer and the creator. Releasing (`open`) clears the claim."""
        who = normalize_handle(who)
        item = self.store.get_board_item(item_id)
        if status is None and note is None and tags is None and title is None:
            raise ValueError("Nothing to update: give status, note, tags or title.")
        claim = status == "claimed"
        if claim:
            if item["status"] in ("done", "archived"):
                raise ValueError(f"Item {item_id} is {item['status']}; it cannot be claimed.")
            if item["status"] == "claimed" and item["claimed_by"] not in ("", who):
                raise ValueError(f"Item {item_id} is already claimed by {item['claimed_by']}.")
        if (note is not None or tags is not None or title is not None or not claim) and not self._may_change(item, who, creator):
            raise AccessDenied(f"Only the author ({item['author']}), the claimer or the creator can change item {item_id}.")
        claimed_by = who if claim else ("" if status == "open" else None)
        return self.store.update_board_item(item_id, status, note, tags, title, claimed_by)

    def delete_item(self, item_id: int) -> dict[str, Any]:
        item = self.store.delete_board_item(item_id)
        uri = item["uri"]
        if uri.startswith("pod://") and not self.store.board_uri_in_use(uri):
            try:
                self.providers.pods.delete(uri, self.creator_reader())
            except ProviderError:
                pass
        return item

    def comment_item(self, item_id: int, sender: str, text: str, agent_id: str = "") -> dict[str, Any]:
        """Discuss a board item: the first comment opens a chat thread in the pod (a root message naming the item)."""
        item = self.store.get_board_item(item_id)
        root_id = item["thread_id"]
        if root_id is None:
            label = item["title"] or item["note"][:60]
            root = self.store.post_message(item["pod"], sender, f'Discussing board item #{item["id"]}: "{label}"',
                                           agent_id=agent_id)
            root_id = root["id"]
            item = self.store.set_item_thread(item_id, root_id)
        msg = self.store.post_message(item["pod"], sender, text, root_id, agent_id=agent_id)
        return {"item": item, "message": msg}

    def fetch(self, uri: str, reader: Reader, offset: int = 0, limit: int = 65536, save_to: str = "",
              cwd: str = "") -> dict[str, Any]:
        """Read an object by URI (a slice), or with save_to write all of it to a path the reader may write."""
        res = self.providers.resolve(uri, reader)
        if save_to:
            target = save_to if os.path.isabs(save_to) or not cwd else os.path.join(cwd, save_to)
            target = os.path.abspath(target)
            if not reader.may_write(target):
                raise AccessDenied(f"{target} is outside the folders you may write.")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copyfile(res.path, target)
            return {"uri": uri, "mime": res.mime, "size": res.size, "saved_to": target}
        return read_slice(res, offset, limit)

    # ---- pods: agent-facing (identity bound to the agent) -----------------------------------------------
    def agent_pod_list(self, agent: "Agent") -> dict[str, Any]:
        mine = {m["channel"] for m in self.store.memberships(agent.id)}
        pods = [{"name": c["name"], "goal": c["goal"], "created_by": c["created_by"],
                 "members": [m["handle"] for m in c["members"]], "board_count": c["board_count"],
                 "open_items": c["open_items"]}
                for c in self.state() if c["kind"] == POD_KIND and c["name"] in mine]
        return {"you": self.handle_of(agent), "pods": pods}

    def agent_board_read(self, agent: "Agent", pod: str, since_id: int = 0, kind: str = "", status: str = "",
                         tag: str = "", limit: int = 50) -> dict[str, Any]:
        return self.board_list(self._agent_pod(agent, pod), since_id, kind, status, tag, limit)

    def agent_board_post(self, agent: "Agent", pod: str, kind: str, **fields: Any) -> dict[str, Any]:
        ch = self._agent_pod(agent, pod)
        item = self.post_item(ch, self.handle_of(agent), kind, self.agent_reader(agent), agent_id=agent.id,
                              cwd=agent.cwd, **fields)
        return {"posted": True, "item": item}

    def agent_board_fetch(self, agent: "Agent", uri: str, offset: int = 0, limit: int = 65536,
                          save_to: str = "") -> dict[str, Any]:
        return self.fetch(uri, self.agent_reader(agent), offset, limit, save_to, agent.cwd)

    def agent_board_update(self, agent: "Agent", item_id: int, status: str | None = None, note: str | None = None,
                           tags: Any = None) -> dict[str, Any]:
        item = self.store.get_board_item(item_id)
        self._agent_pod(agent, item["pod"])
        return {"item": self.update_item(item_id, self.handle_of(agent), False, status, note, tags)}
