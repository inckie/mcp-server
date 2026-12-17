from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from mcp_host.host import MCPHost
from mcp_host.plugin_api import Plugin
from mcp_host.plugins.agents.approvals import ApprovalBroker
from mcp_host.plugins.agents.backends import Backend, default_backends
from mcp_host.plugins.agents.manager import AgentManager
from mcp_host.plugins.agents.mcp_endpoint import AgentMCPEndpoint, HostToolbox
from mcp_host.plugins.agents.web import AgentsWeb

_DEFAULT_EVENT_TYPES = ("turn_finished", "approval", "notification", "agent_error", "channel_message")
_MAX_WAIT_SEC = 25.0  # mcp_http_bridge.py gives up on a request after 30 s


def _settings_dir() -> Path:
    return Path(__file__).resolve().parents[4] / ".settings"  # repo root (…/src/mcp_host/plugins/agents)


class AgentsPlugin(Plugin):
    name = "agents"
    description = (
        "Run long-lived coding agents (Claude Code, Google Antigravity): create and stop them, chat with them, "
        "see what each is doing, and control which host tools and folders each one may use. "
        "Also hosts chat channels shared by humans and agents, and notifications from agents to their creator. "
        "Approvals and access changes happen in the web UI, never through these tools."
    )

    skill_summary = "Create and orchestrate Claude Code / Antigravity agents, chat channels and notifications."
    skill = """\
You orchestrate agents; a human approves their tool calls in the web UI, never through these tools.

**Run an agent.** `create_agent(backend, name, cwd, tools=[...], dirs=[...], prompt=...)` (see `list_backends`; models and thinking levels from `list_backend_options`). Then `send_message(agent_id, text)` waits up to ~20 s for the turn to end and returns the reply; if it is still working, do not resend: loop `wait_for_events(since=cursor)`.

**Event loop.** The first `wait_for_events(since=0)` only returns a cursor `next`. Pass `next` as `since` in every following call; it returns `turn_finished`, `approval`, `notification`, `agent_error` and `channel_message` events (filter with `types` / `agent_ids`). Use `get_agent(agent_id)` for status and recent transcript, `cancel_turn` to interrupt, `stop_agent` / `start_agent` / `delete_agent` for lifecycle.

**Approvals.** An agent whose status is `waiting_approval` is blocked on a human. You cannot approve for it. Call `get_ui_url` and tell the user to open it; keep doing other work or wait for the `approval` event to clear.

**Access.** `set_agent_access(agent_id, tools=["datetime.*"], dirs=[{"path": ..., "mode": "read"|"rw"}], approval_mode=...)` replaces the granted host tools and folders, effective immediately. Grant the least that works. `builtin` toggles the agent's chat/notify tools; `self_join` lets it join channels itself.

**Teams.** `chat_create_channel`, then `add_agent_to_channel(agent_id, channel, notify="mentions")`. Agents see channel messages as `[#channel] sender: text` and answer with their own `chat_post`. Post as yourself with `chat_post(channel, sender, text)` and `@name` the agent to wake it; `chat_wait` / `chat_read` follow the conversation.

**Notifications.** Agents call `notify_creator` for questions, blockers and results. Read them with `list_notifications` (or the `notification` events) and `mark_notifications_read`. Answer a `question` by `send_message` to that agent.
"""

    def __init__(
        self,
        rules_path: str | Path | None = None,
        approval_timeout: float | None = None,
        state_root: str | Path | None = None,
        config_path: str | Path | None = None,
        options_path: str | Path | None = None,
        backends: dict[str, Backend] | None = None,
        chat_db_path: str | Path | None = None,
        notifications_path: str | Path | None = None,
    ) -> None:
        settings = _settings_dir()
        if approval_timeout is None:
            approval_timeout = float(os.environ.get("AGENTS_APPROVAL_TIMEOUT", "300") or 300)
        self.broker = ApprovalBroker(rules_path if rules_path is not None else settings / "agents_rules.json",
                                     approval_timeout=approval_timeout)
        self.manager = AgentManager(
            self.broker,
            backends if backends is not None else default_backends(),
            web_url=lambda: self.web_url,
            state_root=state_root if state_root is not None else settings / "agents",
            config_path=config_path if config_path is not None else settings / "agents.json",
            options_path=options_path if options_path is not None else settings / "agents_backend_options.json",
            chat_db_path=chat_db_path,  # None = .data/agent_chat.db (AGENT_CHAT_DB_PATH), where the old agent_chat kept it
            notifications_path=notifications_path if notifications_path is not None
            else (Path(config_path).parent if config_path else settings) / "agents_notifications.json",
        )
        self._host: MCPHost | None = None
        self.endpoint: AgentMCPEndpoint | None = None
        self.web: AgentsWeb | None = None

    @property
    def web_url(self) -> str:
        """URL of the agents UI served by the host, or "" when no web server is running."""
        return (self._host.get_web_url(self.name) if self._host is not None else None) or ""

    def close(self) -> None:
        self.manager.close()

    def _view(self, agent_id: str, transcript_limit: int = 20) -> dict[str, Any]:
        view = self.manager.detail(agent_id, transcript_limit)
        view["pending_approvals"] = [p for p in self.broker.list_pending() if p["agent_id"] == agent_id]
        if view["pending_approvals"] or view["status"] == "waiting_approval":
            view["approval_ui"] = self.web_url
        return view

    def register(self, host: MCPHost) -> None:
        self._host = host
        manager = self.manager
        channels = manager.channels
        manager.toolbox = HostToolbox(host, exclude_plugins=(self.name,))
        self.endpoint = AgentMCPEndpoint(manager.toolbox, manager)
        self.web = AgentsWeb(manager, self.broker, self.endpoint)
        host.add_on_tools_changed_callback(lambda: (self.endpoint.notify_tools_changed(), manager.bump()))
        host.register_web_ui(self.name, self.web.handle, title="Agents", origin_exempt=("/hook/", "/mcp/"))

        def list_backends() -> list[dict[str, Any]]:
            """List the agent backends (claude, antigravity) and whether each is installed."""
            return manager.backend_info()

        def create_agent(
            backend: str,
            name: str = "",
            cwd: str = "",
            model: str = "",
            tools: list[str] = [],
            dirs: list[dict] = [],
            approval_mode: str = "ask",
            prompt: str = "",
            config: dict[str, str] = {},
            channels: list[Any] = [],
            builtin: bool = True,
            self_join: bool = False,
        ) -> dict[str, Any]:
            """Create and start an agent, optionally with a first prompt.

            backend: "claude" or "antigravity" (see list_backends).
            name: Display name.
            cwd: Absolute project folder the agent works in (always readable and writable by it).
            model: Optional model id; empty = the agent's default.
            tools: Host MCP tools the agent may use, "plugin.capability" or globs like "datetime.*".
            dirs: Extra folders as [{"path": ..., "mode": "read" or "rw"}].
            approval_mode: ask, allow_reads, allow_all or deny_all.
            prompt: Optional first message.
            config: Session options as {config_id: value}, e.g. {"model": "opus", "thought_level": "high"}; the
                choices come from list_backend_options. "model" above is shorthand for config["model"].
            channels: Channels to join, as names or [{"name": ..., "notify": "mentions"|"all"|"none"}].
            builtin: Give the agent its built-in chat and notify_creator tools (default on).
            self_join: Let the agent join and leave channels itself (default off).
            """
            agent = manager.create(backend, name, cwd, model, tools, dirs, approval_mode, prompt, config=config or None,
                                   channels=channels or None, builtin=builtin, self_join=self_join)
            manager.wait_settled(agent.id, 10.0)
            return self._view(agent.id, 5)

        def list_agents() -> list[dict[str, Any]]:
            """List agents with their status and what each is doing now."""
            return manager.summaries()

        def get_agent(agent_id: str, wait_seconds: float = 0.0, transcript_limit: int = 20) -> dict[str, Any]:
            """Get an agent's status, status line and recent transcript.

            agent_id: The id from create_agent or list_agents.
            wait_seconds: Block up to this long (max 25) while the agent is starting or working.
            transcript_limit: How many recent transcript items to return.
            """
            manager.get(agent_id)
            if wait_seconds > 0:
                manager.wait_settled(agent_id, min(wait_seconds, _MAX_WAIT_SEC))
            return self._view(agent_id, transcript_limit)

        def send_message(agent_id: str, text: str, wait_seconds: float = 20.0) -> dict[str, Any]:
            """Send a chat message to an agent and wait for its turn to end (max 25 s).

            agent_id: The agent to talk to. A busy agent queues the message.
            text: The message.
            wait_seconds: How long to wait for the reply; if not done, poll get_agent.
            """
            agent = manager.get(agent_id)
            before = agent.seq
            sent = manager.send_message(agent_id, text)
            if not sent["queued"]:
                manager.wait_settled(agent_id, min(max(wait_seconds, 0.0), _MAX_WAIT_SEC))
            view = self._view(agent_id, 0)
            new_items = [i for i in manager.detail(agent_id, None)["transcript"] if i["id"] > before]
            view.update(queued=sent["queued"], new_items=new_items[-50:],
                        reply="".join(i["text"] for i in new_items if i["type"] == "agent"))
            return view

        def cancel_turn(agent_id: str) -> dict[str, Any]:
            """Interrupt the agent's current turn (queued messages are dropped)."""
            return manager.summary(manager.cancel_turn(agent_id).id)

        def stop_agent(agent_id: str) -> dict[str, Any]:
            """Stop the agent's process. Its configuration is kept; start_agent brings it back."""
            return manager.summary(manager.stop(agent_id).id)

        def start_agent(agent_id: str) -> dict[str, Any]:
            """Start a stopped agent with a fresh session."""
            return manager.summary(manager.start(agent_id).id)

        def delete_agent(agent_id: str) -> dict[str, Any]:
            """Stop and remove an agent."""
            manager.delete(agent_id)
            return {"deleted": True, "id": agent_id}

        def set_agent_access(
            agent_id: str,
            tools: list[str] | None = None,
            dirs: list[dict] | None = None,
            approval_mode: str | None = None,
            builtin: bool | None = None,
            self_join: bool | None = None,
        ) -> dict[str, Any]:
            """Replace what an agent may use. Omitted parts stay as they are; takes effect immediately.

            agent_id: The agent.
            tools: Granted host tools, "plugin.capability" or globs like "datetime.*".
            dirs: Granted folders as [{"path": ..., "mode": "read" or "rw"}].
            approval_mode: ask, allow_reads, allow_all or deny_all.
            builtin: Whether the agent has its built-in chat and notify_creator tools.
            self_join: Whether the agent may join and leave channels by itself.
            """
            return manager.summary(manager.set_access(agent_id, tools, dirs, approval_mode, builtin, self_join).id)

        def set_agent_option(agent_id: str, config_id: str, value: str) -> dict[str, Any]:
            """Change a session option (model, thinking level) of an agent; live when it runs, else saved for the next start.

            agent_id: The agent.
            config_id: Option id from the agent's config_options, e.g. "model" or "thought_level".
            value: The new value (an option's "value", e.g. "opus").
            """
            return manager.summary(manager.set_config(agent_id, config_id, value).id)

        def list_backend_options(backend: str, refresh: bool = False) -> dict[str, Any]:
            """Models and thinking levels a backend offers (probed once, then cached).

            backend: "claude" or "antigravity".
            refresh: Probe again instead of using the cache.
            """
            return manager.backend_options(backend, refresh)

        def get_ui_url() -> dict[str, Any]:
            """URL of the agents web UI, where a human approves tool calls and edits access."""
            url = self.web_url
            return {
                "url": url,
                "running": bool(url),
                "error": "" if url else "Web dashboard is not running (start with serve-http, or serve --web).",
                "pending": len(self.broker.list_pending()),
            }

        def wait_for_events(
            since: int = 0, types: list[str] = [], agent_ids: list[str] = [], wait_seconds: float = 20.0
        ) -> dict[str, Any]:
            """Wait (max 25 s) for events about the agents; returns {events, next}. Pass `next` as `since` in the next call.

            since: Cursor from the previous call. 0 returns only a cursor (no backlog), so the first call is cheap.
            types: Event types to keep; empty = turn_finished, approval, notification, agent_error, channel_message.
                Others: agent, transcript, approval_resolved, agent_deleted, channel_members, channel_deleted.
            agent_ids: Only events about these agents; empty = all.
            wait_seconds: How long to wait when nothing matches yet.
            """
            if not since:
                return {"events": [], "next": manager.latest_seq()}
            wanted = types or list(_DEFAULT_EVENT_TYPES)
            return manager.poll_events(since, wanted, agent_ids, min(max(wait_seconds, 0.0), _MAX_WAIT_SEC))

        def list_notifications(unread_only: bool = True, limit: int = 50) -> dict[str, Any]:
            """Notifications from agents to their creator (questions, blockers, finished turns, approvals needed).

            unread_only: Skip those already marked read.
            limit: Newest N.
            """
            return {"notifications": manager.notifications.list(unread_only, limit),
                    "unread": manager.notifications.unread_count()}

        def mark_notifications_read(ids: list[int] = []) -> dict[str, Any]:
            """Mark notifications read. ids: the ids to mark; empty marks all."""
            marked = manager.notifications.mark_read(ids)
            manager.bump()
            return {"marked": marked, "unread": manager.notifications.unread_count()}

        def chat_list_channels() -> dict[str, Any]:
            """List the chat channels (topic, members, last message id, unread count for the creator)."""
            return {"ui_url": self.web_url, "creator": channels.creator, "channels": channels.state()}

        def chat_create_channel(channel: str, topic: str = "") -> dict[str, Any]:
            """Create a channel (or update its topic). Names are lower-case [a-z0-9_-]."""
            return {"ui_url": self.web_url, **channels.create_channel(channel, topic)}

        def chat_read(channel: str, since_id: int = 0, limit: int = 50, mention_handle: str | None = None) -> dict[str, Any]:
            """Read channel messages after since_id (0 = the latest `limit`), optionally only those mentioning a handle or @all."""
            return channels.store.read_messages(channel, since_id=since_id, limit=limit, mention_handle=mention_handle)

        def chat_post(channel: str, sender: str, text: str, reply_to: int | None = None) -> dict[str, Any]:
            """Post to a channel as `sender` (a handle). @name mentions deliver the message to that agent; @all to every member."""
            return {"ui_url": self.web_url, "message": channels.store.post_message(channel, sender, text, reply_to)}

        def chat_wait(
            channel: str, handle: str, since_id: int = 0, timeout_sec: float = 25.0, only_mentions: bool = True
        ) -> dict[str, Any]:
            """Wait (max 25 s) for messages from others in a channel, for `handle` only when only_mentions. Returns {timed_out, last_id, messages}."""
            return channels.store.wait_for_messages(channel, handle, since_id, min(max(timeout_sec, 0.05), _MAX_WAIT_SEC),
                                                    only_mentions)

        def chat_join(channel: str, handle: str, description: str = "") -> dict[str, Any]:
            """Join a channel as a handle (for clients that are not managed agents)."""
            joined = channels.store.join_channel(channel, handle, description=description)
            backlog = channels.store.read_messages(joined["channel"], since_id=0, limit=25)
            return {**joined, "ui_url": self.web_url, "last_id": backlog["last_id"], "recent_messages": backlog["messages"]}

        def chat_leave(channel: str, handle: str) -> dict[str, Any]:
            """Remove a handle from a channel."""
            return channels.store.leave_channel(channel, handle)

        def add_agent_to_channel(agent_id: str, channel: str, notify: str = "mentions") -> dict[str, Any]:
            """Add a managed agent to a channel, or change its notify mode.

            notify: mentions (deliver @name and @all messages), all (every message) or none (never deliver; it can chat_read).
            """
            res = channels.add_agent(agent_id, channel, notify)
            return {"channel": res["channel"], "members": channels.members(res["channel"])}

        def remove_agent_from_channel(agent_id: str, channel: str) -> dict[str, Any]:
            """Remove a managed agent from a channel."""
            res = channels.remove_agent(agent_id, channel)
            return {"channel": res["channel"], "removed": res["removed"], "members": channels.members(res["channel"])}

        # Deliberately no tool to approve requests or edit rules: an orchestrating agent must not
        # approve its own children's requests. That only happens in the web UI.
        for fn in (list_backends, create_agent, list_agents, get_agent, send_message, cancel_turn,
                   stop_agent, start_agent, delete_agent, set_agent_access, set_agent_option, list_backend_options, get_ui_url,
                   wait_for_events, list_notifications, mark_notifications_read, chat_list_channels, chat_create_channel,
                   chat_read, chat_post, chat_wait, chat_join, chat_leave, add_agent_to_channel,
                   remove_agent_from_channel):
            host.register_capability(self.name, fn.__name__, fn)


def get_plugin() -> Plugin:
    return AgentsPlugin()
