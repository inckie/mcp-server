"""Web dashboard and shared plugin UI support for the MCP host."""
from mcp_host.web.app import HostWebApp
from mcp_host.web.page import render_page
from mcp_host.web.request import WebRequest
from mcp_host.web.webui import WebUI

__all__ = ["WebRequest", "WebUI", "HostWebApp", "render_page"]
