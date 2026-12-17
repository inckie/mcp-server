from __future__ import annotations

import threading
from http import HTTPStatus
from importlib import resources
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, unquote

from mcp_host.schema_utils import schema_from_handler
from mcp_host.web.page import render_page
from mcp_host.web.request import WebRequest

if TYPE_CHECKING:
    from mcp_host.host import MCPHost

_STATIC_TYPES = {
    "host.css": "text/css; charset=utf-8",
    "host.js": "application/javascript; charset=utf-8",
    "dashboard.js": "application/javascript; charset=utf-8",
}


def _static(name: str) -> bytes:
    return (resources.files("mcp_host.web") / "static" / name).read_bytes()


class HostWebApp:
    """The dashboard, its JSON API, shared assets, and the plugin UI mounts."""

    def __init__(self, host: "MCPHost") -> None:
        self.host = host

    # ---- dispatch ---------------------------------------------------------

    def dispatch(self, req: WebRequest) -> None:
        try:
            if req.method == "POST":
                req.body()  # read it up front: refusing a request unread resets the client's connection
            self._route(req)
        except ValueError as e:
            self._fail(req, HTTPStatus.BAD_REQUEST, e)
        except KeyError as e:
            self._fail(req, HTTPStatus.NOT_FOUND, e.args[0] if e.args else "not found")
        except Exception as e:  # noqa: BLE001
            self._fail(req, HTTPStatus.INTERNAL_SERVER_ERROR, e)

    @staticmethod
    def _fail(req: WebRequest, status: int, err: Any) -> None:
        if not req.responded:
            req.send_json(status, {"error": str(err)})

    def _route(self, req: WebRequest) -> None:
        path = req.full_path
        if path.startswith("/plugins/") or path == "/plugins":
            return self._plugin_route(req)
        if req.method == "POST" and not req.same_origin():
            return req.send_json(HTTPStatus.FORBIDDEN, {"error": "cross-origin request refused"})

        if req.method in ("GET", "HEAD"):
            if path in ("/", "/index.html"):
                return req.send_html(self.dashboard_html())
            if path.startswith("/static/"):
                name = path[len("/static/"):]
                ctype = _STATIC_TYPES.get(name)
                if ctype is None:
                    return req.not_found()
                return req.send(HTTPStatus.OK, _static(name), ctype)
            if path == "/api/state":
                return req.send_json(HTTPStatus.OK, self.state())
            if path == "/api/web-uis":
                return req.send_json(HTTPStatus.OK, {"uis": self._uis()})
            parts = self._api_parts(path)
            if parts and len(parts) == 4 and parts[2] == "tools":
                return self._tool_info(req, parts[1], parts[3])
        elif req.method == "POST":
            if path == "/api/rescan":
                threading.Thread(target=self.host.rescan, daemon=True).start()
                return req.send_json(HTTPStatus.OK, {"started": True})
            parts = self._api_parts(path)
            if parts and len(parts) == 3 and parts[2] == "retry":
                return self._retry(req, parts[1])
            if parts and len(parts) == 3 and parts[2] == "enabled":
                self._require_plugin(parts[1])
                if self._enabled_flag(req):
                    self.host.enable_plugin(parts[1])
                else:
                    self.host.disable_plugin(parts[1])
                return req.send_json(HTTPStatus.OK, {"enabled": self.host.is_plugin_enabled(parts[1])})
            if parts and len(parts) == 5 and parts[2] == "tools" and parts[4] == "enabled":
                self._require_tool(parts[1], parts[3])
                if self._enabled_flag(req):
                    self.host.enable_capability(parts[1], parts[3])
                else:
                    self.host.disable_capability(parts[1], parts[3])
                return req.send_json(HTTPStatus.OK, {"enabled": self.host.is_capability_enabled(parts[1], parts[3])})
        req.not_found()

    @staticmethod
    def _api_parts(path: str) -> list[str] | None:
        if not path.startswith("/api/plugins/"):
            return None
        return [unquote(p) for p in path[len("/api/"):].split("/")]

    @staticmethod
    def _enabled_flag(req: WebRequest) -> bool:
        data = req.json()
        if not isinstance(data.get("enabled"), bool):
            raise ValueError("'enabled' must be a boolean.")
        return data["enabled"]

    def _require_plugin(self, name: str) -> None:
        if name not in self.host.get_all_registered_plugins():
            raise KeyError(f"unknown plugin '{name}'")

    def _require_tool(self, plugin: str, tool: str) -> None:
        self._require_plugin(plugin)
        if tool not in self.host.get_all_registered_capabilities(plugin):
            raise KeyError(f"unknown tool '{tool}' on plugin '{plugin}'")

    # ---- plugin mounts ----------------------------------------------------

    def _plugin_route(self, req: WebRequest) -> None:
        rest = req.full_path[len("/plugins"):].lstrip("/")
        name, _, sub = rest.partition("/")
        name = unquote(name)
        ui = self.host.get_web_ui(name) if name else None
        if ui is None:
            return req.not_found()
        mount = f"/plugins/{quote(name)}"
        if "/" not in rest:
            query = req.handler.path.partition("?")[2]
            return req.redirect(mount + "/" + (f"?{query}" if query else ""))
        if req.method == "POST":
            sub_path = "/" + sub
            if not req.same_origin() and not any(sub_path.startswith(p) for p in ui.origin_exempt):
                return req.send_json(HTTPStatus.FORBIDDEN, {"error": "cross-origin request refused"})
        ui.handler(req.at(mount, "/" + sub))
        if not req.responded:
            req.not_found()

    def _uis(self) -> list[dict[str, str]]:
        return [
            {"plugin": u.plugin, "title": u.title, "url_path": f"/plugins/{quote(u.plugin)}/"}
            for u in self.host.list_web_uis()
        ]

    # ---- API --------------------------------------------------------------

    def state(self) -> dict[str, Any]:
        host = self.host
        uis = {u.plugin: u for u in host.list_web_uis()}
        plugins = []
        for name in host.get_all_registered_plugins():
            if host.is_plugin_pending(name):
                status = "pending"
            elif host.is_plugin_broken(name):
                status = "broken"
            elif host.is_plugin_enabled(name):
                status = "enabled"
            else:
                status = "disabled"
            try:
                description = host.get_plugin_description(name)
            except ValueError:
                description = ""
            ui = uis.get(name)
            tools = []
            if status not in ("pending", "broken"):
                tools = [
                    {
                        "name": t,
                        "enabled": host.is_capability_enabled(name, t),
                        "calls": host.get_capability_call_count(name, t),
                    }
                    for t in host.get_all_registered_capabilities(name)
                ]
            plugins.append({
                "name": name,
                "description": description,
                "status": status,
                "calls": None if status in ("pending", "broken") else host.get_plugin_call_count(name),
                "ui": {"title": ui.title, "url_path": f"/plugins/{quote(name)}/"} if ui else None,
                "tools": tools,
            })
        return {"version": host.version, "web_base_url": host.web_base_url, "plugins": plugins}

    def _tool_info(self, req: WebRequest, plugin: str, tool: str) -> None:
        self._require_tool(plugin, tool)
        handler = self.host.get_capability_handler(plugin, tool)
        try:
            schema = schema_from_handler(handler)
        except Exception:  # noqa: BLE001
            schema = {}
        doc = (getattr(handler, "__doc__", None) or "").strip()
        req.send_json(HTTPStatus.OK, {
            "plugin": plugin,
            "tool": tool,
            "enabled": self.host.is_capability_enabled(plugin, tool),
            "calls": self.host.get_capability_call_count(plugin, tool),
            "description": schema.get("description") or doc,
            "schema": schema,
        })

    def _retry(self, req: WebRequest, plugin: str) -> None:
        config = self.host.get_broken_plugin_config(plugin)
        if config is None:
            raise KeyError(f"plugin '{plugin}' is not broken")
        from mcp_host import mcp_client

        threading.Thread(
            target=mcp_client.retry_connect_server, args=(self.host, plugin, config), daemon=True
        ).start()
        req.send_json(HTTPStatus.OK, {"started": True})

    # ---- pages ------------------------------------------------------------

    def dashboard_html(self) -> str:
        body = (
            '<div class="dash">'
            '<section class="col"><div class="col-head"><h2>Plugins</h2>'
            '<span id="version" class="muted"></span>'
            '<button id="rescan" class="ghost" type="button">Rescan</button></div>'
            '<div id="plugins" class="list"></div></section>'
            '<section class="col"><div class="col-head"><h2 id="tools-title">Tools</h2></div>'
            '<div id="tools" class="list"></div></section>'
            '<section class="col wide"><div class="col-head"><h2>Details</h2></div>'
            '<div id="details" class="details"><div class="empty">Select a plugin or tool.</div></div></section>'
            "</div>"
        )
        return render_page(
            "MCP Host", body, style=_DASH_CSS,
            script=_static("dashboard.js").decode("utf-8"),
        )


