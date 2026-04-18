from __future__ import annotations

from http import HTTPStatus

from mcp_host.host import MCPHost
from mcp_host.http_server import HttpMCPServer
from mcp_host.plugins.host_control import get_plugin
from mcp_host.stdio_server import StdioMCPServer


def _build_server() -> HttpMCPServer:
    host = MCPHost(version="2.0.0")
    host.register_plugin(get_plugin())
    return HttpMCPServer(StdioMCPServer(host))


def test_handle_json_rpc_returns_success_response() -> None:
    server = _build_server()

    status, response = server.handle_json_rpc(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    )

    assert status == HTTPStatus.OK
    assert response is not None
    assert response["result"]["serverInfo"]["version"] == "2.0.0"


def test_handle_json_rpc_notification_returns_no_content() -> None:
    server = _build_server()

    status, response = server.handle_json_rpc(
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
    )

    assert status == HTTPStatus.NO_CONTENT
    assert response is None


def test_path_is_normalized_when_missing_leading_slash() -> None:
    host = MCPHost(version="2.0.0")
    host.register_plugin(get_plugin())
    server = HttpMCPServer(StdioMCPServer(host), path="rpc")

    assert server._path == "/rpc"

