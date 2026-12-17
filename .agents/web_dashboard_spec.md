# Host web dashboard: design spec

Goal: the MCP host itself serves all HTML on ONE port (the `serve-http` port, default 8000),
next to `/mcp`. It shows a dashboard similar to the Tk control panel. Plugins that have a web UI
register it with the host and are served under `/plugins/<plugin_name>/` on the same port,
sharing the host's CSS/JS so everything looks uniform. Plugins no longer start their own HTTP servers
(agent_chat used 8787, claude_code used 8788; both go away, along with the AGENT_CHAT_PORT/HOST and
CLAUDE_APPROVAL_PORT/HOST env vars).

In stdio mode (`serve`) the web server is OFF by default. `serve --web [--web-host H] [--web-port P]`
(default 127.0.0.1:8000) starts a web-only server (dashboard + plugin UIs, no /mcp) in a background thread.

## Routes on the host port

| Path | What |
|---|---|
| `/mcp`, `/mcp/sse`, `/mcp/message`, `/health` | unchanged MCP HTTP transport (HttpMCPServer) |
| `/` | dashboard page |
| `/static/<file>` | shared assets: `host.css`, `host.js`, `dashboard.js` (from `src/mcp_host/web/static/`) |
| `/api/state` GET | dashboard state (see below) |
| `/api/plugins/<p>/tools/<t>` GET | `{plugin, tool, enabled, calls, description, schema}` (schema via `schema_utils.schema_from_handler`) |
| `/api/plugins/<p>/enabled` POST `{enabled: bool}` | host.enable_plugin / disable_plugin |
| `/api/plugins/<p>/tools/<t>/enabled` POST `{enabled: bool}` | host.enable_capability / disable_capability |
| `/api/plugins/<p>/retry` POST | `mcp_client.retry_connect_server(host, p, host.get_broken_plugin_config(p))` in a background thread, returns `{started: true}` |
| `/api/rescan` POST | `host.rescan()` in a background thread, returns `{started: true}` |
| `/api/web-uis` GET | `{"uis": [{plugin, title, url_path}]}` used by host.js nav |
| `/plugins/<p>` | redirect to `/plugins/<p>/` |
| `/plugins/<p>/...` | dispatched to the plugin's registered handler with `req.path` relative to the mount |