_DASH_CSS = """
.dash{display:grid;grid-template-columns:minmax(260px,1fr) minmax(220px,1fr) minmax(300px,1.4fr);gap:10px;padding:10px;height:100%;box-sizing:border-box}
.col{display:flex;flex-direction:column;min-height:0;padding:0;overflow:hidden}
.col-head{display:flex;align-items:center;gap:8px;padding:8px 10px;border-bottom:1px solid var(--border)}
.col-head h2{margin:0;font-size:13px;flex:1;text-transform:uppercase;letter-spacing:.06em;color:var(--muted)}
.list{overflow:auto;flex:1;padding:4px}
.row{display:flex;align-items:center;gap:8px;padding:6px 8px;border-radius:6px;cursor:pointer;border:1px solid transparent}
.row:hover{background:var(--hover)}
.row.sel{background:var(--accent-soft);border-color:var(--accent)}
.row .name{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.row .calls{color:var(--muted);font-size:12px;min-width:2ch;text-align:right}
.row button{padding:2px 8px;font-size:12px}
.dot{width:9px;height:9px;border-radius:50%;flex:none;background:var(--muted)}
.dot.enabled{background:var(--green)}.dot.broken{background:var(--red)}.dot.pending{background:var(--amber)}
.details{overflow:auto;flex:1;padding:10px}
.details h3{margin:0 0 6px;font-size:15px}
.details p{margin:0 0 10px;white-space:pre-wrap;word-break:break-word}
.details pre{max-height:60vh;overflow:auto}
.toggle{display:inline-flex;align-items:center;gap:4px;font-size:12px;color:var(--muted)}
.toggle input{margin:0}
@media(max-width:900px){.dash{grid-template-columns:1fr;height:auto}}
"""
