"""Agents plugin. Imports are lazy so claude_code can re-export agents.approvals without a cycle."""
from __future__ import annotations

from typing import Any


def get_plugin() -> Any:
    from mcp_host.plugins.agents.plugin import get_plugin as _get_plugin

    return _get_plugin()


def __getattr__(name: str) -> Any:
    if name == "AgentsPlugin":
        from mcp_host.plugins.agents.plugin import AgentsPlugin

        return AgentsPlugin
    raise AttributeError(name)


__all__ = ["AgentsPlugin", "get_plugin"]
