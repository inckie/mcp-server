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

    @abstractmethod
    def register(self, host: "MCPHost") -> None:
        """Register plugin capabilities into the host."""

