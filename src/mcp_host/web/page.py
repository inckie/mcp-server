from __future__ import annotations

from html import escape


def render_page(title: str, body: str, *, style: str = "", script: str = "", plugin: str | None = None) -> str:
    """Wrap `body` in the shared host page: stylesheet, nav bar, host.js."""
    plugin_part = ""
    if plugin:
        plugin_part = f'<span class="host-nav-sep">/</span><span class="host-nav-title">{escape(plugin)}</span>'
    plugin_attr = f' data-plugin="{escape(plugin, quote=True)}"' if plugin else ""
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)}</title>"
        '<link rel="stylesheet" href="/static/host.css">'
        f"<style>{style}</style></head><body{plugin_attr}>"
        f'<nav class="host-nav"><span class="host-nav-left"><a class="host-nav-home" href="/">MCP Host</a>{plugin_part}</span>'
        '<span id="host-nav-links"></span></nav>'
        f'<div class="host-page">{body}</div>'
        '<script src="/static/host.js"></script>'
        f"<script>{script}</script></body></html>"
    )
