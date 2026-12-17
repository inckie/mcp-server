# Plugin Creation Skill (MCP Host)

This skill describes exactly how to add a new plugin to this repository so it is:

- auto-discovered by the host,
- exposed as MCP tools,
- documented for model/tool usage,
- and covered by tests.

Use this for every new plugin.

---

## 1) Plugin Contract (required)

Every plugin must satisfy the project contract:

- Implement `Plugin` from `src/mcp_host/plugin_api.py`.
- Expose a top-level `get_plugin()` function that returns the plugin instance.
- Register capabilities in `register(host)` using:
  - `host.register_capability(plugin_name, capability_name, handler)`

Tool name exposed to MCP is always:

- `<plugin>.<capability>`

Example:

- plugin name: `weather`
- capability: `get_current_weather`
- tool name: `weather.get_current_weather`

---

## 2) File Layout Options

You can use either style.

### A. Single-file plugin (simple)

- `src/mcp_host/plugins/my_plugin.py`

Contains:

- plugin class,
- optional service/helper classes,
- `get_plugin()`.

### B. Package plugin (recommended for medium/large plugins)

- `src/mcp_host/plugins/my_plugin/__init__.py`
- `src/mcp_host/plugins/my_plugin/plugin.py`
- `src/mcp_host/plugins/my_plugin/service.py`
- `src/mcp_host/plugins/my_plugin/parsers.py` (if needed)

`__init__.py` should export `get_plugin`.

---

## 3) Discovery & Registration Rules

No central registry edit is needed.

`PluginLoader` discovers modules under `src/mcp_host/plugins/` automatically via `pkgutil`.

To be loadable, the discovered module must define callable `get_plugin()` and return a `Plugin` instance.

---

## 4) Capability Signatures and MCP Argument Schema (important)

MCP `tools/list` schemas are generated from Python handler signatures in `src/mcp_host/schema_utils.py`.

### Rules for model-friendly tool arguments

1. **Use explicit type annotations**
   - Good: `latitude: float`
   - Bad: untyped params
2. **Mark optional args with default values**
   - Good: `train_id: str | None = None`
3. **Use stable, descriptive parameter names**
   - Good: `from_date`, `to_date`
   - Avoid ambiguous names like `a`, `b`
4. **Validate inputs and raise clear `ValueError` messages**
   - Helps model recover from bad calls.

### Required vs optional in schema

- Required if no default and not optional type.
- Optional if default provided and/or annotation is `X | None`.

### Handler example

```python
def get_hourly_forecast(
    self,
    latitude: float,
    longitude: float,
    hours: int = 24,
    timezone: str = "auto",
) -> dict[str, object]:
    ...
```

Expected schema behavior:

- required: `latitude`, `longitude`
- optional: `hours`, `timezone`

---

## 5) Error Handling Rules

- Use `ValueError` for argument validation errors (bad range, invalid enum, etc.).
- Wrap remote/API failures with clear `RuntimeError` messages in service layer.
- Keep messages actionable and specific.

Examples:

- `latitude must be between -90 and 90.`
- `Failed to fetch weather from Open-Meteo: <root cause>`

---

## 6) Required Tests for Every Plugin

Create plugin-specific tests under `tests/`.

Minimum checklist:

- plugin capability registration works,
- happy-path calls return expected shape,
- invalid args raise expected `ValueError`,
- MCP `tools/list` exposes correct argument schema.

Recommended patterns:

- Fake service class for plugin unit tests,
- monkeypatch network calls (`urlopen`) in service tests,
- assert required/optional fields in `inputSchema`.

Example test files:

- `tests/test_<plugin>_plugin.py`
- `tests/test_<plugin>_service.py` (if network/service layer exists)

---

## 7) README Update Requirements

When adding a plugin, update `README.md` in all relevant places:

1. **What is included**
   - add plugin and capability bullets.
2. **Tool names section**
   - list all `<plugin>.<capability>` names.
3. **Example tools/call arguments**
   - include JSON examples for each new capability.

Keep examples copyable and realistic.

---

## 8) Implementation Checklist (copy/paste)

- [ ] Add plugin module/package under `src/mcp_host/plugins/`
- [ ] Implement class inheriting `Plugin`
- [ ] Register all capabilities in `register(host)`
- [ ] Export `get_plugin()`
- [ ] Add type annotations for every capability parameter
- [ ] Add validation and clear errors
- [ ] Add tests (happy path + validation + schema)
- [ ] Update `README.md` plugin/tool docs
- [ ] Run full test suite
- [ ] Smoke-test plugin discovery and at least one MCP `tools/call`

---

## 9) Verification Commands

Run from repo root:

```powershell
python -m pytest -q
python -m mcp_host plugins
```

Optional MCP smoke test pattern:

```powershell
python -c "from mcp_host.host import MCPHost; from mcp_host.stdio_server import StdioMCPServer; import json; from mcp_host.plugins.weather import get_plugin; host=MCPHost(version='0.1.0'); host.register_plugin(get_plugin()); s=StdioMCPServer(host); r=s.process_message({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'weather.get_current_weather','arguments':{'latitude':25.7743,'longitude':-80.1937}}}); print(r['result']['content'][0]['text'][:400])"
```

---

## 10) MCP Call Argument Guide for Models

When writing model prompts or examples, provide exact argument names from tool schema.

Template:

- Tool: `<plugin>.<capability>`
- Arguments JSON: `{ "arg_name": <value>, ... }`

Always use names exactly as defined in handler signatures.

Example:

- Tool: `datetime.diff`
- Correct args: `{ "from_date": "2026-04-18", "to_date": "2027-01-01" }`
- Incorrect args: `{ "start_date": "...", "end_date": "..." }`

---

## 11) Definition of Done

A plugin change is complete when:

- tests pass,
- plugin appears in `python -m mcp_host plugins`,
- MCP `tools/list` shows accurate `inputSchema`,
- README includes tool names and argument examples,
- at least one live or mocked MCP `tools/call` is verified.

---

## 12) Exposing a Web UI (optional)

Plugins must not start their own HTTP servers. The host serves everything on one port and mounts plugin UIs at `/plugins/<name>/`.

- In `register(host)`: `host.register_web_ui(self.name, handler, title="My Plugin")`. Keep `self._host = host`.
- `handler(req: WebRequest)` routes on `req.method` and `req.path` (relative to the mount) and must respond: `req.send_html`, `req.send_json`, `req.stream_events` (SSE) or `req.not_found()`. `ValueError` becomes 400, `KeyError` 404.
- Render pages with `render_page(title, body, style=..., script=..., plugin=self.name)` from `mcp_host.web`. It adds the shared `host.css` (palette, buttons, inputs, tables, `.pill`), the nav bar and `window.MCPHost` (`esc`, `api`, `toast`). Only add layout-specific CSS. `.host-page` is the full-height container under the nav.
- Use RELATIVE URLs in the page JS (`api/state`), never `/api/...`.
- POSTs from another origin are refused with 403 by the host. Token-authenticated endpoints that non-browser clients call can opt out with `origin_exempt=("/hook/",)`; authenticate them yourself.
- `host.get_web_url(self.name)` gives the UI URL (with trailing slash) or `None` when no web server runs (stdio mode without `--web`); handle that case.
- Tests: use the `web_host` fixture (`with web_host(host) as base:`) and request `{base}/plugins/<name>/...`.

