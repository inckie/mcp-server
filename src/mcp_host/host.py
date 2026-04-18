from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mcp_host.plugin_api import CapabilityHandler, Plugin


class MCPHost:
    def __init__(self, version: str) -> None:
        self.version = version
        self._plugins: dict[str, Plugin] = {}
        self._capabilities: dict[str, dict[str, CapabilityHandler]] = {}

    def register_plugin(self, plugin: Plugin) -> None:
        if plugin.name in self._plugins:
            raise ValueError(f"Plugin '{plugin.name}' is already registered.")

        self._plugins[plugin.name] = plugin
        self._capabilities.setdefault(plugin.name, {})

        try:
            plugin.register(self)
        except Exception:
            # Keep the registry consistent when plugin setup fails.
            self._capabilities.pop(plugin.name, None)
            self._plugins.pop(plugin.name, None)
            raise

    def register_capability(
        self,
        plugin_name: str,
        capability_name: str,
        handler: Callable[..., Any],
    ) -> None:
        if plugin_name not in self._plugins:
            raise ValueError(f"Plugin '{plugin_name}' is not registered.")

        self._capabilities.setdefault(plugin_name, {})[capability_name] = handler

    def list_plugins(self) -> list[str]:
        return list(self._plugins.keys())

    def get_plugin_description(self, plugin_name: str) -> str:
        plugin = self._plugins.get(plugin_name)
        if plugin is None:
            raise ValueError(f"Plugin '{plugin_name}' is not registered.")
        return plugin.description

    def get_capability_handler(self, plugin_name: str, capability_name: str) -> Callable[..., Any]:
        plugin_caps = self._capabilities.get(plugin_name)
        if not plugin_caps:
            raise ValueError(f"Plugin '{plugin_name}' is not registered.")
        handler = plugin_caps.get(capability_name)
        if handler is None:
            raise ValueError(f"Capability '{capability_name}' not found on plugin '{plugin_name}'.")
        return handler

    def list_capabilities(self, plugin_name: str) -> list[str]:
        if plugin_name not in self._plugins:
            raise ValueError(f"Plugin '{plugin_name}' is not registered.")
        return list(self._capabilities.get(plugin_name, {}).keys())

    def invoke(
        self,
        plugin_name: str,
        capability_name: str,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        plugin_caps = self._capabilities.get(plugin_name)
        if not plugin_caps:
            raise ValueError(f"Plugin '{plugin_name}' is not registered.")

        handler = plugin_caps.get(capability_name)
        if handler is None:
            raise ValueError(
                f"Capability '{capability_name}' not found on plugin '{plugin_name}'."
            )

        return handler(*args, **kwargs)

