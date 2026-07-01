import threading
import pytest
from mcp_host.host import MCPHost
from mcp_host.plugin_api import Plugin


class DummyPlugin(Plugin):
    name = "dummy"
    description = "Dummy test plugin"

    def register(self, host: MCPHost) -> None:
        host.register_capability(self.name, "add", self.add)
        host.register_capability(self.name, "sub", self.sub)

    def add(self, x: int, y: int) -> int:
        """Add two numbers."""
        return x + y

    def sub(self, x: int, y: int) -> int:
        """Subtract two numbers."""
        return x - y


def test_host_enable_disable_plugin() -> None:
    host = MCPHost(version="1.0.0")
    plugin = DummyPlugin()
    host.register_plugin(plugin)

    # Initial state
    assert "dummy" in host.list_plugins()
    assert set(host.list_capabilities("dummy")) == {"add", "sub"}
    assert host.is_plugin_enabled("dummy")

    # Disable plugin
    host.disable_plugin("dummy")
    assert not host.is_plugin_enabled("dummy")
    assert "dummy" not in host.list_plugins()
    assert host.list_capabilities("dummy") == []

    # Invoke on disabled plugin should raise error
    with pytest.raises(ValueError, match="disabled"):
        host.invoke("dummy", "add", x=1, y=2)

    # Re-enable plugin
    host.enable_plugin("dummy")
    assert host.is_plugin_enabled("dummy")
    assert "dummy" in host.list_plugins()
    assert host.invoke("dummy", "add", x=1, y=2) == 3


def test_host_enable_disable_capability() -> None:
    host = MCPHost(version="1.0.0")
    plugin = DummyPlugin()
    host.register_plugin(plugin)

    # Disable capability
    host.disable_capability("dummy", "sub")
    assert not host.is_capability_enabled("dummy", "sub")
    assert host.is_capability_enabled("dummy", "add")
    assert host.list_capabilities("dummy") == ["add"]

    # Invoking disabled capability should raise error
    with pytest.raises(ValueError, match="disabled"):
        host.invoke("dummy", "sub", x=5, y=3)

    # Invoking enabled capability should succeed
    assert host.invoke("dummy", "add", x=2, y=3) == 5

    # Re-enable capability
    host.enable_capability("dummy", "sub")
    assert host.is_capability_enabled("dummy", "sub")
    assert host.invoke("dummy", "sub", x=5, y=3) == 2


def test_call_counting() -> None:
    host = MCPHost(version="1.0.0")
    plugin = DummyPlugin()
    host.register_plugin(plugin)

    # Initial counts
    assert host.get_plugin_call_count("dummy") == 0
    assert host.get_capability_call_count("dummy", "add") == 0
    assert host.get_capability_call_count("dummy", "sub") == 0

    # Call 'add'
    host.invoke("dummy", "add", x=1, y=1)
    assert host.get_plugin_call_count("dummy") == 1
    assert host.get_capability_call_count("dummy", "add") == 1
    assert host.get_capability_call_count("dummy", "sub") == 0

    # Call 'sub' twice
    host.invoke("dummy", "sub", x=10, y=5)
    host.invoke("dummy", "sub", x=5, y=2)
    assert host.get_plugin_call_count("dummy") == 3
    assert host.get_capability_call_count("dummy", "add") == 1
    assert host.get_capability_call_count("dummy", "sub") == 2


def test_thread_safety_during_invocation() -> None:
    host = MCPHost(version="1.0.0")
    plugin = DummyPlugin()
    host.register_plugin(plugin)

    errors = []

    def target():
        try:
            for _ in range(50):
                host.invoke("dummy", "add", x=1, y=1)
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=target) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(errors) == 0
    assert host.get_plugin_call_count("dummy") == 250
    assert host.get_capability_call_count("dummy", "add") == 250


def test_broken_plugin_and_retry(monkeypatch) -> None:
    host = MCPHost(version="1.0.0")

    # Record broken plugin
    config = {"url": "http://localhost:9999"}
    host.record_broken_plugin("broken-srv", config)

    assert host.is_plugin_broken("broken-srv")
    assert "broken-srv" in host.get_all_registered_plugins()
    assert "Configuration: {'url': 'http://localhost:9999'}" in host.get_plugin_description("broken-srv")

    # Mock client and load
    class DummyClient:
        def __init__(self, *args, **kwargs):
            pass
        def start(self):
            pass
        def call(self, method, params=None):
            if method == "initialize":
                return {"protocolVersion": "2024-11-05"}
            if method == "tools/list":
                return {"tools": [{"name": "tool1"}]}
            return {}
        def send_notification(self, method, params=None):
            pass
        def close(self):
            pass

    monkeypatch.setattr("mcp_host.mcp_client.McpHttpClient", DummyClient)

    from mcp_host.mcp_client import retry_connect_server
    success = retry_connect_server(host, "broken-srv", config)

    assert success
    assert not host.is_plugin_broken("broken-srv")
    assert "broken-srv" in host.list_plugins()
    assert host.list_capabilities("broken-srv") == ["tool1"]
