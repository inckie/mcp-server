"""Per-agent MCP endpoint: each agent sees only the host tools it was granted (its "toolbox")."""
from __future__ import annotations

import hashlib
import json
import queue
import re
import threading
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, Iterator

from mcp_host.host import MCPHost
from mcp_host import skills as skill_lib
from mcp_host.plugins.agents import builtin_tools
from mcp_host.plugins.agents import skills as agent_skills
from mcp_host.schema_utils import schema_from_handler

if TYPE_CHECKING:
    from mcp_host.plugins.agents.manager import AgentManager
    from mcp_host.web import WebRequest

_MCP_PROTOCOL_VERSION = "2024-11-05"
_MAX_NAME = 50  # agents prefix names ("mcp__host__") and reject anything over 64 characters
_BAD_CHARS = re.compile(r"[^a-zA-Z0-9_-]")
_END = object()


def mcp_tool_name(plugin: str, capability: str) -> str:
    """`<plugin>_<capability>` limited to [a-zA-Z0-9_-]; long names get a hash suffix."""
    name = _BAD_CHARS.sub("_", f"{plugin}_{capability}")
    if len(name) > _MAX_NAME:
        digest = hashlib.sha1(f"{plugin}.{capability}".encode("utf-8")).hexdigest()[:8]
        name = f"{name[:41]}_{digest}"
    return name


class HostToolbox:
    """The host's tools as an agent sees them. The agents plugin's own tools are never offered."""

    def __init__(self, host: MCPHost, exclude_plugins: tuple[str, ...] = ("agents",)) -> None:
        self._host = host
        self._exclude = exclude_plugins

    @property
    def host(self) -> MCPHost:
        return self._host

    @property
    def exclude(self) -> tuple[str, ...]:
        return self._exclude

    def catalog(self) -> list[dict[str, str]]:
        """[{name: "plugin.capability", mcp_name, plugin, capability, description}] for enabled tools."""
        entries: list[dict[str, str]] = []
        used: set[str] = set(builtin_tools.BUILTIN_NAMES)  # a host tool can never take a built-in name
        for plugin in self._host.list_plugins():
            if plugin in self._exclude:
                continue
            try:
                caps = self._host.list_capabilities(plugin)
            except ValueError:
                continue
            for cap in caps:
                base = mcp_tool_name(plugin, cap)
                mcp_name, n = base, 2
                while mcp_name in used:
                    mcp_name = f"{base[:_MAX_NAME - 4]}_{n}"
                    n += 1
                used.add(mcp_name)
                try:
                    doc = (getattr(self._host.get_capability_handler(plugin, cap), "__doc__", "") or "").strip()
                except ValueError:
                    doc = ""
                entries.append({
                    "name": f"{plugin}.{cap}", "mcp_name": mcp_name, "plugin": plugin, "capability": cap,
                    "description": doc.splitlines()[0] if doc else "",
                })
        return entries

    def resolve(self, mcp_name: str) -> dict[str, str] | None:
        for entry in self.catalog():
            if entry["mcp_name"] == mcp_name:
                return entry
        return None

    def granted(self, policy: Any) -> list[dict[str, str]]:
        return [e for e in self.catalog() if policy.tool_granted(e["name"])]

    def definition(self, entry: dict[str, str]) -> dict[str, Any]:
        handler = self._host.get_capability_handler(entry["plugin"], entry["capability"])
        doc = (getattr(handler, "__doc__", "") or "").strip()
        return {
            "name": entry["mcp_name"],
            "description": doc or f"{entry['plugin']}.{entry['capability']}",
            "inputSchema": schema_from_handler(handler),
        }

    def call(self, entry: dict[str, str], arguments: dict[str, Any]) -> dict[str, Any]:
        result = self._host.invoke(entry["plugin"], entry["capability"], **arguments)
        if isinstance(result, dict) and isinstance(result.get("content"), list):
            return result
        if isinstance(result, str):
            text = result
        else:
            try:
                text = json.dumps(result)
            except TypeError:
                text = str(result)
        return {"content": [{"type": "text", "text": text}]}


