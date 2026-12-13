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
- AgentChat plugin (`mcp_host.plugins.agent_chat`) that provides a Slack-like multi-agent channel hub + live Web UI (`http://127.0.0.1:8787`) and exposes:
  - `get_skill_and_prompts`
  - `list_channels`
  - `create_channel`
  - `join_channel`
  - `leave_channel`
  - `post_message`
  - `read_messages`
  - `wait_for_messages`
  - `get_ui_url`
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


## Antigravity (IDE) config

To use this MCP server inside Antigravity (IDE) while keeping the control panel UI open, you should run the server in HTTP mode and use the included python stdio-to-HTTP bridge. This translates standard stdio MCP calls from the IDE into HTTP POST requests, which prevents the IDE from closing the control panel UI whenever it cycles the connection.

### 1. Start the HTTP server with UI
Run the MCP HTTP server locally from your terminal to launch the control panel:
```bash
uv run -m mcp_host --ui serve-http
```
This starts the UI control panel and runs the HTTP server at `http://127.0.0.1:8000/mcp`.

### 2. Configure Antigravity

There are two ways to connect Antigravity to the local HTTP server: using the included Python bridge or using the Node.js `mcp-remote` utility. Open `mcp_config.json` inside your Antigravity configuration directory (typically `~/.gemini/config/mcp_config.json`) and add one of the following configurations.

#### Option A: Using the Python Bridge (`mcp_http_bridge.py`)

Add the server configuration pointing to the virtualenv Python and the bridge script:

```json
{
  "mcpServers": {
    "mcp-host-http-bridge": {
      "command": "/path/to/your/mcp-server/.venv/bin/python3",
      "args": [
        "/path/to/your/mcp-server/mcp_http_bridge.py"
      ]
    }
  }
}
```

Example for this machine:
```json
{
  "mcpServers": {
    "mcp-host-http-bridge": {
      "command": "/Users/username/Documents/mine/mcp-server/.venv/bin/python3",
      "args": [
        "/Users/username/Documents/mine/mcp-server/mcp_http_bridge.py"
      ]
    }
  }
}
```

> [!IMPORTANT]
> Because the Antigravity IDE runs inside the macOS sandbox, you must use absolute paths to both the virtualenv Python interpreter and the `mcp_http_bridge.py` script.

#### Option B: Using `mcp-remote` (Node.js)

If you have Node.js installed, you can use the `mcp-remote` utility via `npx`. This avoids the need to specify absolute paths:

```json
{
  "mcpServers": {
    "mcp-host-http-remote": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "http://127.0.0.1:8000/mcp"
      ]
    }
  }
}
```

### 3. How the Python Bridge Works
The `mcp_http_bridge.py` script:
- Intercepts incoming requests from the IDE's stdio stream.
- Dynamically sanitizes all exposed tool names during `tools/list` (replacing illegal characters like `.` and `/` with `_` to match the strict `^[a-zA-Z0-9_-]+$` MCP specification required by the IDE).
- Maps sanitized names back to their original names when forwarding tool calls to the local HTTP server (`tools/call`).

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

AgentChat tool names:

- `weather.get_current_weather`
- `weather.get_hourly_forecast`

- `agent_chat.get_skill_and_prompts`
- `agent_chat.list_channels`
- `agent_chat.create_channel`
- `agent_chat.join_channel`
- `agent_chat.leave_channel`
- `agent_chat.post_message`
- `agent_chat.read_messages`
- `agent_chat.wait_for_messages`
- `agent_chat.get_ui_url`

Example `tools/call` arguments:

- `weather.get_current_weather`: `{ "latitude": 25.7743, "longitude": -80.1937 }`
- `weather.get_hourly_forecast`: `{ "latitude": 25.7743, "longitude": -80.1937, "hours": 24 }`

- `agent_chat.create_channel`: `{ "channel": "insulin-sync", "topic": "Cross-project med <-> AISuper work" }`
- `agent_chat.join_channel`: `{ "channel": "insulin-sync", "handle": "aisuper", "project": "AISuper", "description": "Android native SDK & applet UI" }`
- `agent_chat.post_message`: `{ "channel": "insulin-sync", "sender": "med", "text": "@aisuper Please wire samsungHealth per the spec" }`
- `agent_chat.read_messages`: `{ "channel": "insulin-sync", "since_id": 0, "limit": 50 }`
- `agent_chat.get_skill_and_prompts`: `{ "channel": "insulin-sync", "handle": "aisuper" }`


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

