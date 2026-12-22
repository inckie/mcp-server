"""AgentManager: runs coding agents over ACP and keeps the state the UI and tools read."""
from __future__ import annotations

import copy
import fnmatch
import json
import os
import queue
import shutil
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from mcp_host.plugins.agents.acp_client import ACPClient, ACPError
from mcp_host.plugins.agents.approvals import ALLOW, DENY, ApprovalBroker
from mcp_host.plugins.agents.backends import MCP_SERVER_NAME, TOKEN_ENV, Backend, probe_config_options, selectable_options
from mcp_host.plugins.agents.builtin_tools import BUILTIN_NAMES
from mcp_host.plugins.agents.channels import ChannelService
from mcp_host.plugins.agents.notifications import NotificationStore
from mcp_host.plugins.agents.mcp_endpoint import mcp_tool_name
from mcp_host.plugins.agents.policy import AccessPolicy, check_paths, extract_paths, guess_kind

MAX_TRANSCRIPT = 500
_INTERNAL_TOOLS = frozenset({"ToolSearch", "TodoWrite"})
EVENT_LOG_SIZE = 2000
MAX_POLL_EVENTS = 500
_HOST_TOOL_PREFIXES = (f"mcp__{MCP_SERVER_NAME}__", f"mcp_{MCP_SERVER_NAME}_")
_LIVE = ("idle", "working", "waiting_approval")
_ALLOW_KINDS = ("allow_once", "allow_always")
_REJECT_KINDS = ("reject_once", "reject_always")


@dataclass
class Agent:
    id: str
    name: str
    backend: str
    cwd: str
    config: dict[str, str] = field(default_factory=dict)  # ACP config option id -> chosen value ("model", "thought_level", ...)
    config_options: list[dict[str, Any]] = field(default_factory=list)  # live options reported by the agent
    status: str = "stopped"  # starting | idle | working | waiting_approval | stopped | error
    task: str = ""
    status_line: str = ""
    title: str = ""
    session_id: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    error: str = ""
    access: AccessPolicy = field(default_factory=AccessPolicy)
    transcript: list[dict[str, Any]] = field(default_factory=list)
    queue: list[str] = field(default_factory=list)
    usage: dict[str, Any] | None = None
    pending_count: int = 0
    seq: int = 0  # last transcript item id handed out
    attention: str = ""  # set by notify_creator(question|blocker); shown as the status line until the next turn
    parent: str = ""  # id of the agent that started this one with agent_spawn

    @property
    def model(self) -> str:
        return self.config.get("model", "")

    def summary(self) -> dict[str, Any]:
        return {
            "config": dict(self.config), "config_options": copy.deepcopy(selectable_options(self.config_options)),
            "id": self.id, "name": self.name, "backend": self.backend, "cwd": self.cwd, "model": self.model,
            "status": self.status, "task": self.task, "status_line": self.status_line, "title": self.title,
            "session_id": self.session_id, "created_at": self.created_at, "updated_at": self.updated_at,
            "error": self.error, "access": self.access.to_dict(), "queue": list(self.queue),
            "usage": self.usage, "pending_count": self.pending_count, "parent": self.parent,
        }

    def to_dict(self, transcript_limit: int | None = None) -> dict[str, Any]:
        data = self.summary()
        items = self.transcript if transcript_limit is None else self.transcript[-transcript_limit:] if transcript_limit > 0 else []
        data["transcript"] = copy.deepcopy(items)
        return data

    def persisted(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "backend": self.backend, "cwd": self.cwd, "model": self.model, "config": dict(self.config),
            "title": self.title, "created_at": self.created_at, "access": self.access.to_dict(),
            "session_id": self.session_id, "parent": self.parent,
        }


class _Run:
    """Everything that exists only while an agent process is alive."""

    def __init__(self) -> None:
        self.token = uuid.uuid4().hex
        self.client: ACPClient | None = None
        self.turn_active = False
        self.cancelled = False
        self.stopping = False
        self.tools: dict[str, dict[str, Any]] = {}  # toolCallId -> transcript item
        self.pending: dict[str, str] = {}  # approval id -> title
        self.replaying = False  # inside session/load: the agent replays its history as session/update
        self.drop_replay = False  # ... and we already have that history, so the replay is ignored


def _content_text(content: Any) -> str:
    if isinstance(content, dict):
        if content.get("type") == "text":
            return str(content.get("text", ""))
        return f"[{content.get('type', 'content')}]"
    if isinstance(content, list):
        return "".join(_content_text(c) for c in content)
    return ""