All POSTs (host API AND plugin routes) are refused with 403 `{"error": "cross-origin request refused"}`
when `req.same_origin()` is False, except plugin sub-paths listed in the plugin's `origin_exempt`
prefixes (claude_code uses `("/hook/",)`). Unknown → 404 JSON. Handler exceptions: ValueError → 400,
KeyError → 404, other → 500, all as `{"error": str}` (only if the handler hadn't responded yet).

`/api/state` returns:
```json
{"version": "<host version>", "web_base_url": "http://127.0.0.1:8000",
 "plugins": [{"name", "description", "status": "enabled|disabled|pending|broken", "calls": int|null,
              "ui": {"title", "url_path": "/plugins/x/"} | null,
              "tools": [{"name", "enabled", "calls"}]}]}
```
(use host.get_all_registered_plugins, is_plugin_pending/broken/enabled, get_plugin_call_count,
get_all_registered_capabilities, is_capability_enabled, get_capability_call_count, get_plugin_description).

## Already written: `src/mcp_host/web/request.py`

`WebRequest(handler, method, path=None, mount="")` with: `.method .path .full_path .mount .query .headers`,
`arg(name, default)`, `body()`, `json()` (ValueError on bad body), `same_origin()`,
`send(status, body, content_type, headers)`, `send_json(status, data)`, `send_html(html, status=200)`,
`not_found()`, `redirect(location)`, `stream_events(iterable_of_str_or_None)` (SSE: each str is a raw chunk
like `"data: {...}\n\n"`, None writes a keep-alive comment), `.responded`, `at(mount, path)` → re-rooted copy.
Read it before using it. Don't change its public API.

## Host API (in `src/mcp_host/host.py`)

```python
@dataclass
class WebUI:                      # in src/mcp_host/web/__init__.py or plugin_api.py, exported from mcp_host.web
    plugin: str
    handler: Callable[[WebRequest], None]   # must respond (req.send_*), or call req.not_found()
    title: str
    origin_exempt: tuple[str, ...] = ()

MCPHost.register_web_ui(plugin_name, handler, title=None, origin_exempt=()) -> None
    # plugin must be registered; title defaults to plugin name
MCPHost.get_web_ui(plugin_name) -> WebUI | None
MCPHost.list_web_uis() -> list[WebUI]          # only for plugins currently registered
MCPHost.web_base_url: str | None               # attribute, None until a web server is listening
MCPHost.set_web_base_url(url: str | None)
MCPHost.get_web_url(plugin_name) -> str | None # f"{web_base_url}/plugins/{name}/" or None if no server / no UI
```
remove_plugin also drops the plugin's WebUI. All under self._lock.

## Server wiring

* `src/mcp_host/web/app.py`: `HostWebApp(host)` with `dispatch(req: WebRequest) -> None` implementing the routes
  above (everything except the MCP transport routes). Dashboard HTML built with `render_page`.
* `src/mcp_host/web/page.py`: `render_page(title, body, *, style="", script="", plugin=None) -> str`.
  Produces a full HTML doc: `<link rel="stylesheet" href="/static/host.css">`, the page's own `<style>`,
  a shared top nav bar `<nav class="host-nav">` (left: "MCP Host" link to `/`, then plugin title if `plugin`
  given; right: `<span id="host-nav-links">` which host.js fills with links to all plugin UIs from
  `/api/web-uis`, current one highlighted), then `<div class="host-page">BODY</div>`,
  `<script src="/static/host.js"></script>`, then the page's own `<script>`.
  host.css defines the shared palette already used by both plugins (`--bg:#111318; --panel:#1b1f27;
  --sidebar:#181b22; --border:#2c3240; --text:#e6eaf2; --muted:#939db4; --accent:#4c8dff;
  --accent-soft:rgba(76,141,255,.16); --green:#3ddc84; --red:#ff6b6b; --amber:#f5b942`), base body font,
  inputs/buttons/select styles (`button.primary`, `.ghost`, `.allow`, `.deny`), `section` panel cards,
  `.muted`, `.empty`, `table`, `pre`, `.pill`, and the nav. Nav height in `--host-nav-h: 44px`;
  `.host-page` is `height: calc(100vh - var(--host-nav-h))` with overflow auto, so full-height plugin
  layouts (agent_chat) fit under the nav.
  host.js exposes `window.MCPHost = { esc(s), api(path, body?) /* fetch JSON, POST if body, throws on !ok */,
  toast(msg) }` and fills the nav links.
  Plugin pages use RELATIVE URLs (`api/state`, not `/api/state`) since they're served at `/plugins/<p>/`.
* `src/mcp_host/web/static/`: `host.css`, `host.js`, `dashboard.js`. Add to pyproject:
  `[tool.setuptools.package-data] "mcp_host.web" = ["static/*"]`. Load with `importlib.resources`.
* `src/mcp_host/http_server.py`: `HttpMCPServer(mcp_server: StdioMCPServer | None, host="127.0.0.1",
  port=8000, path="/mcp", cors_origin=None, max_body_bytes=..., web_app: HostWebApp | None = None)`.
  Keep existing MCP behaviour for MCP paths when mcp_server is not None. Every other GET/POST/HEAD goes to
  `web_app.dispatch(WebRequest(self, method))` when web_app is set, else 404 (today non-MCP GET returns 405;
  404 is fine). When mcp_server is None, takes the host from the web_app (`web_app.host`) for anything it needs
  and doesn't register the tools-changed callback. Add `start() -> str` (bind + background daemon thread,
  returns base URL), `stop()`, `url` property (bound port, `127.0.0.1` when bound to `0.0.0.0`/`""`),
  and keep `serve_forever()` (binds and blocks). On bind it calls `host.set_web_base_url(self.url)` if web_app
  is set; on stop sets None. Server class: ThreadingHTTPServer with daemon_threads=True,
  allow_reuse_address = (os.name != "nt").
