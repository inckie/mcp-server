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

_CREATE_FIELDS = ("backend", "name", "cwd", "model", "tools", "dirs", "approval_mode", "prompt", "config",
                  "channels", "access")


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
            "channels": m.channels.state(),
            "notifications_unread": m.notifications.unread_count(),
            "creator": m.channels.creator,
        }

    @staticmethod
    def _sse(event: dict[str, Any]) -> str:
        head = f"id: {event['seq']}\n" if "seq" in event else ""
        return f"{head}data: {json.dumps(event)}\n\n"

    def _events(self, since: int | None = None) -> Iterator[str | None]:
        """Without `since`: the present state, then live events. With it: replay from the log, then live."""
        q, snapshot = self._manager.subscribe(since)
        last = since or 0
        try:
            for event in snapshot:
                last = max(last, event.get("seq", 0))
                yield self._sse(event)
            while True:
                try:
                    event = q.get(timeout=15)
                except queue.Empty:
                    yield None
                    continue
                if event.get("seq", 0) <= last and since is not None:
                    continue  # already replayed
                yield self._sse(event)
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
            since = req.arg("since", "")
            if not since and req.headers.get("Last-Event-ID", "").isdigit():
                since = req.headers["Last-Event-ID"]
            req.stream_events(self._events(int(since) if since.isdigit() else None))
        elif parts == ["api", "events", "poll"]:
            wait = max(0.0, min(float(req.arg("wait", "0") or 0), 25.0))
            req.send_json(HTTPStatus.OK, m.poll_events(
                int(req.arg("since", "0") or 0), _csv(req.arg("types")), _csv(req.arg("agent_ids")), wait))
        elif len(parts) == 4 and parts[:2] == ["api", "channels"] and parts[3] == "messages":
            req.send_json(HTTPStatus.OK, m.channels.messages(
                parts[2], int(req.arg("since_id", "0") or 0), int(req.arg("limit", "200") or 200)))
        elif parts == ["api", "notifications"]:
            unread_only = req.arg("unread_only", "0").lower() in ("1", "true", "yes")
            req.send_json(HTTPStatus.OK, {
                "notifications": m.notifications.list(unread_only, int(req.arg("limit", "100") or 100)),
                "unread": m.notifications.unread_count()})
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
        elif route == "api/channels":
            result = m.channels.create_channel(str(body.get("name", "")), str(body.get("topic", "") or ""))
        elif len(parts) == 4 and parts[:2] == ["api", "channels"] and parts[3] in ("delete", "post", "members", "read"):
            result = self._channel_action(parts[2], parts[3], body)
        elif len(parts) == 5 and parts[:2] == ["api", "channels"] and parts[3:] == ["members", "remove"]:
            result = m.channels.remove_agent(str(body.get("agent_id", "")), parts[2])
        elif route == "api/notifications/read":
            ids = body.get("ids") or []
            if not isinstance(ids, list):
                raise ValueError("ids must be a list")
            marked = m.notifications.mark_read(ids)
            m.bump()
            result = {"marked": marked, "unread": m.notifications.unread_count()}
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
            m.set_access(agent_id, body.get("tools"), body.get("dirs"), body.get("approval_mode"),
                         builtin=body.get("builtin"), self_join=body.get("self_join"))
        elif action == "config":
            m.set_config(agent_id, str(body.get("configId", "")), str(body.get("value", "")))
        elif action == "delete":
            m.delete(agent_id)
            return {"deleted": True, "id": agent_id}
        else:
            raise KeyError(f"unknown action '{action}'")
        return {**m.summary(agent_id), **extra}

    def _channel_action(self, channel: str, action: str, body: dict[str, Any]) -> dict[str, Any]:
        c = self._manager.channels
        if action == "delete":
            return {"deleted": c.delete_channel(channel), "name": channel}
        if action == "post":
            reply_to = body.get("reply_to")
            return {"message": c.post_as_creator(channel, str(body.get("text", "")), int(reply_to) if reply_to else None)}
        if action == "members":
            res = c.add_agent(str(body.get("agent_id", "")), channel, str(body.get("notify") or "mentions"))
            return {"channel": res["channel"], "members": c.members(res["channel"])}
        return c.mark_read(channel, int(body.get("last_id", 0) or 0))


def _csv(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]
