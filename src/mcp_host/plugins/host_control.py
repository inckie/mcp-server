from __future__ import annotations

from mcp_host.host import MCPHost
from mcp_host.plugin_api import Plugin


class HostControlPlugin(Plugin):
    name = "host_control"
    description = "Core control plugin for host metadata and plugin management."

    def register(self, host: MCPHost) -> None:
        host.register_capability(self.name, "get_version", lambda: host.version)
        host.register_capability(self.name, "list_plugins", host.list_plugins)


def get_plugin() -> Plugin:
    return HostControlPlugin()