* `cli.py`: `serve-http` gains `--no-web` (default web on): builds `HostWebApp(host)` and passes `web_app=`.
  Print nothing to stdout in stdio mode (stdout is the MCP channel); in serve-http print the dashboard URL
  to stderr. `serve --web` as above. Keep the existing `tests/test_cli.py` fakes working
  (the fake HttpMCPServer only accepts `mcp_server, host, port, path` today: update the test fakes to accept
  `**kwargs` rather than contorting the cli).
* Tk UI (`ui.py`): add an "Open Web Dashboard" button under Rescan that does `webbrowser.open(host.web_base_url)`,
  disabled when `host.web_base_url` is None (refresh state in refresh_data).

## Plugins

Both plugins: delete their own server classes/ports; in `register(host)` call `host.register_web_ui(...)` with a
handler that routes `req.method` + `req.path` to the same API they serve today (paths unchanged, just relative to
the mount). Keep `self._host = host` for URL lookups. Their HTML pages are rendered with
`render_page(title, body, style=..., script=..., plugin=self.name)`; strip the duplicated `:root` palette,
base body/button/input styles that host.css now provides, keep layout-specific CSS. Change JS fetch/EventSource
URLs to relative. Use `MCPHost.esc` / `MCPHost.api` where convenient.

* agent_chat: `ui_url` = `host.get_web_url("agent_chat")` (strip trailing "/" for building `.../api/...`
  wait URLs). When None (no web server, e.g. stdio), `get_ui_url` returns `{"ui_url": "", "running": False,
  "error": "Web dashboard is not running (start with serve-http, or serve --web).", ...}` and
  `_build_skill_and_prompts` omits the HTTP wait URL commands, telling agents to use
  `agent_chat.wait_for_messages` instead (wait_commands = {} then). Drop `web_host/web_port/start_ui` ctor args.
  SSE `/api/events` via `req.stream_events` (generator yielding `f"data: {json}\n\n"` or None on 15 s timeout;
  stop on None event; always `unsubscribe_events` in finally).
* claude_code: drop ApprovalWebServer's own server; keep the UI/API/hook logic as a handler class (e.g.
  `ApprovalWeb(broker, state_extras, authorize_hook, cancel_task)` with `handle(req)`), registered with
  `origin_exempt=("/hook/",)`. `hook_url(task_id)` = `f"{base}hook/pre_tool_use/{task_id}"` with base from
  `host.get_web_url("claude_code")`. `run_task` raises RuntimeError("Claude Code approvals need the host web
  dashboard; start the host with serve-http (or serve --web).") when there is no web URL.
  `get_approval_ui_url` returns `url` = web URL or "" and `running` bool, `error` text when not running.
  Drop `web_host/web_port` ctor args. The plugin's own same-origin check goes away (the app enforces it).

## Tests

Add a fixture helper (tests/conftest.py) `web_host(host)` → starts `HttpMCPServer(None, port=0,
web_app=HostWebApp(host))`, yields base URL, stops. Update test_agent_chat_plugin.py and
test_claude_code_plugin.py to use it (URLs become `{base}/plugins/<name>/...`). Add tests/test_web_dashboard.py:
dashboard page serves, /static/host.css serves, /api/state lists plugins and UIs, toggling a tool via POST
works, cross-origin POST is 403, /plugins/x redirects to /plugins/x/, unknown plugin 404, and an MCP POST to
/mcp still works on the same port when mcp_server is given. Run `uv run pytest -q`.
