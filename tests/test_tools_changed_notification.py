import io
import json
import queue
import threading
import time
from typing import Any
import pytest

from mcp_host.host import MCPHost
from mcp_host.http_server import HttpMCPServer
from mcp_host.mcp_client import ExternalMcpPlugin, McpSseClient, retry_connect_server
from mcp_host.plugin_api import Plugin
from mcp_host.stdio_server import StdioMCPServer


class SamplePlugin(Plugin):
    name = "sample"
    description = "Sample plugin"

    def register(self, host: MCPHost) -> None:
        host.register_capability(self.name, "tool_a", lambda: "a")


def test_host_notifications_on_plugin_and_capability_lifecycle() -> None:
    host = MCPHost(version="1.0.0")
    notifications = []

    host.add_on_tools_changed_callback(lambda: notifications.append("changed"))

    # 1. register_plugin
    plugin = SamplePlugin()
    host.register_plugin(plugin)
    assert len(notifications) == 1

    # 2. register_capability with notify=True
    host.register_capability("sample", "tool_b", lambda: "b", notify=True)
    assert len(notifications) == 2

    # 3. unregister_capability
    host.unregister_capability("sample", "tool_b")
    assert len(notifications) == 3

    # 4. update_plugin_capabilities
    host.update_plugin_capabilities("sample", {"tool_c": lambda: "c"})
    assert len(notifications) == 4
    assert host.list_capabilities("sample") == ["tool_c"]

    # 5. enable/disable capability
    host.disable_capability("sample", "tool_c")
    assert len(notifications) == 5
    host.enable_capability("sample", "tool_c")
    assert len(notifications) == 6

    # 6. enable/disable plugin
    host.disable_plugin("sample")
    assert len(notifications) == 7
    host.enable_plugin("sample")
    assert len(notifications) == 8

    # 7. remove_plugin
    host.remove_plugin("sample")
    assert len(notifications) == 9


def test_http_server_sse_receives_tool_changed_notification() -> None:
    host = MCPHost(version="1.0.0")
    stdio_server = StdioMCPServer(host)
    http_server = HttpMCPServer(stdio_server)

    # Simulate an active SSE session queue
    q: queue.Queue = queue.Queue()
    with http_server._sessions_lock:
        http_server._sessions["session-123"] = q

    # Register a plugin on the host
    host.register_plugin(SamplePlugin())

    # Verify that the session queue received the notification
    assert not q.empty()
    notification = q.get_nowait()
    assert notification == {
        "jsonrpc": "2.0",
        "method": "notifications/tools/list_changed",
    }


def test_stdio_server_sends_tool_changed_notification() -> None:
    host = MCPHost(version="1.0.0")
    server = StdioMCPServer(host)

    stdout = io.BytesIO()
    # Mock _out_stream as if server.serve_forever was called
    server._out_stream = stdout
    host.add_on_tools_changed_callback(server._on_tools_changed)

    host.register_plugin(SamplePlugin())

    output = stdout.getvalue()
    assert b"notifications/tools/list_changed" in output


def test_external_mcp_plugin_handles_list_changed_notification() -> None:
    host = MCPHost(version="1.0.0")
    notifications = []
    updated_event = threading.Event()

    def on_changed() -> None:
        notifications.append("changed")
        if len(notifications) >= 2:
            updated_event.set()

    host.add_on_tools_changed_callback(on_changed)

    current_tools = [{"name": "ext_tool_1", "description": "tool 1"}]
    call_started = threading.Event()
    allow_call_return = threading.Event()

    class FakeClient:
        def __init__(self) -> None:
            self.on_notification = None

        def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            if method == "tools/list":
                call_started.set()
                assert allow_call_return.wait(timeout=2.0), "call() blocked caller thread"
                return {"tools": current_tools}
            return {}

    client = FakeClient()
    plugin = ExternalMcpPlugin("ext_server", client, current_tools)
    host.register_plugin(plugin)

    assert len(notifications) == 1
    assert host.list_capabilities("ext_server") == ["ext_tool_1"]

    # Now external server updates its tool list and fires notification
    current_tools = [
        {"name": "ext_tool_1", "description": "tool 1"},
        {"name": "ext_tool_2", "description": "tool 2"},
    ]
    assert client.on_notification is not None
    # Must return immediately without blocking on client.call("tools/list")
    client.on_notification("notifications/tools/list_changed", None)
    assert call_started.wait(timeout=2.0)
    allow_call_return.set()

    # Should have updated capabilities and notified host callbacks
    assert updated_event.wait(timeout=2.0)
    assert len(notifications) == 2
    assert set(host.list_capabilities("ext_server")) == {"ext_tool_1", "ext_tool_2"}


def test_mcp_sse_client_dispatches_notification() -> None:
    received = []
    client = McpSseClient("http://dummy/sse")
    client.on_notification = lambda method, params: received.append((method, params))

    # Feed an SSE message without ID (notification)
    data = json.dumps({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
    client._process_event("message", data)

    assert received == [("notifications/tools/list_changed", None)]


def test_retry_connect_server_notifies_host_on_success(monkeypatch) -> None:
    host = MCPHost(version="1.0.0")
    notifications = []
    host.add_on_tools_changed_callback(lambda: notifications.append("changed"))

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def start(self) -> None:
            pass

        def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            if method == "initialize":
                return {"protocolVersion": "2024-11-05"}
            if method == "tools/list":
                return {"tools": [{"name": "fake_tool"}]}
            return {}

        def send_notification(self, method: str, params: dict[str, Any] | None = None) -> None:
            pass

    monkeypatch.setattr("mcp_host.mcp_client.McpHttpClient", FakeClient)

    success = retry_connect_server(host, "new_server", {"url": "http://localhost:1234/mcp"})
    assert success is True
    assert "new_server" in host.list_plugins()
    assert host.list_capabilities("new_server") == ["fake_tool"]
    # Host callback should have been notified
    assert len(notifications) == 1
