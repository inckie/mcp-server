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

_MAX_WAIT_SEC = 25.0  # mcp_http_bridge.py gives up on a request after 30 s


def _settings_dir() -> Path:
    return Path(__file__).resolve().parents[4] / ".settings"  # repo root (…/src/mcp_host/plugins/agents)


class AgentsPlugin(Plugin):
    name = "agents"
    description = (
        "Run long-lived coding agents (Claude Code, Google Antigravity): create and stop them, chat with them, "
        "see what each is doing, and control which host tools and folders each one may use. "
        "Approvals and access changes happen in the web UI, never through these tools."
    )

    def __init__(
        self,
        rules_path: str | Path | None = None,
        approval_timeout: float | None = None,
        state_root: str | Path | None = None,
        config_path: str | Path | None = None,
        options_path: str | Path | None = None,
        backends: dict[str, Backend] | None = None,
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
            """
            agent = manager.create(backend, name, cwd, model, tools, dirs, approval_mode, prompt, config=config or None)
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
        ) -> dict[str, Any]:
            """Replace what an agent may use. Omitted parts stay as they are; takes effect immediately.

            agent_id: The agent.
            tools: Granted host tools, "plugin.capability" or globs like "datetime.*".
            dirs: Granted folders as [{"path": ..., "mode": "read" or "rw"}].
            approval_mode: ask, allow_reads, allow_all or deny_all.
            """
            return manager.summary(manager.set_access(agent_id, tools, dirs, approval_mode).id)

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

        # Deliberately no tool to approve requests or edit rules: an orchestrating agent must not
        # approve its own children's requests. That only happens in the web UI.
        for fn in (list_backends, create_agent, list_agents, get_agent, send_message, cancel_turn,
                   stop_agent, start_agent, delete_agent, set_agent_access, set_agent_option, list_backend_options, get_ui_url):
            host.register_capability(self.name, fn.__name__, fn)


def get_plugin() -> Plugin:
    return AgentsPlugin()
