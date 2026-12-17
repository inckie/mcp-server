from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from mcp_host.web.request import WebRequest


@dataclass
class WebUI:
    """A plugin's web UI, mounted by the host at /plugins/<plugin>/."""

    plugin: str
    handler: Callable[[WebRequest], None]
    title: str
    origin_exempt: tuple[str, ...] = ()
