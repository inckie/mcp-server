import io
import json

from mcp_host.host import MCPHost
from mcp_host.plugins.host_control import get_plugin
from mcp_host.stdio_server import StdioMCPServer


def _build_server(version: str = "1.2.3") -> StdioMCPServer:
    host = MCPHost(version=version)
    host.register_plugin(get_plugin())
    return StdioMCPServer(host)


def test_initialize_and_tools_list() -> None:
    server = _build_server()

    init_response = server.process_message(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    )
    assert init_response is not None
    assert init_response["result"]["serverInfo"]["version"] == "1.2.3"

    list_response = server.process_message(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
    )
    assert list_response is not None
    names = {tool["name"] for tool in list_response["result"]["tools"]}
    assert "host_control.get_version" in names
    assert "host_control.list_plugins" in names
    by_name = {tool["name"]: tool for tool in list_response["result"]["tools"]}
    assert by_name["host_control.get_version"]["description"] == "Get the current version of the MCP host."


def test_tools_call_and_unknown_method_error() -> None:
    server = _build_server()

    call_response = server.process_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "host_control.get_version", "arguments": {}},
        }
    )
    assert call_response is not None
    assert call_response["result"]["content"][0]["text"] == "1.2.3"

    error_response = server.process_message(
        {"jsonrpc": "2.0", "id": 4, "method": "bad/method", "params": {}}
    )
    assert error_response is not None
    assert error_response["error"]["code"] == -32601


def test_stdio_framing_roundtrip() -> None:
    server = _build_server(version="9.9.9")

    request = {
        "jsonrpc": "2.0",
        "id": 10,
        "method": "tools/call",
        "params": {"name": "host_control.get_version", "arguments": {}},
    }
    payload = json.dumps(request).encode("utf-8")
    raw = f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii") + payload

    stdin = io.BytesIO(raw)
    stdout = io.BytesIO()
    server.serve_forever(stdin=stdin, stdout=stdout)

    output = stdout.getvalue()
    assert b"Content-Length:" in output
    body = output.split(b"\r\n\r\n", 1)[1]
    response = json.loads(body.decode("utf-8"))
    assert response["result"]["content"][0]["text"] == "9.9.9"


def test_stdio_newline_json_roundtrip() -> None:
    server = _build_server(version="8.8.8")

    request = {
        "jsonrpc": "2.0",
        "id": 11,
        "method": "tools/call",
        "params": {"name": "host_control.get_version", "arguments": {}},
    }
    raw = (json.dumps(request) + "\n").encode("utf-8")

    stdin = io.BytesIO(raw)
    stdout = io.BytesIO()
    server.serve_forever(stdin=stdin, stdout=stdout)

    output = stdout.getvalue()
    assert b"Content-Length:" not in output
    response = json.loads(output.decode("utf-8").strip())
    assert response["result"]["content"][0]["text"] == "8.8.8"

