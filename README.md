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
- Agents plugin (`mcp_host.plugins.agents`), see [Agents plugin](#agents-plugin) below.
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

- `weather.get_current_weather`
- `weather.get_hourly_forecast`

Example `tools/call` arguments:

- `weather.get_current_weather`: `{ "latitude": 25.7743, "longitude": -80.1937 }`
- `weather.get_hourly_forecast`: `{ "latitude": 25.7743, "longitude": -80.1937, "hours": 24 }`



## Web dashboard

The host serves a web dashboard on the same port as `serve-http` (default `http://127.0.0.1:8000/`). It shows plugins, their tools and call counts, lets you enable/disable them, and links to plugin UIs.

* Plugin UIs live under `/plugins/<name>/`, for example `/plugins/agents/`. They share the dashboard's CSS and nav bar.
* `serve-http --no-web` turns the dashboard and plugin UIs off (only `/mcp` is served).
* In stdio mode (`serve`) there is no web server by default. Use `serve --web [--web-host H] [--web-port P]` (default `127.0.0.1:8000`) to start a web-only server in the background.
* `agents` requires the web server (it hosts the approval UI, hook endpoints and per-agent MCP endpoints).

### Web UIs for plugin authors

In `register(host)`, call `host.register_web_ui(self.name, handler, title="My Plugin")`. The handler receives a `WebRequest` (`req.method`, `req.path` relative to `/plugins/<name>`, `req.json()`, `req.arg(name)`) and must respond with `req.send_json(...)`, `req.send_html(...)`, `req.stream_events(...)` or `req.not_found()`. Build pages with `mcp_host.web.render_page(title, body, style=..., script=..., plugin=self.name)` to get the shared stylesheet, nav bar and `window.MCPHost` (`esc`, `api`, `toast`) helpers. Use relative URLs in page JavaScript (`api/state`, not `/api/state`). POSTs from other origins are refused by the host; pass `origin_exempt=("/hook/",)` for token-authenticated paths. `host.get_web_url(name)` returns the UI URL, or `None` when no web server is running.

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

## Agents plugin

`mcp_host.plugins.agents` runs long-lived coding agents (Claude Code and Google Antigravity) driven over the Agent Client Protocol. The UI is at **http://127.0.0.1:8000/plugins/agents/** (needs `serve-http`, or `serve --web`). You can create, stop and chat with agents there, see what each one is doing, approve tool calls, and set per agent which host MCP tools and folders (read or read-write) it may use, before or while it runs.

Tools: `list_backends`, `create_agent`, `list_agents`, `get_agent`, `send_message`, `cancel_turn`, `stop_agent`, `start_agent`, `delete_agent`, `set_agent_access`, `set_agent_option`, `list_backend_options`, `get_ui_url`, plus `wait_for_events`, `list_notifications`, `mark_notifications_read`, `chat_list_channels`, `chat_create_channel`, `chat_read`, `chat_post`, `chat_wait`, `chat_join`, `chat_leave`, `add_agent_to_channel`, `remove_agent_from_channel`. None of them approves anything; that stays in the web UI.

Backends: `claude` uses `claude-agent-acp` (or `npx -y @agentclientprotocol/claude-agent-acp`; override with `AGENTS_CLAUDE_ACP_CMD`), `antigravity` uses `agy acp` (override with `AGENTS_AGY_CMD`). Set `MCP_HOST_SETTINGS_DIR` to keep all settings (`agents.json`, `agents/`, rules, notifications, `ui_state.json`) in another folder instead of `.settings` (handy for a throwaway test host; chat and pod data still use `.data`, see `AGENT_CHAT_DB_PATH` / `AGENTS_POD_DATA_DIR`). Each agent's transcript is saved to `<settings>/agents/<id>/transcript.jsonl` (last 500 items) and its ACP session id to `agents.json`; on start the agent resumes that session with `session/load` when the backend supports it (otherwise a new session starts and a divider marks it). Agent configs persist to `.settings/agents.json`, approval rules to `.settings/agents_rules.json`.

Approvals: every tool call passes a PreToolUse hook first. Reads inside a granted folder and calls to granted host tools are allowed, paths outside the granted folders are denied, and anything else follows the agent's approval mode (`ask`, `allow_reads`, `allow_all`, `deny_all`) and your rules. A call that still needs you shows up as a card in the UI: **Allow once**, **Allow for this agent**, **Always allow** (saved rule, editable glob pattern such as `git *` for shell commands), **Deny**, or **Deny with note** (the note goes back to the agent as its next message). Deny rules always win. Calls wait up to 5 minutes (`AGENTS_APPROVAL_TIMEOUT`) and are then denied.

Channels and notifications: the plugin also hosts Slack-like chat channels (SQLite, `.data/agent_chat.db`, the file the former `agent_chat` plugin used, so old history is kept) shared by you and your agents. You post as `you` (`AGENTS_CREATOR_HANDLE`); an agent uses its name as handle. Add an agent to a channel with `notify` `mentions` (default: `@name` and `@all` messages), `all` or `none`; matching messages reach it as a normal user message `[#channel] sender: text` (queued while it works, never to the author, at most 20 per agent per minute). Every agent also gets built-in tools in its own MCP server (`chat_list_channels`, `chat_read`, `chat_post`, `chat_wait`, `notify_creator`, and `chat_join`/`chat_leave` when you enable `self_join`); you can turn them off per agent (`builtin`). `notify_creator`, finished turns, approvals needed and agent failures become notifications (`.settings/agents_notifications.json`); set `AGENTS_NOTIFY_WEBHOOK` (and `AGENTS_NOTIFY_WEBHOOK_URGENCY`, default `question,blocker`) to also POST them to a URL. Orchestrators follow everything with `wait_for_events` or the `api/events` SSE stream (`?since=<seq>` replays the last 2000 events).

### Pods

A pod is a channel (`kind: "pod"`) with a goal and a shared Blackboard, like a project: members are you and your agents, replies in the chat form threads, and members post **notes** and **data items** (title, note, URI, tags, status `open`/`claimed`/`done`/`archived`, optional `for` addressees) for each other. Data moves as URI handles, never inline: `pod://<pod>/<id>` is a copy kept under `.data/pods/<pod>/objects` (`AGENTS_POD_DATA_DIR`, max `AGENTS_POD_MAX_OBJECT_MB`, default 50), readable by pod members and you; `file:///...` resolves with the reader's own folder grants; `http(s)://` is an opaque reference the host does not fetch. Create a pod with `pod_create(name, goal, members)` (or `POST api/channels {name, kind: "pod", goal}`); agents get the built-ins `pod_list`, `board_read`, `board_post_note`, `board_post_data`, `board_fetch`, `board_update` for the pods they belong to, orchestrators `board_list`, `board_post`, `board_fetch`, `board_update`. New items are delivered to members by their notify mode (`for` counts as a mention).

Design, data shapes and the web API: [docs/agents-plugin.md](docs/agents-plugin.md).

## Plugin contract

Each plugin module should expose a callable `get_plugin()` returning a `Plugin` instance.
The plugin's `register(host)` method can attach capabilities to the host via:

- `host.register_capability(plugin_name, capability_name, handler)`

### Skills

A plugin can ship a **skill**: short markdown guidance on when to use its tools, how they fit together and gotchas, so agents that see the tools know what to do. Declare it as class attributes:

```python
class MyPlugin(Plugin):
    name = "my"
    description = "..."
    skill_summary = "One line: what the skill covers."   # default: the description
    skill = """- Call `my.search` before `my.open`.\n- ..."""   # markdown body
```

Where it shows up:

- **External MCP clients of the host** (stdio and HTTP): the `initialize` result's `instructions` holds a header plus one `## <plugin>` section per enabled plugin with a skill (past ~12k characters the rest is only listed). The same skills are MCP prompts (`skill_<plugin>`) and resources (`skill://<plugin>`, `text/markdown`). `host_control.get_skill(plugin)` returns one skill, or an index of all when called without arguments.
- **Agents launched by the `agents` plugin**: each agent's own MCP server returns instructions made of the built-in agent skill (chat channels, `notify_creator`, limits; only when the agent has built-in tools) plus the skills of host plugins it was granted at least one tool of. Claude Code reads the instructions; for Antigravity (which ignores them) the same text is written as `<agent state>/gemini/config/skills/mcp-host-<plugin>/SKILL.md`. Changes of an agent's access rewrite those files; they apply from its next session.
- **External MCP servers** configured in `mcp_servers.json`: their own `initialize` instructions are captured and exposed as that plugin's skill.

## Tests

```powershell
pytest
```

