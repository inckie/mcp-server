from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Iterable

from mcp_host.host import MCPHost
from mcp_host.plugin_api import Plugin


class PluginLoadError(RuntimeError):
    pass


def discover_plugin_modules(package_name: str = "mcp_host.plugins") -> list[str]:
    package = importlib.import_module(package_name)
    modules = pkgutil.iter_modules(package.__path__, prefix=f"{package_name}.")
    return sorted(module.name for module in modules)


class PluginLoader:
    def __init__(self, module_names: Iterable[str] | None = None) -> None:
        self._module_names = list(module_names) if module_names is not None else None

    def load_into(self, host: MCPHost, notify: bool = True) -> list[str]:
        module_names = self._module_names or discover_plugin_modules()
        loaded: list[str] = []

        for module_name in module_names:
            module = importlib.import_module(module_name)
            plugin_factory = getattr(module, "get_plugin", None)
            if not callable(plugin_factory):
                raise PluginLoadError(
                    f"Module '{module_name}' must define a callable get_plugin()."
                )

            plugin = plugin_factory()
            if not isinstance(plugin, Plugin):
                raise PluginLoadError(
                    f"get_plugin() from '{module_name}' must return a Plugin instance."
                )

            host.register_plugin(plugin, notify=notify)
            loaded.append(plugin.name)

        return loaded

