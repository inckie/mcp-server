from __future__ import annotations

from mcp_host.host import MCPHost
from mcp_host.plugin_api import Plugin


class HostControlPlugin(Plugin):
    name = "host_control"
    description = "Core control plugin for host metadata and plugin management."
    skill_summary = "Inspect the host: version, loaded plugins, their skills, rescan."
    skill = """\
- `host_control.get_skill(plugin)` returns one plugin's usage guidance; with no argument it lists every plugin that has a skill, with a one-line summary. Call it before using an unfamiliar plugin.
- `host_control.list_plugins` lists the enabled plugins; `get_version` the host version.
- `host_control.rescan` reloads config and plugins. Use it only after the user changed the host's configuration; tool lists change while it runs."""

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

        def get_skill(plugin: str = "") -> object:
            """Usage guidance (a "skill") of one plugin, or an index of all plugins that have one when `plugin` is empty."""
            if plugin:
                text = host.get_plugin_skill(plugin)
                if not text:
                    raise ValueError(f"Plugin '{plugin}' has no skill.")
                return text
            return [{"plugin": s["plugin"], "summary": s["summary"]} for s in host.list_plugin_skills()]

        host.register_capability(self.name, "get_version", get_version)
        host.register_capability(self.name, "list_plugins", list_plugins)
        host.register_capability(self.name, "rescan", rescan)
        host.register_capability(self.name, "get_skill", get_skill)


def get_plugin() -> Plugin:
    return HostControlPlugin()