class AgentManager:
    def __init__(
        self,
        broker: ApprovalBroker,
        backends: dict[str, Backend],
        web_url: Callable[[], str],
        state_root: str | Path,
        config_path: str | Path | None = None,
        options_path: str | Path | None = None,
        chat_db_path: str | Path | None = None,
        notifications_path: str | Path | None = None,
        pod_data_dir: str | Path | None = None,
    ) -> None:
        self.broker = broker
        self.backends = backends
        self._web_url = web_url
        self._state_root = Path(state_root)
        self._config_path = Path(config_path) if config_path else None
        self._options_path = Path(options_path) if options_path else None
        self._options: dict[str, dict[str, Any]] = {}  # backend id -> {config_options, probed_at, error}
        self._options_locks: dict[str, threading.Lock] = {}
        self.toolbox: Any = None  # HostToolbox, set by the plugin
        self.on_tools_changed: Callable[[str | None], None] | None = None
        self.on_agent_closed: Callable[[str], None] | None = None

        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._version = 1
        self._agents: dict[str, Agent] = {}
        self._runs: dict[str, _Run] = {}
        self._summaries: dict[str, dict[str, Any]] = {}
        self._pending_owner: dict[str, str] = {}
        self._subscribers: list[queue.Queue] = []
        self._events: deque[dict[str, Any]] = deque(maxlen=EVENT_LOG_SIZE)  # the event log (ring buffer)
        self._event_seq = 0
        self._ev_cond = threading.Condition(self._lock)
        self._backend_cache: tuple[float, list[dict[str, Any]]] = (0.0, [])
        self._dirty: dict[str, dict[int, dict[str, Any]]] = {}  # agent id -> transcript items to write
        self._file_lines: dict[str, int] = {}  # agent id -> lines in its transcript.jsonl
        self._flush_timer: threading.Timer | None = None
        self._load()
        self._load_options()
        broker.add_listener(self._on_broker_event)
        self.notifications = NotificationStore(notifications_path, on_new=self._on_notification_added)
        self.channels = ChannelService(self, chat_db_path, pod_data_dir)

    # ---- persistence ------------------------------------------------------------
    def _load(self) -> None:
        if not self._config_path or not self._config_path.exists():
            return
        try:
            data = json.loads(self._config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for raw in data.get("agents", []):
            try:
                config = {str(k): str(v) for k, v in (raw.get("config") or {}).items()}
                if raw.get("model") and "model" not in config:
                    config["model"] = str(raw["model"])  # configs saved before generic options
                agent = Agent(
                    id=raw["id"], name=raw["name"], backend=raw["backend"], cwd=raw["cwd"],
                    config=config, title=raw.get("title", ""),
                    created_at=raw.get("created_at", time.time()), access=AccessPolicy.from_dict(raw.get("access")),
                    session_id=str(raw.get("session_id") or ""), parent=str(raw.get("parent") or ""),
                )
            except (KeyError, ValueError):
                continue
            self._load_transcript(agent)
            agent.status_line = "Stopped"
            self._agents[agent.id] = agent

    def _save(self) -> None:
        if not self._config_path:
            return
        with self._lock:
            payload = {"agents": [a.persisted() for a in self._agents.values()]}
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._config_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, self._config_path)

    # ---- transcript persistence -------------------------------------------------------
    def _transcript_path(self, agent_id: str) -> Path:
        return self._state_root / agent_id / "transcript.jsonl"

    def _load_transcript(self, agent: Agent) -> None:
        """Restore the saved transcript: one JSON item per line, the last line of an item id wins."""
        path = self._transcript_path(agent.id)
        try:
            raw = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        by_id: dict[int, dict[str, Any]] = {}
        for line in raw:
            try:
                item = json.loads(line)
                by_id[int(item["id"])] = item
            except (ValueError, KeyError, TypeError):
                continue
        items = [by_id[k] for k in sorted(by_id)][-MAX_TRANSCRIPT:]
        agent.transcript = items
        agent.seq = max((int(i["id"]) for i in items), default=0)
        self._file_lines[agent.id] = len(raw)

    def _mark_dirty(self, agent: Agent, item: dict[str, Any]) -> None:
        """Queue an item (new or changed) for the transcript file; written at most ~1 s later."""
        self._dirty.setdefault(agent.id, {})[item["id"]] = item
        if self._flush_timer is None:
            timer = threading.Timer(1.0, self.flush_transcripts)
            timer.daemon = True
            self._flush_timer = timer
            timer.start()

    def flush_transcripts(self, agent_id: str | None = None) -> None:
        with self._lock:
            if agent_id is None:
                self._flush_timer = None
            for aid in ([agent_id] if agent_id else list(self._dirty)):
                items = self._dirty.pop(aid, None)
                agent = self._agents.get(aid)
                if not items or agent is None:
                    continue
                path = self._transcript_path(aid)
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    lines = self._file_lines.get(aid, 0) + len(items)
                    if lines > 2 * MAX_TRANSCRIPT:  # compact: rewrite with only the live items
                        body = "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in agent.transcript)
                        tmp = path.with_suffix(".tmp")
                        tmp.write_text(body, encoding="utf-8")
                        os.replace(tmp, path)
                        self._file_lines[aid] = len(agent.transcript)
                    else:
                        with path.open("a", encoding="utf-8") as fh:
                            for key in sorted(items):
                                fh.write(json.dumps(items[key], ensure_ascii=False) + "\n")
                        self._file_lines[aid] = lines
                except OSError:
                    pass

    # ---- backend options (model, thinking level) cache ---------------------------------------
    def _load_options(self) -> None:
        if not self._options_path or not self._options_path.exists():
            return
        try:
            data = json.loads(self._options_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for backend, entry in (data if isinstance(data, dict) else {}).items():
            if isinstance(entry, dict) and isinstance(entry.get("config_options"), list):
                self._options[backend] = {"config_options": entry["config_options"],
                                          "probed_at": entry.get("probed_at", 0.0), "error": ""}

    def _save_options(self) -> None:
        if not self._options_path:
            return
        with self._lock:
            payload = {b: {"config_options": e["config_options"], "probed_at": e["probed_at"]}
                       for b, e in self._options.items() if e["config_options"]}
        try:
            self._options_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._options_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, self._options_path)
        except OSError:
            pass

    def _remember_options(self, backend: str, config_options: Any) -> None:
        """Refresh the cache from a real session/new (free, no probe needed)."""
        options = selectable_options(config_options)
        if not options:
            return
        with self._lock:
            old = self._options.get(backend)
            if old is not None and old["config_options"] == options and not old["error"]:
                return
            self._options[backend] = {"config_options": options, "probed_at": time.time(), "error": ""}
        self._save_options()

    def backend_options(self, backend: str, refresh: bool = False) -> dict[str, Any]:
        """Selectable options of a backend; probes lazily (blocks) when not cached or when refresh is set."""
        if backend not in self.backends:
            raise KeyError(f"Unknown backend '{backend}'")
        with self._lock:
            lock = self._options_locks.setdefault(backend, threading.Lock())
        with lock:
            with self._lock:
                entry = self._options.get(backend)
            fresh = entry is not None and (not entry["error"] or time.time() - entry["probed_at"] < 60)
            if entry is None or refresh or not fresh:
                try:
                    options = selectable_options(probe_config_options(self.backends[backend]))
                    entry = {"config_options": options, "probed_at": time.time(), "error": ""}
                    if not options:
                        entry["error"] = "The agent reported no model options."
                except Exception as exc:  # noqa: BLE001
                    old = entry["config_options"] if entry else []
                    entry = {"config_options": old, "probed_at": time.time(), "error": f"{type(exc).__name__}: {exc}"}
                with self._lock:
                    self._options[backend] = entry
                self._save_options()
        return {"backend": backend, "config_options": copy.deepcopy(entry["config_options"]),
                "probed_at": entry["probed_at"], "error": entry["error"]}

    # ---- change tracking ----------------------------------------------------------
    @property
    def version(self) -> int:
        with self._lock:
            return self._version

    def bump(self) -> None:
        with self._cond:
            self._version += 1
            self._cond.notify_all()

    def wait_for_change(self, since: int, timeout: float) -> int:
        with self._cond:
            if self._version == since:
                self._cond.wait(timeout)
            return self._version

    def _emit(self, event: dict[str, Any]) -> None:
        """Publish an event: it gets the next `seq`, enters the ring buffer and goes to every subscriber."""
        with self._ev_cond:
            self._event_seq += 1
            event["seq"] = self._event_seq
            self._events.append(event)
            subs = list(self._subscribers)
            self._ev_cond.notify_all()
        for q in subs:
            try:
                q.put_nowait(event)
            except queue.Full:
                pass

    @staticmethod
    def event_agent_id(event: dict[str, Any]) -> str:
        for key, sub in (("agent_id", None), ("agent", "id"), ("approval", "agent_id"), ("notification", "agent_id"),
                         ("message", "agent_id")):
            value = event.get(key) if sub is None else (event.get(key) or {}).get(sub)
            if value:
                return str(value)
        return ""

    def latest_seq(self) -> int:
        with self._lock:
            return self._event_seq

    def poll_events(
        self, since: int = 0, types: Any = None, agent_ids: Any = None, wait: float = 0.0, limit: int = MAX_POLL_EVENTS
    ) -> dict[str, Any]:
        """Events with seq > since (filtered by type and agent). Long-polls up to `wait` s when none match.

        `next` is the cursor for the following call: everything up to it was looked at.
        """
        wanted_types, wanted_agents = set(types or []), set(agent_ids or [])
        deadline = time.monotonic() + max(wait, 0.0)
        with self._ev_cond:
            while True:
                matched = [e for e in self._events if e["seq"] > since
                           and (not wanted_types or e["type"] in wanted_types)
                           and (not wanted_agents or self.event_agent_id(e) in wanted_agents)]
                remaining = deadline - time.monotonic()
                if matched or remaining <= 0:
                    break
                self._ev_cond.wait(min(remaining, 1.0))
            latest = self._event_seq
        truncated = len(matched) > limit
        matched = matched[:limit]
        return {"events": copy.deepcopy(matched), "next": matched[-1]["seq"] if truncated else max(latest, since)}

    def subscribe(self, since: int | None = None) -> tuple[queue.Queue, list[dict[str, Any]]]:
        """(queue of future events, first events). Without `since` the first events describe the present
        state; with it they are the logged events after that seq (replay), with nothing missed in between."""
        q: queue.Queue = queue.Queue(maxsize=2000)
        with self._lock:
            self._subscribers.append(q)
            if since is not None:
                return q, [e for e in self._events if e["seq"] > since]
            snapshot: list[dict[str, Any]] = [{"type": "agent", "agent": a.summary()} for a in self._agents.values()]
        snapshot += [{"type": "approval", "approval": {**p, "toolbox": self.toolbox_of(p["tool_name"])}}
                     for p in self.broker.list_pending()]
        return q, snapshot

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def _touch(self, agent: Agent) -> None:
        """Recompute derived fields; publish the agent if its summary changed."""
        with self._lock:
            run = self._runs.get(agent.id)
            if run is not None and agent.status in _LIVE:
                agent.status = "waiting_approval" if run.pending else ("working" if run.turn_active else "idle")
            agent.pending_count = len(run.pending) if run else 0
            agent.status_line = self._status_line(agent, run)
            agent.updated_at = time.time()
            summary = agent.summary()
            key = {k: v for k, v in summary.items() if k != "updated_at"}
            if self._summaries.get(agent.id) == key:
                return
            self._summaries[agent.id] = key
            self._version += 1
            self._cond.notify_all()
        self._emit({"type": "agent", "agent": summary})

    def _status_line(self, agent: Agent, run: _Run | None) -> str:
        if run is not None and run.pending:
            return f"Waiting for approval: {next(iter(run.pending.values()))}"
        if agent.attention and agent.status in _LIVE:
            return agent.attention
        if agent.status == "starting":
            return "Starting…"
        if agent.status == "stopped":
            return "Stopped"
        if agent.status == "error":
            return f"Error: {agent.error}".splitlines()[0][:200]
        if agent.status == "working":
            for item in reversed(agent.transcript):
                if item["type"] == "user":
                    break
                if item["type"] == "tool" and item["tool"].get("status") in ("pending", "in_progress"):
                    return str(item["tool"].get("title") or item["tool"].get("kind") or "Working…")
            return "Thinking…"
        for item in reversed(agent.transcript):
            if item["type"] == "agent" and item.get("text", "").strip():
                return item["text"].strip().splitlines()[-1][:160]
        return ""

    # ---- transcript ------------------------------------------------------------------
    def _add_item(self, agent: Agent, type_: str, **fields: Any) -> dict[str, Any]:
        agent.seq += 1
        item = {"id": agent.seq, "type": type_, "ts": time.time(), **fields}
        agent.transcript.append(item)
        del agent.transcript[:-MAX_TRANSCRIPT]
        self._mark_dirty(agent, item)
        self._emit({"type": "transcript", "agent_id": agent.id, "item": copy.deepcopy(item)})
        return item

    def _item_changed(self, agent: Agent, item: dict[str, Any]) -> None:
        item["ts"] = time.time()
        self._mark_dirty(agent, item)
        self._emit({"type": "transcript", "agent_id": agent.id, "item": copy.deepcopy(item)})

    def _append_text(self, agent: Agent, type_: str, text: str) -> None:
        if not text:
            return
        last = agent.transcript[-1] if agent.transcript else None
        if last is not None and last["type"] == type_:
            last["text"] += text
            self._item_changed(agent, last)
        else:
            self._add_item(agent, type_, text=text)

    def _on_update(self, agent: Agent, run: _Run, update: dict[str, Any]) -> None:
        kind = update.get("sessionUpdate")
        with self._lock:
            if run.replaying and run.drop_replay and kind in (
                    "agent_message_chunk", "agent_thought_chunk", "user_message_chunk", "tool_call", "tool_call_update", "plan"):
                return  # history we already restored from disk
            if kind == "agent_message_chunk":
                self._append_text(agent, "agent", _content_text(update.get("content")))
            elif kind == "agent_thought_chunk":
                self._append_text(agent, "thought", _content_text(update.get("content")))
            elif kind in ("tool_call", "tool_call_update"):
                self._on_tool(agent, run, update)
            elif kind == "plan":
                self._on_plan(agent, update.get("entries") or [])
            elif kind == "usage_update":
                agent.usage = {"used": update.get("used"), "size": update.get("size")}
            elif kind == "config_option_update":
                self._store_options(agent, update.get("configOptions"))
            elif kind == "session_info_update":
                if update.get("title"):
                    agent.title = str(update["title"])
                    self._save()
            else:
                return
            self._touch(agent)

    def _on_tool(self, agent: Agent, run: _Run, update: dict[str, Any]) -> None:
        tid = str(update.get("toolCallId", ""))
        item = run.tools.get(tid)
        if item is None:
            tool = {"toolCallId": tid, "title": "", "kind": "other", "status": "pending", "locations": [], "input": None}
            item = self._add_item(agent, "tool", tool=tool)
            run.tools[tid] = item
        tool = item["tool"]
        for key in ("title", "kind", "status", "locations"):
            if update.get(key) is not None:
                tool[key] = update[key]
        if update.get("rawInput") is not None:
            tool["input"] = update["rawInput"]
        self._item_changed(agent, item)

    def _on_plan(self, agent: Agent, entries: list[Any]) -> None:
        for item in reversed(agent.transcript):
            if item["type"] == "user":
                break
            if item["type"] == "plan":
                item["entries"] = entries
                self._item_changed(agent, item)
                return
        self._add_item(agent, "plan", entries=entries)

    # ---- queries ---------------------------------------------------------------------
    def get(self, agent_id: str) -> Agent:
        with self._lock:
            agent = self._agents.get(agent_id)
        if agent is None:
            raise KeyError(f"Unknown agent '{agent_id}'")
        return agent

    def summaries(self) -> list[dict[str, Any]]:
        with self._lock:
            return [a.summary() for a in sorted(self._agents.values(), key=lambda a: a.created_at)]

    def summary(self, agent_id: str) -> dict[str, Any]:
        agent = self.get(agent_id)
        with self._lock:
            return agent.summary()

    def detail(self, agent_id: str, transcript_limit: int | None = 200) -> dict[str, Any]:
        agent = self.get(agent_id)
        with self._lock:
            return agent.to_dict(transcript_limit)

    def access_of(self, agent_id: str) -> AccessPolicy:
        return self.get(agent_id).access

    def backend_info(self) -> list[dict[str, Any]]:
        now = time.time()
        if now - self._backend_cache[0] > 5:
            info = []
            for b in self.backends.values():
                ok, detail = b.detect()
                info.append({"id": b.id, "name": b.name, "available": ok, "detail": detail})
            self._backend_cache = (now, info)
        return self._backend_cache[1]

    def wait_until(self, agent_id: str, predicate: Callable[[Agent], bool], timeout: float) -> Agent:
        agent = self.get(agent_id)
        deadline = time.time() + max(timeout, 0.0)
        with self._cond:
            while not predicate(agent):
                remaining = deadline - time.time()
                if remaining <= 0:
                    break
                self._cond.wait(remaining)
        return agent

    def wait_settled(self, agent_id: str, timeout: float) -> Agent:
        """Wait until the agent is not starting or working (idle, waiting for approval, stopped or failed)."""
        return self.wait_until(agent_id, lambda a: a.status not in ("starting", "working"), timeout)

    def authorize(self, agent_id: str, token: str) -> Agent | None:
        with self._lock:
            agent, run = self._agents.get(agent_id), self._runs.get(agent_id)
        if agent is None or run is None or run.stopping or not token or token != run.token:
            return None
        return agent

    # ---- lifecycle ---------------------------------------------------------------------
    def create(
        self,
        backend: str,
        name: str = "",
        cwd: str = "",
        model: str = "",
        tools: Any = None,
        dirs: Any = None,
        approval_mode: str = "ask",
        prompt: str = "",
        start: bool = True,
        config: Any = None,
        channels: Any = None,
        access: Any = None,
        builtin: Any = None,
        self_join: Any = None,
        tool_modes: Any = None,
        spawn: Any = None,
        parent: str = "",
    ) -> Agent:
        if backend not in self.backends:
            raise ValueError(f"Unknown backend '{backend}'. Available: {sorted(self.backends)}")
        workdir = os.path.abspath(cwd or os.getcwd())
        if not os.path.isdir(workdir):
            raise ValueError(f"cwd does not exist: {workdir}")
        chosen = {str(k): str(v) for k, v in (config or {}).items() if v not in (None, "")}
        if model and "model" not in chosen:
            chosen["model"] = str(model)
        extra = access if isinstance(access, dict) else {}
        policy = AccessPolicy()
        policy.update(
            tools=tools or extra.get("tools") or [], dirs=dirs or extra.get("dirs") or [],
            approval_mode=approval_mode if approval_mode not in (None, "", "ask") else (extra.get("approval_mode") or "ask"),
            builtin=builtin if builtin is not None else extra.get("builtin"),
            self_join=self_join if self_join is not None else extra.get("self_join"),
            tool_modes=tool_modes if tool_modes is not None else extra.get("tool_modes"),
            spawn=spawn if spawn is not None else extra.get("spawn"),
        )
        specs = self.channels.parse_channel_specs(channels)
        if start:
            self._base_url()
        agent_id = uuid.uuid4().hex[:8]
        agent_name = (name or "").strip() or f"{backend}-{agent_id[:4]}"
        self.channels.check_name(agent_name)
        agent = Agent(id=agent_id, name=agent_name, backend=backend, cwd=workdir, config=chosen, access=policy,
                      parent=parent)
        if prompt.strip():
            agent.queue.append(prompt)
        with self._lock:
            self._agents[agent_id] = agent
        self._save()
        for channel, notify in specs:
            self.channels.add_agent(agent_id, channel, notify)
        self._touch(agent)
        if start:
            self.start(agent_id)
        return agent

    def _base_url(self) -> str:
        url = self._web_url()
        if not url:
            raise RuntimeError(
                "Agents need the host web dashboard; start the host with serve-http (or serve --web)."
            )
        return url

    def start(self, agent_id: str) -> Agent:
        agent = self.get(agent_id)
        base = self._base_url()
        with self._lock:
            if agent.status in ("starting",) + _LIVE:
                return agent
            run = _Run()
            self._runs[agent_id] = run
            agent.status, agent.error = "starting", ""
            self._touch(agent)
        threading.Thread(target=self._launch, args=(agent, run, base), name=f"agent-{agent_id}", daemon=True).start()
        return agent

    def _launch(self, agent: Agent, run: _Run, base: str) -> None:
        try:
            backend = self.backends[agent.backend]
            state_dir = self._state_root / agent.id
            hook_url, mcp_url = f"{base}hook/{agent.id}", f"{base}mcp/{agent.id}"
            backend.prepare(state_dir, hook_url, run.token)
            self._sync_skills(agent)
            extra_dirs = [d.path for d in agent.access.dirs if os.path.isdir(d.path)]
            env = dict(os.environ)
            env.update(backend.env(run.token))
            client = ACPClient(
                backend.command(state_dir, extra_dirs),
                cwd=agent.cwd,
                env=env,
                on_notification=lambda m, p: self._on_notification(agent, run, m, p),
                handlers={
                    "session/request_permission": lambda p: self._permission(agent, run, p),
                    "fs/read_text_file": lambda p: self._fs_read(agent, p),
                    "fs/write_text_file": lambda p: self._fs_write(agent, p),
                },
                on_exit=lambda code: self._on_exit(agent, run, code),
                name=f"agent-{agent.id}",
            )
            run.client = client
            client.start()
            init = client.request("initialize", {
                "protocolVersion": 1,
                "clientCapabilities": {"fs": {"readTextFile": True, "writeTextFile": True}, "terminal": False},
                "clientInfo": {"name": "mcp-host-agents", "version": "1"},
            }, timeout=90)
            can_load = bool(((init or {}).get("agentCapabilities") or {}).get("loadSession"))
            params = backend.session_params(agent.cwd, mcp_url, run.token, state_dir, extra_dirs)
            session_id, result, resumed, failed = "", {}, False, False
            if can_load and agent.session_id:
                run.replaying, run.drop_replay = True, bool(agent.transcript)
                try:
                    result = client.request("session/load", {**params, "sessionId": agent.session_id}, timeout=90) or {}
                    session_id, resumed = agent.session_id, True
                except ACPError:
                    if not client.alive:
                        raise
                    failed = True
                finally:
                    run.replaying = False
            if not session_id:
                result = client.request("session/new", params, timeout=90) or {}
                session_id = str(result.get("sessionId", ""))
                if not session_id:
                    raise ACPError(-32603, "agent did not return a sessionId")
            with self._lock:
                if failed:
                    self._add_item(agent, "system", text="Previous session could not be resumed; started a new one")
                if agent.transcript:
                    self._add_item(agent, "divider", text="Restarted \u2014 resumed previous session" if resumed
                                   else "Restarted \u2014 new session")
                if result.get("configOptions") or not resumed:
                    agent.config_options = list(result.get("configOptions") or [])
            self._remember_options(agent.backend, agent.config_options)
            self._apply_config(agent, run, client, session_id)
        except Exception as exc:  # noqa: BLE001
            self._mark_error(agent, run, f"{type(exc).__name__}: {exc}")
            return
        with self._lock:
            if run.stopping:
                return
            agent.session_id = session_id
            agent.status = "idle"
            self._save()
            first = agent.queue.pop(0) if agent.queue else None
            if first is not None:
                self._begin_turn(agent, run, first)
            else:
                self._touch(agent)
        if first is not None:
            self._spawn_turns(agent, run, first)

    def _apply_config(self, agent: Agent, run: _Run, client: ACPClient, session_id: str) -> None:
        """Set every configured option the agent does not already have (model, thinking level, ...)."""
        with self._lock:
            known = {str(o.get("id")): o for o in agent.config_options if isinstance(o, dict)}
            wanted = [(k, v) for k, v in agent.config.items() if k in known and str(known[k].get("currentValue")) != v]
        for config_id, value in wanted:
            try:
                result = client.request("session/set_config_option",
                                        {"sessionId": session_id, "configId": config_id, "value": value}, timeout=30) or {}
            except ACPError as exc:
                with self._lock:
                    self._add_item(agent, "system", text=f"Could not set {config_id} to {value}: {exc.message}")
                continue
            with self._lock:
                self._store_options(agent, result.get("configOptions"), config_id, value)

    def _store_options(self, agent: Agent, config_options: Any, config_id: str = "", value: str = "") -> None:
        if isinstance(config_options, list) and config_options:
            agent.config_options = list(config_options)
        elif config_id:
            for opt in agent.config_options:
                if isinstance(opt, dict) and opt.get("id") == config_id:
                    opt["currentValue"] = value

    def set_config(self, agent_id: str, config_id: str, value: str) -> Agent:
        """Choose a session option (model, thinking level...). Applied live when the agent runs; always saved."""
        config_id, value = str(config_id or "").strip(), str(value if value is not None else "")
        if not config_id:
            raise ValueError("config_id is required")
        agent = self.get(agent_id)
        with self._lock:
            run = self._runs.get(agent_id)
            live = run is not None and run.client is not None and bool(agent.session_id) and agent.status in _LIVE
            client, session_id = (run.client, agent.session_id) if live and run else (None, "")
        if client is not None:
            try:
                result = client.request("session/set_config_option",
                                        {"sessionId": session_id, "configId": config_id, "value": value}, timeout=30) or {}
            except ACPError as exc:
                raise ValueError(f"Agent rejected {config_id}={value}: {exc.message}") from exc
            with self._lock:
                self._store_options(agent, result.get("configOptions"), config_id, value)
        with self._lock:
            if value:
                agent.config[config_id] = value
            else:
                agent.config.pop(config_id, None)
            self._touch(agent)
        self._save()
        return agent

    def _on_notification(self, agent: Agent, run: _Run, method: str, params: dict[str, Any]) -> None:
        if method == "session/update" and isinstance(params.get("update"), dict):
            self._on_update(agent, run, params["update"])

    def _mark_error(self, agent: Agent, run: _Run, message: str) -> None:
        with self._lock:
            if run.stopping or agent.status == "error":
                return
            client = run.client
            tail = client.stderr_tail(8) if client else ""
            agent.status = "error"
            agent.error = f"{message}\n{tail}".strip()
            run.turn_active = False
            run.pending.clear()
            if self._runs.get(agent.id) is run:
                del self._runs[agent.id]
            self._touch(agent)
        self.broker.cancel_agent_requests(agent.id)
        if client:
            client.close(1.0)
        self._closed(agent.id)
        first = (agent.error.splitlines() or [message])[0]
        self._emit({"type": "agent_error", "agent_id": agent.id, "error": agent.error})
        self._notify(agent, f"Agent failed: {first}"[:300], "blocker", {"error": agent.error})

    def _on_exit(self, agent: Agent, run: _Run, code: int | None) -> None:
        if not run.stopping:
            self._mark_error(agent, run, f"agent process exited (code {code})")

    def _closed(self, agent_id: str) -> None:
        if self.on_agent_closed:
            self.on_agent_closed(agent_id)

    def stop(self, agent_id: str) -> Agent:
        agent = self.get(agent_id)
        with self._lock:
            run = self._runs.pop(agent_id, None)
            if run is not None:
                run.stopping = True
                run.turn_active = False
                run.pending.clear()
            agent.queue.clear()
            agent.attention = ""
            agent.status, agent.error = "stopped", ""
            self._touch(agent)
        self.broker.cancel_agent_requests(agent_id)
        if run is not None and run.client is not None:
            run.client.close()
        self.flush_transcripts(agent_id)
        self._closed(agent_id)
        return agent

    def delete(self, agent_id: str) -> None:
        self.stop(agent_id)
        self.broker.forget_agent(agent_id)
        self.channels.forget_agent(agent_id)
        with self._lock:
            self._agents.pop(agent_id, None)
            self._summaries.pop(agent_id, None)
            self._dirty.pop(agent_id, None)
            self._file_lines.pop(agent_id, None)
            self._version += 1
            self._cond.notify_all()
        shutil.rmtree(self._state_root / agent_id, ignore_errors=True)
        self._save()
        self._emit({"type": "agent_deleted", "agent_id": agent_id})

    def close(self) -> None:
        for agent_id in list(self._agents):
            try:
                self.stop(agent_id)
            except KeyError:
                pass
        self.channels.close()

    # ---- chat --------------------------------------------------------------------------
    def send_message(self, agent_id: str, text: str) -> dict[str, Any]:
        """Start a turn now, or queue the text when the agent is busy. Returns {"queued": bool}."""
        if not text or not text.strip():
            raise ValueError("text is required")
        agent = self.get(agent_id)
        with self._lock:
            run = self._runs.get(agent_id)
            if run is None or agent.status not in ("starting",) + _LIVE:
                raise ValueError(f"Agent is {agent.status}; start it first")
            if agent.status == "starting" or run.turn_active:
                agent.queue.append(text)
                self._touch(agent)
                return {"queued": True}
            self._begin_turn(agent, run, text)
        self._spawn_turns(agent, run, text)
        return {"queued": False}

    def _begin_turn(self, agent: Agent, run: _Run, text: str) -> None:
        run.turn_active = True
        run.cancelled = False
        agent.error = ""
        agent.attention = ""
        agent.task = text[:300]
        self._add_item(agent, "user", text=text)
        self._touch(agent)

    def _spawn_turns(self, agent: Agent, run: _Run, text: str) -> None:
        threading.Thread(target=self._turn_loop, args=(agent, run, text), name=f"turn-{agent.id}", daemon=True).start()

    def _turn_loop(self, agent: Agent, run: _Run, text: str | None) -> None:
        while text is not None:
            stop_reason = ""
            try:
                assert run.client is not None
                result = run.client.request(
                    "session/prompt",
                    {"sessionId": agent.session_id, "prompt": [{"type": "text", "text": text}]},
                    timeout=None,
                ) or {}
                stop_reason = str(result.get("stopReason", ""))
            except ACPError as exc:
                if run.stopping:
                    return
                if exc.code == -32000 and not (run.client and run.client.alive):
                    self._mark_error(agent, run, exc.message)
                    return
                with self._lock:
                    agent.error = exc.message
                    self._add_item(agent, "system", text=f"Error: {exc.message}")
            with self._lock:
                if run.stopping:
                    return
                if stop_reason == "cancelled":
                    self._add_item(agent, "system", text="Turn cancelled.")
                reply = self._last_reply(agent)
            self.flush_transcripts(agent.id)
            self._emit({"type": "turn_finished", "agent_id": agent.id, "stop_reason": stop_reason, "text": reply})
            if not text.startswith("[#"):  # turns that answer a channel delivery stay out of the creator's bell
                self._notify(agent, reply[:200] or f"Turn finished ({stop_reason or 'done'})", "info",
                             {"stop_reason": stop_reason})
            with self._lock:
                if run.stopping:
                    return
                text = agent.queue.pop(0) if agent.queue else None
                if text is None:
                    run.turn_active = False
                    self._touch(agent)
                else:
                    self._begin_turn(agent, run, text)

    @staticmethod
    def _last_reply(agent: Agent) -> str:
        """The agent's text since the last user message."""
        parts: list[str] = []
        for item in reversed(agent.transcript):
            if item["type"] == "user":
                break
            if item["type"] == "agent":
                parts.append(item.get("text", ""))
        return "".join(reversed(parts)).strip()

    def cancel_turn(self, agent_id: str) -> Agent:
        """Stop the current turn (queued messages are dropped too)."""
        agent = self.get(agent_id)
        with self._lock:
            run = self._runs.get(agent_id)
            if run is None or not run.turn_active:
                return agent
            run.cancelled = True
            agent.queue.clear()
            self._touch(agent)
            client, session_id = run.client, agent.session_id
        self.broker.cancel_agent_requests(agent_id)
        if client is not None:
            try:
                client.notify("session/cancel", {"sessionId": session_id})
            except ACPError:
                pass
        return agent

    # ---- access ---------------------------------------------------------------------------
    def set_access(
        self, agent_id: str, tools: Any = None, dirs: Any = None, approval_mode: Any = None,
        builtin: Any = None, self_join: Any = None, tool_modes: Any = None, spawn: Any = None,
    ) -> Agent:
        agent = self.get(agent_id)
        with self._lock:
            before = (list(agent.access.tools), agent.access.builtin, agent.access.self_join, agent.access.spawn)
            modes_before = dict(agent.access.tool_modes)
            agent.access.update(tools=tools, dirs=dirs, approval_mode=approval_mode, builtin=builtin,
                                self_join=self_join, tool_modes=tool_modes, spawn=spawn)
            changed = before != (agent.access.tools, agent.access.builtin, agent.access.self_join, agent.access.spawn)
            modes_changed = modes_before != agent.access.tool_modes
            self._touch(agent)
        self._save()
        if modes_changed:
            self.release_pending(agent)  # calls that were waiting for a human may now be allowed
        if changed:
            self._sync_skills(agent)  # picked up by the agent's next session
        if changed and self.on_tools_changed:
            self.on_tools_changed(agent_id)
        return agent

    def release_pending(self, agent: Agent) -> int:
        """Answer this agent's waiting approvals that its (changed) access policy or the rules now decide."""
        def resolver(req: Any) -> tuple[str, str] | None:
            if req.task_id != agent.id:
                return None
            return self._precheck(agent, req.tool_name, req.tool_input, req.kind)
        return self.broker.release_covered(resolver=resolver)

    # ---- toolbox scopes (approval card, tools dialog) --------------------------------------------
    def toolbox_of(self, tool_name: str) -> dict[str, str] | None:
        """The toolbox a tool name belongs to: {kind: "host"|"mcp", id, label, glob?}; None for harness tools."""
        remainder = self._host_tool_name(tool_name)
        if remainder is not None:
            if remainder in BUILTIN_NAMES or self.toolbox is None:
                return None
            entry = self.toolbox.resolve(remainder)
            if entry is None:
                return None
            return {"kind": "host", "id": entry["plugin"], "label": entry["plugin"]}
        parts = tool_name.split("__")
        if len(parts) >= 3 and parts[0] == "mcp" and parts[1] and parts[1] != MCP_SERVER_NAME:
            return {"kind": "mcp", "id": parts[1], "label": parts[1], "glob": f"mcp__{parts[1]}__*"}
        return None

    def host_toolbox_globs(self, plugin: str) -> list[str]:
        """Rule globs covering a plugin's host tools under every backend's naming (Claude and agy)."""
        stem = mcp_tool_name(plugin, "")  # "<plugin>_"
        return [f"{prefix}{stem}*" for prefix in _HOST_TOOL_PREFIXES]

    def allow_toolbox(self, agent_id: str, plugin: str) -> Agent:
        """Allow every granted tool of a plugin without asking: its specific 'ask' entries are dropped."""
        agent = self.get(agent_id)
        with self._lock:
            modes = {k: v for k, v in agent.access.tool_modes.items() if not k.startswith(f"{plugin}.")}
            modes[f"{plugin}.*"] = "allow"
            agent.access.tool_modes = modes
            self._touch(agent)
        self._save()
        self.release_pending(agent)
        return agent

    def decide(
        self, request_id: str, decision: str, remember: str = "none", pattern: str | None = None, note: str = "",
        scope: str | None = None, share: str = "agent",
    ) -> dict[str, Any]:
        """Answer an approval. Like ApprovalBroker.decide, and "toolbox" is resolved here for host tools."""
        if scope != "toolbox" or decision != ALLOW:
            glob = None
            if scope == "toolbox":
                pending = next((p for p in self.broker.list_pending() if p["id"] == request_id), None)
                info = self.toolbox_of(pending["tool_name"]) if pending else None
                glob = (info or {}).get("glob") or (pending or {}).get("tool_name")
            return self.broker.decide(request_id, decision, remember, pattern, note=note, scope=scope, share=share,
                                      tool_glob=glob)
        pending = next((p for p in self.broker.list_pending() if p["id"] == request_id), None)
        if pending is None:
            raise KeyError(f"No pending request {request_id}")
        info = self.toolbox_of(pending["tool_name"])
        if info is None:
            raise ValueError("This tool does not belong to a toolbox")
        if info["kind"] == "mcp":
            return self.broker.decide(request_id, decision, note=note, scope="toolbox", share=share, tool_glob=info["glob"])
        if share == "all":
            for glob in self.host_toolbox_globs(info["id"]):
                self.broker.add_rule(glob, "*", ALLOW)
            result = self.broker.decide(request_id, decision, note=note, scope="call")
            self.broker.release_covered()
            return result
        result = self.broker.decide(request_id, decision, note=note, scope="call")
        self.allow_toolbox(pending["agent_id"], info["id"])
        return result

    def custom_rules(self, agent_id: str, catalog: list[dict[str, str]] | None = None) -> dict[str, list[str]]:
        """{"plugin.capability": ["allow git *", "deny *"]}: finer broker rules (a pattern other than "*", or any
        deny rule) that apply to this agent's host tools, whatever backend naming they were saved under."""
        if self.toolbox is None:
            return {}
        rules = [r for r in self.broker.list_rules()
                 if r["task_id"] in ("", agent_id) and (r["pattern"] != "*" or r["decision"] == DENY)]
        if not rules:
            return {}
        out: dict[str, list[str]] = {}
        for entry in catalog if catalog is not None else self.toolbox.catalog():
            names = [f"{prefix}{entry['mcp_name']}" for prefix in _HOST_TOOL_PREFIXES]
            for r in rules:
                if any(fnmatch.fnmatchcase(n, t.strip()) for n in names for t in r["tool"].split("|")):
                    out.setdefault(entry["name"], []).append(f"{r['decision']} {r['pattern']}")
        return out

    def _sync_skills(self, agent: Agent) -> None:
        """Hand the agent's backend the skills that match its current access (see Backend.write_skills)."""
        from mcp_host.plugins.agents import skills as agent_skills

        backend = self.backends.get(agent.backend)
        if backend is None:
            return
        try:
            if self.toolbox is not None:
                skills = agent_skills.agent_skills(self.toolbox, agent.access)
            else:
                skills = [agent_skills.builtin_skill()] if agent.access.builtin else []
            backend.write_skills(self._state_root / agent.id, skills)
        except Exception:  # noqa: BLE001 - skills are guidance; never block a launch or an access change
            pass

    # ---- gate 1: decisions --------------------------------------------------------------------
    def _host_tool_name(self, tool_name: str) -> str | None:
        for prefix in _HOST_TOOL_PREFIXES:
            if tool_name.startswith(prefix):
                return tool_name[len(prefix):]
        return None

    def _precheck(
        self, agent: Agent, tool_name: str, tool_input: dict[str, Any], kind: str, extra_paths: list[str] | None = None
    ) -> tuple[str, str] | None:
        """Decisions the policy makes by itself (host tool grants, folder access). None = ask the broker."""
        if tool_name in _INTERNAL_TOOLS and agent.access.approval_mode != "deny_all":
            # Agent bookkeeping that touches nothing outside the session (loading tool schemas, todo lists).
            return (ALLOW, "Internal agent tool")
        remainder = self._host_tool_name(tool_name)
        if remainder in BUILTIN_NAMES:  # built-in tools are never host tools and cannot be shadowed by them
            if not agent.access.builtin:
                decision = (DENY, "Built-in tools are turned off for this agent")
            elif agent.access.approval_mode == "deny_all":
                decision = (DENY, "Approval mode is deny_all")
            else:
                decision = (ALLOW, f"Built-in tool {remainder}")
        elif remainder is not None and self.toolbox is not None:
            entry = self.toolbox.resolve(remainder)
            if entry is None or not agent.access.tool_granted(entry["name"]):
                decision = (DENY, "Host tool is not granted to this agent")
            elif agent.access.approval_mode == "deny_all":
                decision = (DENY, "Approval mode is deny_all")
            elif agent.access.tool_mode(entry["name"]) == "ask":
                return None  # granted, but the creator wants to be asked: the broker (rules, mode, human) decides
            else:
                decision = (ALLOW, f"Granted host tool {entry['name']}")
        else:
            reason = check_paths(agent.access, tool_name, tool_input, agent.cwd, kind, extra_paths)
            if reason:
                decision = (DENY, reason)
            elif (
                guess_kind(tool_name, kind) in ("read", "search")
                and (extract_paths(tool_name, tool_input) or extra_paths)
                and agent.access.approval_mode != "deny_all"
            ):
                # A granted folder is itself the permission to read it (FluentOS tier 0: read-only, auto-approved).
                decision = (ALLOW, "Read inside a folder granted to this agent")
            else:
                return None
        self.broker.record(agent.id, tool_name, tool_input, decision[0], decision[1], auto=True)
        return decision

    def hook_decision(self, agent_id: str, token: str, body: dict[str, Any]) -> dict[str, Any]:
        """Answer a PreToolUse hook right away: allow, deny or ask (never blocks on a human)."""
        agent = self.authorize(agent_id, token)
        if agent is None:
            raise PermissionError("unknown agent or bad token")
        call = self.backends[agent.backend].parse_hook(body)
        kind = guess_kind(call.tool_name)
        decided = self._precheck(agent, call.tool_name, call.tool_input, kind)
        if decided is None:
            decided = self.broker.evaluate_and_record(
                call.tool_name, call.tool_input, agent.id, kind=kind, mode=agent.access.approval_mode
            )
        return self.backends[agent.backend].format_hook_response(*decided)

    def _permission(self, agent: Agent, run: _Run, params: dict[str, Any]) -> dict[str, Any]:
        """session/request_permission: block until policy, a rule or a human decides."""
        call = params.get("toolCall") or {}
        options = params.get("options") or []
        meta = (call.get("_meta") or {}).get("claudeCode") or {}
        # Claude puts the tool name in _meta; Antigravity sends it as a top-level `name` (its title is prose).
        tool_name = str(meta.get("toolName") or call.get("name") or call.get("title") or call.get("kind") or "tool")
        raw = call.get("rawInput") if call.get("rawInput") is not None else call.get("args")
        tool_input = raw if isinstance(raw, dict) else ({"value": raw} if raw is not None else {})
        kind = str(call.get("kind") or "")
        title = str(call.get("title") or tool_name)
        locations = call.get("locations") or []
        paths = [str(loc.get("path")) for loc in locations if isinstance(loc, dict) and loc.get("path")]

        note = ""
        decided = self._precheck(agent, tool_name, tool_input, kind, paths)
        if decided is not None:
            decision, reason = decided
        else:
            decision, reason, note = self.broker.request_detailed(
                tool_name, tool_input, agent.id, agent.cwd, agent_name=agent.name, title=title, kind=kind,
                locations=locations, mode=agent.access.approval_mode,
            )
        if run.cancelled or run.stopping:
            return {"outcome": {"outcome": "cancelled"}}
        option = self._option_for(options, ALLOW if decision == ALLOW else DENY)
        if option is None:
            return {"outcome": {"outcome": "cancelled"}}
        if decision == DENY and note:
            self._queue_note(agent, run, title, note)
        return {"outcome": {"outcome": "selected", "optionId": option}}

    @staticmethod
    def _option_for(options: list[dict[str, Any]], decision: str) -> str | None:
        wanted = _ALLOW_KINDS if decision == ALLOW else _REJECT_KINDS
        for kind in wanted:
            for opt in options:
                if opt.get("kind") == kind and opt.get("optionId"):
                    return str(opt["optionId"])
        return None

    def _queue_note(self, agent: Agent, run: _Run, title: str, note: str) -> None:
        """A deny with instructions becomes the agent's next user message so it can re-plan."""
        text = f"The user denied the tool call \"{title}\" and says: {note}"
        with self._lock:
            agent.queue.append(text)
            self._touch(agent)

    # ---- ACP fs ------------------------------------------------------------------------------------
    def _fs_path(self, agent: Agent, params: dict[str, Any], kind: str) -> str:
        path = str(params.get("path", ""))
        if not path:
            raise ACPError(-32602, "path is required")
        reason = check_paths(agent.access, f"fs/{kind}", {"path": path}, agent.cwd, kind="read" if kind == "read" else "edit")
        if reason:
            raise ACPError(-32602, reason)
        return path if os.path.isabs(path) else os.path.join(agent.cwd, path)

    def _fs_read(self, agent: Agent, params: dict[str, Any]) -> dict[str, Any]:
        path = self._fs_path(agent, params, "read")
        try:
            text = Path(path).read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError as exc:
            raise ACPError(-32002, f"File not found: {path}") from exc
        line, limit = params.get("line"), params.get("limit")
        if line or limit:
            lines = text.splitlines(keepends=True)
            start = max(int(line or 1) - 1, 0)
            text = "".join(lines[start:start + int(limit)] if limit else lines[start:])
        return {"content": text}

    def _fs_write(self, agent: Agent, params: dict[str, Any]) -> None:
        path = self._fs_path(agent, params, "write")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(str(params.get("content", "")), encoding="utf-8")
        return None

    # ---- notifications ----------------------------------------------------------------------------
    def _notify(self, agent: Agent, text: str, urgency: str = "info", data: Any = None) -> dict[str, Any]:
        return self.notifications.add(agent.id, agent.name, text, urgency, data)

    def notify_creator(self, agent_id: str, text: str, urgency: str = "info", data: Any = None) -> dict[str, Any]:
        """A notification from an agent to its creator; a question or blocker also shows in its status line."""
        agent = self.get(agent_id)
        item = self._notify(agent, text, urgency, data)
        if urgency in ("question", "blocker"):
            with self._lock:
                agent.attention = f"{urgency.capitalize()}: {item['text']}".splitlines()[0][:200]
                self._touch(agent)
        return item

    def _on_notification_added(self, item: dict[str, Any]) -> None:
        self._emit({"type": "notification", "notification": item})
        self.bump()

    # ---- broker events -------------------------------------------------------------------------------
    def _on_broker_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "changed":
            self.bump()
            return
        if kind == "approval":
            approval = event["approval"] = {**event["approval"], "toolbox": self.toolbox_of(event["approval"]["tool_name"])}
            with self._lock:
                agent, run = self._agents.get(approval["agent_id"]), self._runs.get(approval["agent_id"])
                if agent is not None and run is not None:
                    run.pending[approval["id"]] = approval["title"]
                    self._pending_owner[approval["id"]] = agent.id
                    self._touch(agent)
                else:
                    agent = None
            if agent is not None:
                self._notify(agent, f"Approval needed: {approval['title']}", "question",
                             {"approval_id": approval["id"], "tool_name": approval.get("tool_name", "")})
        elif kind == "approval_resolved":
            with self._lock:
                owner = self._pending_owner.pop(event["id"], None)
                agent, run = self._agents.get(owner or ""), self._runs.get(owner or "")
                if run is not None:
                    run.pending.pop(event["id"], None)
                if agent is not None:
                    self._touch(agent)
        else:
            return
        self._emit(event)
