from __future__ import annotations

from collections.abc import Callable
import threading
from typing import Any, TYPE_CHECKING

from mcp_host.plugin_api import CapabilityHandler, Plugin

if TYPE_CHECKING:
    from mcp_host.web import WebRequest, WebUI


_DEFAULT_SETTINGS = object()


class MCPHost:
    def __init__(self, version: str, settings_path: str | None | object = _DEFAULT_SETTINGS) -> None:
        self.version = version
        self._settings_path = settings_path
        self._plugins: dict[str, Plugin] = {}
        self._capabilities: dict[str, dict[str, CapabilityHandler]] = {}

        self._disabled_plugins: set[str] = set()
        self._disabled_tools: set[tuple[str, str]] = set()
        self._load_settings()
        self._plugin_call_counts: dict[str, int] = {}
        self._tool_call_counts: dict[tuple[str, str], int] = {}
        self._broken_plugins: dict[str, dict[str, Any]] = {}
        self._pending_plugins: dict[str, dict[str, Any]] = {}
        self._on_tools_changed_callbacks: list[Callable[[], None]] = []
        self._rescan_generation: int = 0
        self._web_uis: dict[str, WebUI] = {}
        self.web_base_url: str | None = None
        self._lock = threading.RLock()

    def get_rescan_generation(self) -> int:
        with self._lock:
            return self._rescan_generation

    def add_on_tools_changed_callback(self, callback: Callable[[], None]) -> None:
        with self._lock:
            self._on_tools_changed_callbacks.append(callback)

    def _notify_tools_changed(self) -> None:
        with self._lock:
            callbacks = self._on_tools_changed_callbacks[:]
        for cb in callbacks:
            try:
                cb()
            except Exception:
                pass

    def register_plugin(self, plugin: Plugin, notify: bool = True) -> None:
        with self._lock:
            if plugin.name in self._plugins:
                raise ValueError(f"Plugin '{plugin.name}' is already registered.")

            self._plugins[plugin.name] = plugin
            self._capabilities.setdefault(plugin.name, {})

        try:
            plugin.register(self)
        except Exception:
            with self._lock:
                # Keep the registry consistent when plugin setup fails.
                self._capabilities.pop(plugin.name, None)
                self._plugins.pop(plugin.name, None)
            raise

        if notify:
            self._notify_tools_changed()

    def remove_plugin(self, plugin_name: str, notify: bool = True) -> None:
        with self._lock:
            plugin = self._plugins.pop(plugin_name, None)
            if plugin:
                if hasattr(plugin, "close"):
                    try:
                        plugin.close()
                    except Exception:
                        pass
            
            self._capabilities.pop(plugin_name, None)
            self._broken_plugins.pop(plugin_name, None)
            self._pending_plugins.pop(plugin_name, None)
            self._web_uis.pop(plugin_name, None)

        if plugin and notify:
            self._notify_tools_changed()

    # Web UI registry
    def register_web_ui(
        self,
        plugin_name: str,
        handler: Callable[["WebRequest"], None],
        title: str | None = None,
        origin_exempt: tuple[str, ...] = (),
    ) -> None:
        from mcp_host.web.webui import WebUI

        with self._lock:
            if plugin_name not in self._plugins:
                raise ValueError(f"Plugin '{plugin_name}' is not registered.")
            self._web_uis[plugin_name] = WebUI(
                plugin=plugin_name,
                handler=handler,
                title=title or plugin_name,
                origin_exempt=tuple(origin_exempt),
            )

    def get_web_ui(self, plugin_name: str) -> "WebUI | None":
        with self._lock:
            return self._web_uis.get(plugin_name)

    def list_web_uis(self) -> "list[WebUI]":
        with self._lock:
            return [u for n, u in self._web_uis.items() if n in self._plugins]

    def set_web_base_url(self, url: str | None) -> None:
        with self._lock:
            self.web_base_url = url.rstrip("/") if url else None

    def get_web_url(self, plugin_name: str) -> str | None:
        with self._lock:
            if self.web_base_url is None or plugin_name not in self._web_uis:
                return None
            return f"{self.web_base_url}/plugins/{plugin_name}/"

    def rescan(self) -> None:
        with self._lock:
            self._rescan_generation += 1
            for p_name in list(self._plugins.keys()):
                self.remove_plugin(p_name, notify=False)
            
            self._broken_plugins.clear()
            self._pending_plugins.clear()
            
            from mcp_host.plugin_loader import PluginLoader
            PluginLoader().load_into(self, notify=False)
            
            config_path = getattr(self, "config_path", None)
            async_connect = getattr(self, "async_connect", False)

        import os
        if config_path and os.path.exists(config_path):
            from mcp_host.mcp_client import load_external_mcp_servers
            load_external_mcp_servers(self, config_path, async_connect=async_connect)

        self._notify_tools_changed()

    def register_capability(
        self,
        plugin_name: str,
        capability_name: str,
        handler: Callable[..., Any],
        notify: bool = False,
    ) -> None:
        with self._lock:
            if plugin_name not in self._plugins:
                raise ValueError(f"Plugin '{plugin_name}' is not registered.")

            self._capabilities.setdefault(plugin_name, {})[capability_name] = handler

        if notify:
            self._notify_tools_changed()

    def unregister_capability(
        self,
        plugin_name: str,
        capability_name: str,
        notify: bool = True,
    ) -> None:
        with self._lock:
            if plugin_name not in self._plugins:
                raise ValueError(f"Plugin '{plugin_name}' is not registered.")
            removed = self._capabilities.get(plugin_name, {}).pop(capability_name, None)

        if removed and notify:
            self._notify_tools_changed()

    def update_plugin_capabilities(
        self,
        plugin_name: str,
        capabilities: dict[str, Callable[..., Any]],
        notify: bool = True,
    ) -> None:
        with self._lock:
            if plugin_name not in self._plugins:
                raise ValueError(f"Plugin '{plugin_name}' is not registered.")
            self._capabilities[plugin_name] = dict(capabilities)

        if notify:
            self._notify_tools_changed()

    def list_plugins(self) -> list[str]:
        with self._lock:
            return [p for p in self._plugins.keys() if p not in self._disabled_plugins]

    def get_plugin_description(self, plugin_name: str) -> str:
        with self._lock:
            if plugin_name in self._pending_plugins:
                return f"Connecting (pending)... Configuration: {self._pending_plugins[plugin_name]}"
            if plugin_name in self._broken_plugins:
                return f"Failed to connect (broken). Configuration: {self._broken_plugins[plugin_name]}"
            plugin = self._plugins.get(plugin_name)
            if plugin is None:
                raise ValueError(f"Plugin '{plugin_name}' is not registered.")
            return plugin.description

    def get_plugin_skill(self, plugin_name: str) -> str:
        """The plugin's skill (markdown guidance for agents); "" when it has none."""
        with self._lock:
            plugin = self._plugins.get(plugin_name)
            if plugin is None:
                raise ValueError(f"Plugin '{plugin_name}' is not registered.")
            return (getattr(plugin, "skill", "") or "").strip()

    def list_plugin_skills(self) -> list[dict[str, str]]:
        """[{plugin, summary, skill}] for enabled plugins that have a skill."""
        with self._lock:
            result = []
            for name, plugin in self._plugins.items():
                if name in self._disabled_plugins:
                    continue
                skill = (getattr(plugin, "skill", "") or "").strip()
                if not skill:
                    continue
                summary = (getattr(plugin, "skill_summary", "") or getattr(plugin, "description", "") or name).strip()
                result.append({"plugin": name, "summary": " ".join(summary.split()), "skill": skill})
            return result

    def get_capability_handler(self, plugin_name: str, capability_name: str) -> Callable[..., Any]:
        with self._lock:
            plugin_caps = self._capabilities.get(plugin_name)
            if not plugin_caps:
                raise ValueError(f"Plugin '{plugin_name}' is not registered.")
            handler = plugin_caps.get(capability_name)
            if handler is None:
                raise ValueError(f"Capability '{capability_name}' not found on plugin '{plugin_name}'.")
            return handler

    def list_capabilities(self, plugin_name: str) -> list[str]:
        with self._lock:
            if plugin_name not in self._plugins:
                raise ValueError(f"Plugin '{plugin_name}' is not registered.")
            if plugin_name in self._disabled_plugins:
                return []
            return [c for c in self._capabilities.get(plugin_name, {}).keys() if (plugin_name, c) not in self._disabled_tools]

    def invoke(
        self,
        plugin_name: str,
        capability_name: str,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        with self._lock:
            if plugin_name not in self._plugins:
                raise ValueError(f"Plugin '{plugin_name}' is not registered.")
            if plugin_name in self._disabled_plugins:
                raise ValueError(f"Plugin '{plugin_name}' is disabled.")

            plugin_caps = self._capabilities.get(plugin_name)
            if not plugin_caps:
                raise ValueError(f"Plugin '{plugin_name}' has no capabilities registered.")

            handler = plugin_caps.get(capability_name)
            if handler is None:
                raise ValueError(
                    f"Capability '{capability_name}' not found on plugin '{plugin_name}'."
                )
            if (plugin_name, capability_name) in self._disabled_tools:
                raise ValueError(
                    f"Capability '{capability_name}' on plugin '{plugin_name}' is disabled."
                )

            # Record call counts
            self._plugin_call_counts[plugin_name] = self._plugin_call_counts.get(plugin_name, 0) + 1
            self._tool_call_counts[(plugin_name, capability_name)] = self._tool_call_counts.get((plugin_name, capability_name), 0) + 1

        return handler(*args, **kwargs)

    # UI State Management Methods
    def _get_settings_path(self) -> str | None:
        if self._settings_path is None:
            return None
        if isinstance(self._settings_path, str):
            return self._settings_path
        import os
        override = os.environ.get("MCP_HOST_SETTINGS_DIR", "").strip()
        if override:
            return os.path.join(override, "ui_state.json")
        root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        return os.path.join(root_dir, ".settings", "ui_state.json")

    def _load_settings(self) -> None:
        import os
        import json
        path = self._get_settings_path()
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self._disabled_plugins = set(data.get("disabled_plugins", []))
                    self._disabled_tools = set(tuple(x) for x in data.get("disabled_tools", []))
            except Exception:
                pass

    def _save_settings(self) -> None:
        import os
        import json
        path = self._get_settings_path()
        if not path:
            return
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({
                    "disabled_plugins": list(self._disabled_plugins),
                    "disabled_tools": list(self._disabled_tools)
                }, f, indent=2)
        except Exception:
            pass

    def enable_plugin(self, plugin_name: str) -> None:
        with self._lock:
            self._disabled_plugins.discard(plugin_name)
            self._save_settings()
        self._notify_tools_changed()

    def disable_plugin(self, plugin_name: str) -> None:
        with self._lock:
            self._disabled_plugins.add(plugin_name)
            self._save_settings()
        self._notify_tools_changed()

    def is_plugin_enabled(self, plugin_name: str) -> bool:
        with self._lock:
            return plugin_name not in self._disabled_plugins

    def enable_capability(self, plugin_name: str, capability_name: str) -> None:
        with self._lock:
            self._disabled_tools.discard((plugin_name, capability_name))
            self._save_settings()
        self._notify_tools_changed()

    def disable_capability(self, plugin_name: str, capability_name: str) -> None:
        with self._lock:
            self._disabled_tools.add((plugin_name, capability_name))
            self._save_settings()
        self._notify_tools_changed()

    def is_capability_enabled(self, plugin_name: str, capability_name: str) -> bool:
        with self._lock:
            return (plugin_name, capability_name) not in self._disabled_tools

    def get_plugin_call_count(self, plugin_name: str) -> int:
        with self._lock:
            return self._plugin_call_counts.get(plugin_name, 0)

    def get_capability_call_count(self, plugin_name: str, capability_name: str) -> int:
        with self._lock:
            return self._tool_call_counts.get((plugin_name, capability_name), 0)

    def get_all_registered_plugins(self) -> list[str]:
        with self._lock:
            all_plugins = list(self._plugins.keys())
            for p in self._pending_plugins:
                if p not in all_plugins:
                    all_plugins.append(p)
            for p in self._broken_plugins:
                if p not in all_plugins:
                    all_plugins.append(p)
            return all_plugins

    def get_all_registered_capabilities(self, plugin_name: str) -> list[str]:
        with self._lock:
            return list(self._capabilities.get(plugin_name, {}).keys())

    # Broken Plugin State Management
    def record_broken_plugin(self, name: str, config: dict[str, Any]) -> None:
        with self._lock:
            self._broken_plugins[name] = config

    def remove_broken_plugin(self, name: str) -> None:
        with self._lock:
            self._broken_plugins.pop(name, None)

    def is_plugin_broken(self, name: str) -> bool:
        with self._lock:
            return name in self._broken_plugins

    def get_broken_plugin_config(self, name: str) -> dict[str, Any] | None:
        with self._lock:
            return self._broken_plugins.get(name)

    # Pending Plugin State Management
    def record_pending_plugin(self, name: str, config: dict[str, Any]) -> None:
        with self._lock:
            self._pending_plugins[name] = config

    def remove_pending_plugin(self, name: str) -> None:
        with self._lock:
            self._pending_plugins.pop(name, None)

    def is_plugin_pending(self, name: str) -> bool:
        with self._lock:
            return name in self._pending_plugins

    def get_pending_plugin_config(self, name: str) -> dict[str, Any] | None:
        with self._lock:
            return self._pending_plugins.get(name)
