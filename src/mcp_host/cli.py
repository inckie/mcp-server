from __future__ import annotations

import argparse
from collections.abc import Sequence

from mcp_host import __version__
from mcp_host.host import MCPHost
from mcp_host.http_server import HttpMCPServer
from mcp_host.plugin_loader import PluginLoader
from mcp_host.stdio_server import StdioMCPServer


from mcp_host.mcp_client import load_external_mcp_servers


def build_host(config_path: str | None = None, async_connect: bool = False) -> MCPHost:
    host = MCPHost(version=__version__)
    PluginLoader().load_into(host)

    import os
    if config_path is None:
        config_path = "mcp_config.json"
        
    host.config_path = config_path
    host.async_connect = async_connect

    if os.path.exists(config_path):
        load_external_mcp_servers(host, config_path, async_connect=async_connect)
    elif config_path != "mcp_config.json":
        raise FileNotFoundError(f"Configuration file not found: {config_path}")

    return host


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MCP host app")
    parser.add_argument(
        "--config",
        "-c",
        help="Path to the MCP configuration JSON file",
    )
    parser.add_argument(
        "--ui",
        action="store_true",
        help="Launch control panel UI",
    )
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("version", help="Show application version")
    subparsers.add_parser("plugins", help="List loaded plugins")
    subparsers.add_parser("serve", help="Run MCP stdio server")
    http_parser = subparsers.add_parser("serve-http", help="Run MCP HTTP server")
    http_parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind host (default: 127.0.0.1)",
    )
    http_parser.add_argument("--port", type=int, default=8000, help="Bind port")
    http_parser.add_argument("--path", default="/mcp", help="MCP endpoint path")
    http_parser.add_argument(
        "--cors-origin",
        default=None,
        help="Optional Access-Control-Allow-Origin header value (disabled by default)",
    )

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 1

    host = build_host(args.config, async_connect=bool(args.ui))

    if args.command == "version":
        print(host.invoke("host_control", "get_version"))
        return 0

    if args.command == "plugins":
        for plugin_name in host.invoke("host_control", "list_plugins"):
            print(plugin_name)
        return 0

    if args.command == "serve":
        if args.ui:
            import threading
            from mcp_host.ui import run_ui
            server = StdioMCPServer(host)
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            run_ui(host)
        else:
            StdioMCPServer(host).serve_forever()
        return 0

    if args.command == "serve-http":
        mcp_server = StdioMCPServer(host)
        http_kwargs = {
            "host": args.host,
            "port": args.port,
            "path": args.path,
        }
        if args.cors_origin is not None:
            http_kwargs["cors_origin"] = args.cors_origin
        http_server = HttpMCPServer(mcp_server, **http_kwargs)
        if args.ui:
            import threading
            from mcp_host.ui import run_ui
            t = threading.Thread(target=http_server.serve_forever, daemon=True)
            t.start()
            run_ui(host)
        else:
            http_server.serve_forever()
        return 0

    parser.print_help()
    return 1

