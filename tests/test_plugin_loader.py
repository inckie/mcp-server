from mcp_host.host import MCPHost
from mcp_host.plugin_loader import PluginLoader


def test_plugin_loader_loads_host_control() -> None:
    host = MCPHost(version="0.1.0")

    loaded_plugins = PluginLoader(["mcp_host.plugins.host_control"]).load_into(host)

    assert loaded_plugins == ["host_control"]
    assert host.list_plugins() == ["host_control"]
    assert set(host.list_capabilities("host_control")) == {"get_version", "list_plugins", "rescan", "get_skill"}

