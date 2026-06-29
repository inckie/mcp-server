# MCP Host

A lightweight Python app that hosts MCP servers as plugins.

## What is included

- Plugin-based host runtime under `src/mcp_host/`
- Dynamic plugin loader (`mcp_host.plugin_loader`)
- First built-in control plugin (`mcp_host.plugins.host_control`) that exposes:
  - `get_version`
  - `list_plugins`
- Date/Time plugin (`mcp_host.plugins.datetime_plugin`) that exposes:
  - `now`
  - `diff`
- Weather plugin (`mcp_host.plugins.weather`) that exposes:
  - `get_current_weather`
  - `get_hourly_forecast`
- Miami MetroMover plugin (`mcp_host.plugins.miami_metromover`) that exposes:
  - `list_stations`
  - `list_loops`
  - `get_trains`
  - `get_station_arrivals`
  - `get_loop_svg`
  - `find_nearest_station`
- CLI commands:
  - `version`
  - `plugins`
  - `serve`
  - `serve-http`

## Quick start

```powershell
python -m pip install -e .[dev]
python -m mcp_host version
python -m mcp_host plugins
```

Run as an MCP stdio server:

```powershell
python -m mcp_host serve
```

Run as an MCP HTTP server (for URL-based clients):

```powershell
python -m mcp_host serve-http --host 0.0.0.0 --port 8000 --path /mcp
```

You can also run through the script entrypoint:

```powershell
mcp-host version
mcp-host plugins
mcp-host serve
mcp-host serve-http --host 0.0.0.0 --port 8000 --path /mcp
```

## LM Studio config

Use process mode and point to this project as the working directory:

```json
{
  "mcpServers": {
    "mcp-host": {
      "command": "python",
      "args": ["-m", "mcp_host", "serve"],
      "cwd": "D:\\Work\\Tools\\AI\\MCP"
    }
  }
}
```

Alternative module entrypoint:

```json
{
  "mcpServers": {
    "mcp-host": {
      "command": "python",
      "args": ["-m", "mcp_host.serve_stdio"],
      "cwd": "D:\\Work\\Tools\\AI\\MCP"
    }
  }
}
```

If your LM Studio setup supports URL-based MCP servers, you can run this app yourself
and point LM Studio at the HTTP endpoint:

```json
{
  "mcpServers": {
    "mcp-host-http": {
      "url": "http://127.0.0.1:8000/mcp"
    }
  }
}
```

Optional headers are supported by LM Studio config and passed through by the client:

```json
{
  "mcpServers": {
    "mcp-host-http": {
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "Authorization": "Bearer <TOKEN>"
      }
    }
  }
}
```


## Connecting External MCP Servers

The host can connect to external MCP servers and expose their tools dynamically as host plugins. External servers are configured in a JSON file using the standard MCP configuration format.

### Configuration Format

Create a JSON configuration file (e.g., `mcp_config.json`):

```json
{
  "mcpServers": {
    "mcp-android-http": {
      "url": "http://192.168.1.180:8765"
    },
    "wikiknowledge": {
      "url": "http://localhost:8000/mcp/sse"
    },
    "codebase-memory-mcp": {
      "command": "python",
      "args": ["-m", "codebase_memory_mcp"]
    }
  }
}
```

* **Stdio Servers**: Defined using `command`, along with optional `args` (list of strings) and `env` (object).
* **SSE/HTTP Servers**: Defined using `url`. If the URL contains `sse` (case-insensitive), it connects using a persistent Server-Sent Events (SSE) channel; otherwise, it falls back to standard HTTP POST JSON-RPC.

### Usage

By default, if `mcp_config.json` exists in the current working directory, it will be loaded automatically on startup.

You can specify a custom configuration file path using the `-c` or `--config` CLI option:

```powershell
mcp-host --config /path/to/custom_config.json plugins
mcp-host --config /path/to/custom_config.json serve
```

Exposed MCP tools are generated from plugin capabilities using this naming pattern:

- `<plugin>.<capability>`

MetroMover tool names:

- `weather.get_current_weather`
- `weather.get_hourly_forecast`

- `miami_metromover.list_stations`
- `miami_metromover.list_loops`
- `miami_metromover.get_trains`
- `miami_metromover.get_station_arrivals`
- `miami_metromover.get_loop_svg`
- `miami_metromover.find_nearest_station`

Example `tools/call` arguments:

- `weather.get_current_weather`: `{ "latitude": 25.7743, "longitude": -80.1937 }`
- `weather.get_hourly_forecast`: `{ "latitude": 25.7743, "longitude": -80.1937, "hours": 24 }`

- `miami_metromover.get_trains`: `{ "train_id": "943" }`
- `miami_metromover.get_station_arrivals`: `{ "station_id": "GVT" }`
- `miami_metromover.get_loop_svg`: `{ "loop_id": "INN" }`
- `miami_metromover.find_nearest_station`: `{ "latitude": 25.7759, "longitude": -80.1961 }`
- `miami_metromover.find_nearest_station` (with limit): `{ "latitude": 25.7759, "longitude": -80.1961, "max_distance_km": 0.5 }`


## Control Panel UI

You can launch a graphical control panel alongside the MCP server (either stdio or HTTP mode) by providing the `--ui` command-line argument.

```powershell
# Run MCP stdio server with Control Panel
mcp-host --ui serve

# Run MCP HTTP server with Control Panel
mcp-host --ui serve-http --port 8000
```

The control panel allows you to:
* View all registered plugins and their capabilities/tools.
* Enable or disable individual plugins and tools in real-time. Disabled tools are automatically filtered out from `tools/list` client requests and blocked during invocation.
* View real-time call counts for each plugin and tool.
* Inspect JSON Schemas for each capability directly.

## Plugin contract

Each plugin module should expose a callable `get_plugin()` returning a `Plugin` instance.
The plugin's `register(host)` method can attach capabilities to the host via:

- `host.register_capability(plugin_name, capability_name, handler)`

## Tests

```powershell
pytest
```