class AgentMCPEndpoint:
    """JSON-RPC over POST plus an SSE stream (GET) for tools/list_changed, one per agent."""

    def __init__(self, toolbox: HostToolbox, manager: "AgentManager") -> None:
        self.toolbox = toolbox
        self._manager = manager
        self._lock = threading.Lock()
        self._streams: dict[str, list[queue.Queue]] = {}
        manager.on_tools_changed = self.notify_tools_changed
        manager.on_agent_closed = self.close_streams

    # ---- notifications ---------------------------------------------------------
    def notify_tools_changed(self, agent_id: str | None = None) -> None:
        message = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
        with self._lock:
            targets = [agent_id] if agent_id else list(self._streams)
            for aid in targets:
                for q in self._streams.get(aid, []):
                    q.put(message)

    def close_streams(self, agent_id: str) -> None:
        with self._lock:
            for q in self._streams.pop(agent_id, []):
                q.put(_END)

    def _stream(self, agent_id: str) -> Iterator[str | None]:
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._streams.setdefault(agent_id, []).append(q)
        try:
            yield ": connected\n\n"
            while True:
                try:
                    message = q.get(timeout=15)
                except queue.Empty:
                    yield None
                    continue
                if message is _END:
                    return
                yield f"event: message\ndata: {json.dumps(message)}\n\n"
        finally:
            with self._lock:
                if q in self._streams.get(agent_id, []):
                    self._streams[agent_id].remove(q)

    def skills_for(self, agent_id: str) -> list[dict[str, str]]:
        return agent_skills.agent_skills(self.toolbox, self._manager.access_of(agent_id))

    # ---- HTTP -----------------------------------------------------------------
    def handle(self, req: "WebRequest", agent_id: str) -> None:
        auth = req.headers.get("Authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if req.method == "POST":
            req.body()  # drain it even when refusing, or the client sees a reset connection
        agent = self._manager.authorize(agent_id, token)
        if agent is None:
            req.send_json(HTTPStatus.UNAUTHORIZED, {"error": "unknown agent or bad bearer token"})
            return
        if req.method == "GET":
            req.stream_events(self._stream(agent_id))
            return
        message = req.json()
        response = self._rpc(agent_id, message)
        if response is None:
            req.send(HTTPStatus.ACCEPTED, "")
        else:
            req.send_json(HTTPStatus.OK, response)

    def _rpc(self, agent_id: str, message: dict[str, Any]) -> dict[str, Any] | None:
        method = message.get("method")
        rid = message.get("id")
        params = message.get("params") or {}
        if not isinstance(method, str):
            return None if rid is None else self._error(rid, -32600, "Invalid request")
        if rid is None:  # notification
            return None
        try:
            result = self._dispatch(agent_id, method, params)
        except _RpcError as err:
            return self._error(rid, err.code, str(err))
        except Exception as exc:  # noqa: BLE001
            return self._error(rid, -32000, f"Server error: {exc}")
        return {"jsonrpc": "2.0", "id": rid, "result": result}

    def _dispatch(self, agent_id: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "initialize":
            result: dict[str, Any] = {
                "protocolVersion": params.get("protocolVersion") or _MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": True}, "prompts": {}, "resources": {}},
                "serverInfo": {"name": "mcp-host-agent-toolbox", "version": "1"},
            }
            instructions = agent_skills.endpoint_instructions(self.skills_for(agent_id))
            if instructions:
                result["instructions"] = instructions
            return result
        if method == "ping":
            return {}
        policy = self._manager.access_of(agent_id)
        if method == "prompts/list":
            return skill_lib.prompts_list(self.skills_for(agent_id))
        if method == "prompts/get":
            prompt = skill_lib.prompt_get(self.skills_for(agent_id), params.get("name"))
            if prompt is None:
                raise _RpcError(-32602, f"Unknown prompt: {params.get('name')}")
            return prompt
        if method == "resources/list":
            return skill_lib.resources_list(self.skills_for(agent_id))
        if method == "resources/read":
            resource = skill_lib.resource_read(self.skills_for(agent_id), params.get("uri"))
            if resource is None:
                raise _RpcError(-32002, f"Resource not found: {params.get('uri')}")
            return resource
        if method == "tools/list":
            return {"tools": builtin_tools.listed(policy) + [self.toolbox.definition(e) for e in self.toolbox.granted(policy)]}
        if method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str):
                raise _RpcError(-32602, "Invalid params: 'name' must be a string")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                raise _RpcError(-32602, "Invalid params: 'arguments' must be an object")
            if name in builtin_tools.BUILTIN_NAMES:
                if not policy.builtin:
                    raise _RpcError(-32602, f"Tool '{name}' is not available to this agent")
                return builtin_tools.call(self._manager, self._manager.get(agent_id), name, arguments)
            entry = self.toolbox.resolve(name)
            if entry is None or not policy.tool_granted(entry["name"]):
                raise _RpcError(-32602, f"Tool '{name}' is not granted to this agent")
            try:
                return self.toolbox.call(entry, arguments)
            except Exception as exc:  # noqa: BLE001
                return {"content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}], "isError": True}
        raise _RpcError(-32601, f"Method not found: {method}")

    @staticmethod
    def _error(rid: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


class _RpcError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
