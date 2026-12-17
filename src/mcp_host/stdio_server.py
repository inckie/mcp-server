from __future__ import annotations

import json
import sys
import threading
from dataclasses import dataclass
from typing import Any, BinaryIO

from mcp_host.host import MCPHost
from mcp_host import skills as skill_lib
from mcp_host.schema_utils import schema_from_handler


_JSON_RPC_VERSION = "2.0"
_MCP_PROTOCOL_VERSION = "2024-11-05"


@dataclass(frozen=True)
class JsonRpcError(Exception):
    code: int
    message: str
    data: Any = None


class StdioMCPServer:
    def __init__(self, host: MCPHost, server_name: str = "mcp-host") -> None:
        self._host = host
        self._server_name = server_name
        self._out_stream: BinaryIO | None = None
        self._out_lock = threading.Lock()
        self._use_content_length = False

    def serve_forever(
        self,
        stdin: BinaryIO | None = None,
        stdout: BinaryIO | None = None,
    ) -> None:
        in_stream = stdin if stdin is not None else sys.stdin.buffer
        self._out_stream = stdout if stdout is not None else sys.stdout.buffer
        self._out_lock = threading.Lock()
        
        self._host.add_on_tools_changed_callback(self._on_tools_changed)

        while True:
            message = self._read_message(in_stream)
            if message is None:
                return

            response = self.process_message(message)
            if response is not None:
                with self._out_lock:
                    self._write_message(self._out_stream, response)

    def process_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        request_id = message.get("id")
        method = message.get("method")

        if not isinstance(method, str):
            if request_id is None:
                return None
            return self._error_response(request_id, -32600, "Invalid request")

        try:
            result = self._dispatch(method, message.get("params") or {})
        except JsonRpcError as err:
            if request_id is None:
                return None
            return self._error_response(request_id, err.code, err.message, err.data)
        except Exception as err:
            if request_id is None:
                return None
            return self._error_response(request_id, -32000, f"Server error: {err}")

        # Notifications do not get responses.
        if request_id is None:
            return None

        return {
            "jsonrpc": _JSON_RPC_VERSION,
            "id": request_id,
            "result": result,
        }

    def _dispatch(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "initialize":
            result: dict[str, Any] = {
                "protocolVersion": _MCP_PROTOCOL_VERSION,
                "capabilities": {
                    "tools": {
                        "listChanged": True,
                    },
                    "prompts": {},
                    "resources": {},
                },
                "serverInfo": {
                    "name": self._server_name,
                    "version": self._host.version,
                },
            }
            instructions = self._instructions()
            if instructions:
                result["instructions"] = instructions
            return result

        if method == "notifications/initialized":
            return {}

        if method == "ping":
            return {}

        if method == "prompts/list":
            return skill_lib.prompts_list(self._host.list_plugin_skills())

        if method == "prompts/get":
            prompt = skill_lib.prompt_get(self._host.list_plugin_skills(), params.get("name"))
            if prompt is None:
                raise JsonRpcError(-32602, f"Unknown prompt: {params.get('name')}")
            return prompt

        if method == "resources/list":
            return skill_lib.resources_list(self._host.list_plugin_skills())

        if method == "resources/read":
            resource = skill_lib.resource_read(self._host.list_plugin_skills(), params.get("uri"))
            if resource is None:
                raise JsonRpcError(-32002, f"Resource not found: {params.get('uri')}")
            return resource

        if method == "tools/list":
            tools: list[dict[str, Any]] = []
            for plugin_name in self._host.list_plugins():
                plugin_description = self._host.get_plugin_description(plugin_name)
                for capability_name in self._host.list_capabilities(plugin_name):
                    name = self._tool_name(plugin_name, capability_name)
                    handler = self._host.get_capability_handler(plugin_name, capability_name)
                    handler_doc = (getattr(handler, "__doc__", "") or "").strip()
                    description = handler_doc or f"{plugin_description} ({plugin_name}.{capability_name})"
                    tools.append(
                        {
                            "name": name,
                            "description": description.strip(),
                            "inputSchema": schema_from_handler(handler),
                        }
                    )
            return {"tools": tools}

        if method == "tools/call":
            tool_name = params.get("name")
            if not isinstance(tool_name, str):
                raise JsonRpcError(-32602, "Invalid params: 'name' must be a string")

            plugin_name, capability_name = self._parse_tool_name(tool_name)
            arguments = params.get("arguments", {})
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                raise JsonRpcError(
                    -32602,
                    "Invalid params: 'arguments' must be an object",
                )

            try:
                result = self._host.invoke(plugin_name, capability_name, **arguments)
            except ValueError as err:
                raise JsonRpcError(-32602, str(err)) from err
            except TypeError as err:
                raise JsonRpcError(-32602, f"Invalid tool arguments: {err}") from err

            if isinstance(result, dict) and "content" in result and isinstance(result["content"], list):
                return result
            return {"content": [{"type": "text", "text": self._to_text(result)}]}

        raise JsonRpcError(-32601, f"Method not found: {method}")

    def _instructions(self) -> str:
        header = (
            "Tool names are <plugin>.<capability>. Each section below is guidance from one plugin on when "
            "to use its tools and how they fit together."
        )
        return skill_lib.build_instructions(
            header, self._host.list_plugin_skills(), "call host_control.get_skill('{plugin}')"
        )

    def _to_text(self, result: Any) -> str:
        if isinstance(result, str):
            return result
        try:
            return json.dumps(result)
        except TypeError:
            return str(result)

    def _tool_name(self, plugin_name: str, capability_name: str) -> str:
        return f"{plugin_name}.{capability_name}"

    def _parse_tool_name(self, name: str) -> tuple[str, str]:
        if "." not in name:
            raise JsonRpcError(
                -32602,
                "Invalid params: tool name must be in '<plugin>.<capability>' format",
            )
        plugin_name, capability_name = name.split(".", 1)
        if not plugin_name or not capability_name:
            raise JsonRpcError(
                -32602,
                "Invalid params: tool name must be in '<plugin>.<capability>' format",
            )
        return plugin_name, capability_name

    def _read_message(self, stream: BinaryIO) -> dict[str, Any] | None:
        content_length: int | None = None

        while True:
            line = stream.readline()
            if not line:
                return None
            stripped = line.strip()
            if not stripped:
                if content_length is not None:
                    break
                continue

            if content_length is None and stripped.startswith((b"{", b"[")):
                self._use_content_length = False
                return json.loads(stripped.decode("utf-8"))

            key, sep, value = stripped.decode("utf-8").partition(":")
            if sep != ":":
                continue
            if key.strip().lower() == "content-length":
                content_length = int(value.strip())
                self._use_content_length = True

        if content_length is None:
            raise JsonRpcError(-32600, "Missing Content-Length header")

        payload = stream.read(content_length)
        if len(payload) != content_length:
            return None

        return json.loads(payload.decode("utf-8"))

    def _write_message(self, stream: BinaryIO, message: dict[str, Any]) -> None:
        body = json.dumps(message, separators=(",", ":")).encode("utf-8")
        if self._use_content_length:
            header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
            stream.write(header)
            stream.write(body)
        else:
            stream.write(body + b"\n")
        stream.flush()

    def _error_response(
        self,
        request_id: Any,
        code: int,
        message: str,
        data: Any = None,
    ) -> dict[str, Any]:
        error: dict[str, Any] = {
            "code": code,
            "message": message,
        }
        if data is not None:
            error["data"] = data
        return {
            "jsonrpc": _JSON_RPC_VERSION,
            "id": request_id,
            "error": error,
        }

    def _on_tools_changed(self) -> None:
        self.send_notification("notifications/tools/list_changed")

    def send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
        if not hasattr(self, "_out_stream") or self._out_stream is None:
            return
        
        message: dict[str, Any] = {
            "jsonrpc": _JSON_RPC_VERSION,
            "method": method,
        }
        if params is not None:
            message["params"] = params
            
        with self._out_lock:
            self._write_message(self._out_stream, message)


