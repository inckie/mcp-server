"""Web routes of the agents plugin, mounted by the host at /plugins/agents/ (see docs/agents-plugin.md)."""
from __future__ import annotations

import json
import queue
from http import HTTPStatus
from typing import Any, Iterator

from mcp_host.plugins.agents.approvals import ApprovalBroker
from mcp_host.plugins.agents.manager import AgentManager
from mcp_host.plugins.agents.mcp_endpoint import AgentMCPEndpoint
from mcp_host.plugins.agents.web_ui import render_agents_page
from mcp_host.web import WebRequest

_CREATE_FIELDS = ("backend", "name", "cwd", "model", "tools", "dirs", "approval_mode", "prompt", "config")


class AgentsWeb:
    def __init__(self, manager: AgentManager, broker: ApprovalBroker, endpoint: AgentMCPEndpoint) -> None:
        self._manager = manager
        self._broker = broker
        self._endpoint = endpoint

    # ---- state ------------------------------------------------------------------
    def state(self) -> dict[str, Any]:
        m = self._manager
        rules = [{**r, "agent_id": r["task_id"]} for r in self._broker.list_rules()]
        toolbox = m.toolbox
        return {
            "version": m.version,
            "agents": m.summaries(),
            "pending": self._broker.list_pending(),
            "rules": rules,
            "backends": m.backend_info(),
            "host_tools": [
                {"name": e["name"], "plugin": e["plugin"], "description": e["description"]}
                for e in (toolbox.catalog() if toolbox else [])
            ],
        }

    def _events(self) -> Iterator[str | None]:
        q, snapshot = self._manager.subscribe()
        try:
            for event in snapshot:
                yield f"data: {json.dumps(event)}\n\n"
            while True:
                try:
                    event = q.get(timeout=15)
                except queue.Empty:
                    yield None
                    continue
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            self._manager.unsubscribe(q)

    # ---- dispatch -----------------------------------------------------------------
    def handle(self, req: WebRequest) -> None:
        parts = [p for p in req.path.split("/") if p]
        if req.method in ("GET", "HEAD"):
            self._get(req, parts)
        elif req.method == "POST":
            self._post(req, parts)
        else:
            req.not_found()

    def _get(self, req: WebRequest, parts: list[str]) -> None:
        m = self._manager
        if not parts or parts == ["index.html"]:
            req.send_html(render_agents_page())
        elif parts == ["api", "state"]:
            since = int(req.arg("since", "0") or 0)
            wait = min(float(req.arg("wait", "0") or 0), 30.0)
            if since and wait > 0:
                m.wait_for_change(since, wait)
            req.send_json(HTTPStatus.OK, self.state())
        elif len(parts) == 3 and parts[:2] == ["api", "agents"]:
            limit = int(req.arg("transcript", "200") or 200)
            req.send_json(HTTPStatus.OK, m.detail(parts[2], limit))
        elif len(parts) == 4 and parts[:2] == ["api", "backends"] and parts[3] == "options":
            req.send_json(HTTPStatus.OK, m.backend_options(parts[2]))
        elif parts == ["api", "events"]:
            req.stream_events(self._events())
        elif len(parts) == 2 and parts[0] == "mcp":
            self._endpoint.handle(req, parts[1])
        else:
            req.not_found()

    def _post(self, req: WebRequest, parts: list[str]) -> None:
        if len(parts) == 2 and parts[0] == "mcp":
            self._endpoint.handle(req, parts[1])
            return
        body = req.json()
        if len(parts) == 2 and parts[0] == "hook":
            token = req.headers.get("X-Approval-Token", "")
            try:
                response = self._manager.hook_decision(parts[1], token, body)
            except PermissionError as exc:
                req.send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)})
                return
            req.send_json(HTTPStatus.OK, response)
            return
        m, b = self._manager, self._broker
        route = "/".join(parts)
        if route == "api/agents":
            agent = m.create(**{k: body[k] for k in _CREATE_FIELDS if k in body})
            result: Any = m.summary(agent.id)
        elif len(parts) == 5 and parts[:2] == ["api", "backends"] and parts[3:] == ["options", "refresh"]:
            result = m.backend_options(parts[2], refresh=True)
        elif len(parts) == 4 and parts[:2] == ["api", "agents"]:
            result = self._agent_action(parts[2], parts[3], body)
        elif route == "api/decide":
            result = b.decide(
                str(body.get("id", "")),
                str(body.get("decision", "")),
                remember=str(body.get("remember", "none")),
                pattern=body.get("pattern") or None,
                note=str(body.get("note", "") or ""),
            )
        elif route == "api/rules":
            result = b.add_rule(
                tool=str(body.get("tool", "")),
                pattern=str(body.get("pattern", "*")),
                decision=str(body.get("decision", "allow")),
                task_id=str(body.get("agent_id", "") or ""),
            )
            result["agent_id"] = result["task_id"]
        elif route == "api/rules/delete":
            result = {"deleted": b.delete_rule(str(body.get("id", "")))}
        else:
            req.not_found()
            return
        req.send_json(HTTPStatus.OK, result)

    def _agent_action(self, agent_id: str, action: str, body: dict[str, Any]) -> dict[str, Any]:
        m = self._manager
        extra: dict[str, Any] = {}
        if action == "message":
            extra = m.send_message(agent_id, str(body.get("text", "")))
        elif action == "cancel":
            m.cancel_turn(agent_id)
        elif action == "stop":
            m.stop(agent_id)
        elif action == "start":
            m.start(agent_id)
        elif action == "access":
            m.set_access(agent_id, body.get("tools"), body.get("dirs"), body.get("approval_mode"))
        elif action == "config":
            m.set_config(agent_id, str(body.get("configId", "")), str(body.get("value", "")))
        elif action == "delete":
            m.delete(agent_id)
            return {"deleted": True, "id": agent_id}
        else:
            raise KeyError(f"unknown action '{action}'")
        return {**m.summary(agent_id), **extra}
