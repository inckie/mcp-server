from __future__ import annotations

from mcp_host.host import MCPHost
from mcp_host.plugin_api import Plugin


class HostControlPlugin(Plugin):
    name = "host_control"
    description = "Core control plugin for host metadata and plugin management."

    def register(self, host: MCPHost) -> None:
        def get_version() -> str:
            """Get the current version of the MCP host."""
            return host.version

        def list_plugins() -> list[str]:
            """List all active plugins loaded into the host."""
            return host.list_plugins()

        def rescan() -> None:
            """Reload the host configuration and refresh all plugins, picking up runtime changes."""
            return host.rescan()

        host.register_capability(self.name, "get_version", get_version)
        host.register_capability(self.name, "list_plugins", list_plugins)
        host.register_capability(self.name, "rescan", rescan)


def get_plugin() -> Plugin:
    return HostControlPlugin()

