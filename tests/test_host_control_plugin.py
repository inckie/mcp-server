from mcp_host.host import MCPHost
from mcp_host.plugins.host_control import get_plugin


def test_host_control_exposes_version_and_plugins() -> None:
    host = MCPHost(version="1.2.3")
    host.register_plugin(get_plugin())

    assert host.invoke("host_control", "get_version") == "1.2.3"
    assert host.invoke("host_control", "list_plugins") == ["host_control"]

