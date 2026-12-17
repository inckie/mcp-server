from __future__ import annotations

from html import escape

# Runs before first paint: resolve the stored choice ("system" default) to light/dark.
THEME_HEAD_SCRIPT = (
    "(function(){var t='system';try{t=localStorage.getItem('mcp-host-theme')||'system'}catch(e){}"
    "var l=t==='light'||(t!=='dark'&&window.matchMedia&&matchMedia('(prefers-color-scheme: light)').matches);"
    "document.documentElement.dataset.theme=l?'light':'dark'})();"
)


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
        f"<script>{THEME_HEAD_SCRIPT}</script>"
        f"<title>{escape(title)}</title>"
        '<link rel="stylesheet" href="/static/host.css">'
        f"<style>{style}</style></head><body{plugin_attr}>"
        f'<nav class="host-nav"><span class="host-nav-left"><a class="host-nav-home" href="/">MCP Host</a>{plugin_part}</span>'
        '<span class="host-nav-right"><span id="host-nav-links"></span>'
        '<button id="host-theme" type="button" class="ghost"></button></span></nav>'
        f'<div class="host-page">{body}</div>'
        '<script src="/static/host.js"></script>'
        f"<script>{script}</script></body></html>"
    )
