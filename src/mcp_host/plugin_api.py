from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from mcp_host.host import MCPHost


CapabilityHandler = Callable[..., Any]


class Plugin(ABC):
    name: str
    description: str = ""
    # Optional guidance for agents that see this plugin's tools: markdown on when to use them, how they
    # fit together and gotchas. skill_summary is one line (default: the description).
    skill: str = ""
    skill_summary: str = ""

    @abstractmethod
    def register(self, host: "MCPHost") -> None:
        """Register plugin capabilities into the host."""

