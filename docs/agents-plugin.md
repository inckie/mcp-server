# Agents plugin (`mcp_host.plugins.agents`)

Runs long-lived coding agents (Claude Code, Google Antigravity) under the MCP host, lets a
human (dashboard today, FluentOS / VR later) chat with them, see what each is doing, approve
their tool calls, and decide per agent which host MCP tools and which folders it may use.

It replaces the earlier one-shot `claude_code` plugin (`claude -p` per task); its approval broker
lives here now.

## Why ACP

Both agents speak the **Agent Client Protocol** (ACP, https://agentclientprotocol.com), the
JSON-RPC-over-stdio protocol that Zed and other editors use to drive agents. It is what an
editor UI uses, so it gives us chat, streaming, tool-call telemetry and permission prompts
for free, with one client for both agents:

| Backend | Command | Notes |
|---|---|---|
| `claude` | `claude-agent-acp` (npm `@agentclientprotocol/claude-agent-acp`), else `npx -y @agentclientprotocol/claude-agent-acp`. Override: `AGENTS_CLAUDE_ACP_CMD` (JSON list or path) | Uses the user's Claude login. |
| `antigravity` | `agy acp --gemini-dir <agent_state>/gemini --app-data-dir agy` (+ `--add-dir` per extra folder). Override binary: `AGENTS_AGY_CMD` | Uses the user's Google login (verified: auth still works with a private `--gemini-dir`). |

ACP flow used (verified live against agy 1.5.18):

1. `initialize` `{protocolVersion: 1, clientCapabilities: {fs: {readTextFile: true, writeTextFile: true}, terminal: false}, clientInfo}`
2. `session/new` `{cwd, mcpServers: [{type:"http", name:"mcp-host", url, headers:[{name:"Authorization", value:"Bearer <token>"}]}], _meta?}` → `{sessionId, models, modes, configOptions}`
3. `session/prompt` `{sessionId, prompt:[{type:"text", text}]}` → resolves `{stopReason}` when the turn ends.
   While it runs the agent sends `session/update` notifications; `params.update.sessionUpdate` is one of
   `agent_message_chunk`, `agent_thought_chunk`, `user_message_chunk`, `tool_call`, `tool_call_update`,
   `plan`, `usage_update`, `session_info_update` (has `title`), `available_commands_update`,
   `current_mode_update`, `config_option_update`. `tool_call`/`tool_call_update` carry
   `toolCallId, title, kind (read|edit|delete|move|search|execute|think|fetch|other), status
   (pending|in_progress|completed|failed), locations[{path}], rawInput, content`.
4. Agent → client requests we must answer: `session/request_permission`
   `{sessionId, toolCall, options:[{optionId, name, kind: allow_once|allow_always|reject_once|reject_always}]}`
   → result `{outcome: {outcome: "selected", optionId}}` or `{outcome: {outcome: "cancelled"}}`;
   `fs/read_text_file {sessionId, path, line?, limit?}` → `{content}`;
   `fs/write_text_file {sessionId, path, content}` → `null`. Anything else → JSON-RPC error -32601.
5. `session/cancel` (notification) stops the current turn; then kill the process to stop the agent.

## Access control (two gates, both per agent, both changeable while it runs)

**Gate 1, a PreToolUse hook that every tool call passes through, decided by policy, never blocks long.**

* Claude: `session/new` `_meta: {claudeCode: {options: {extraArgs: {settings: "<file>"}, additionalDirectories: [...]}}}`.
  The settings file is `build_hook_settings(hook_url)` from the old runner (HTTP hook, token from env
  `MCP_HOST_APPROVAL_TOKEN`, set in the adapter's process env). The hook POST body is Claude's
  (`tool_name`, `tool_input`, `cwd`); reply `{"hookSpecificOutput": {"hookEventName":"PreToolUse",
  "permissionDecision": allow|deny|ask, "permissionDecisionReason"}}`.
* Antigravity: `<agent_state>/gemini/config/hooks.json` =
  `{"hooks":{"PreToolUse":[{"matcher":"*","hooks":[{"type":"command","command":"<python> <agy_hook.py> <hook_url> <token_file>","timeout":30}]}]}}`
  (forward slashes in paths). agy sanitizes the hook env, so the token goes in a file under the
  agent state dir. agy's hook stdin is JSON: `toolCall: {name, args, id}`, `cwd`, `conversationId`,
  `workspacePaths`, `hookEventName`. `agy_hook.py` POSTs it to the host and prints
  `{"decision": "allow"|"deny"|"force_ask", "reason": "..."}`; on any error it prints deny (exit 0).
  `force_ask` makes agy send `session/request_permission` (verified).
  Tool names seen: `read_file {Path}`, `write_file {Path, Content, Overwrite}`, `run_command {CommandLine, Cwd?}`,
  plus list/search tools with `DirectoryPath`/`SearchPath`/`AbsolutePath` style args.

Policy decision for a call, in order:
1. Path check. Extract every path in the input (Claude: `file_path`, `notebook_path`, `path`;
   agy: keys `Path`, `AbsolutePath`, `DirectoryPath`, `SearchPath`, `TargetFile`, `File`; generic: any
   string value of a key ending in `path`/`Path`/`file`/`dir`). Classify the call read vs write
   (Claude write tools: Write, Edit, MultiEdit, NotebookEdit; agy: names containing write/edit/replace/
   delete/move/create; ACP kind edit/delete/move). Resolve relative paths against the agent cwd,
   normalize case on Windows. Read outside every granted dir → deny. Write outside rw dirs → deny.
   The agent's cwd is always granted (read or rw as configured; default rw).
2. Host MCP tools: calls to tools from the per-agent `mcp-host` server are already filtered by gate 2;
   other MCP servers the agent loads on its own (e.g. user-level config) → ask.
3. Approval broker (`ApprovalBroker.evaluate`, rules scoped globally or to the agent id, plus the agent's
   approval mode `ask|allow_reads|allow_all|deny_all`). Deny rules win.
   Shell commands can't be path-checked → they fall to the broker (ask unless a rule allows).
4. Result `ask` → hook answers ask/force_ask → the agent sends `session/request_permission` →
   we create a pending approval in the broker and block that JSON-RPC answer until the human decides
   (Allow once / Allow for this agent / Always / Deny / Deny with a note). A deny with a note is also
   sent to the agent as the next user message so it can re-plan (FluentOS "Reject + instruct").

The ACP `fs/*` handlers apply the same path check (some agents route file IO through the client).

Honest limit: a shell command can touch any file the OS user can. Real isolation is the pod/VM
boundary (FluentOS "room"); this is the governance layer on top of it.

**Gate 2, a per-agent MCP endpoint (a FluentOS-style "toolbox").**
`POST /plugins/agents/mcp/<agent_id>` (JSON-RPC, MCP streamable HTTP, `Authorization: Bearer <token>`)
lists and runs only the host tools the agent was granted, named `<plugin>_<capability>` (safe for
Claude's tool-name regex; map back via a table). `GET` on the same path opens an SSE stream that
receives `notifications/tools/list_changed` when the grant changes. Calls to a tool no longer
granted fail immediately, so removing a tool mid-run takes effect at once; adding one shows up
when the agent re-lists tools. The `agents` plugin's own tools are never granted to agents.

## Agent model

```
Agent {
  id, name, backend: "claude"|"antigravity", cwd, model (alias of config.model, ""=default),
  config: {configId: value}   # chosen session options, applied with session/set_config_option after session/new
  config_options: [ {id,name,description,category,type:"select",currentValue,options:[{value,name,description}]} ]  # live, model + thinking level only (mode is hidden: approval mode covers it)
  status: "starting"|"idle"|"working"|"waiting_approval"|"stopped"|"error",
  task: str            # the prompt of the current/last turn (first 300 chars)
  status_line: str     # live one-liner: pending approval > current tool call title > "Thinking…" > last text
  title: str           # session_info_update title, if any
  session_id, created_at, updated_at, error,
  access: { tools: ["plugin.capability" or "plugin.*"], dirs: [{path, mode:"read"|"rw"}], approval_mode },
  transcript: [ {id, type:"user"|"agent"|"thought"|"tool"|"plan"|"system", text?, tool?:{toolCallId,title,kind,status,locations,input}, entries?, ts} ]  (last 500)
  queue: [str]         # messages sent while working; sent in order when the turn ends
  usage: {used, size} | null
}
```

Agent configs (not processes) persist to `.settings/agents.json`; after a host restart they show
as `stopped` and `start` brings them back with a fresh session.

## Plugin MCP tools (for an orchestrating agent; none of them approve anything)

`list_backends`, `create_agent(backend, name, cwd, model="", tools=[], dirs=[], approval_mode="ask", prompt="", config={})`,
`set_agent_option(agent_id, config_id, value)`, `list_backend_options(backend, refresh=False)`,
`list_agents`, `get_agent(agent_id, wait_seconds=0, transcript_limit=20)`,
`send_message(agent_id, text, wait_seconds=20)` (waits up to 25 s for the turn to end, returns status + new
transcript items), `cancel_turn(agent_id)`, `stop_agent(agent_id)`, `start_agent(agent_id)`,
`delete_agent(agent_id)`, `set_agent_access(agent_id, tools=None, dirs=None, approval_mode=None)`,
`get_ui_url()`.

## Web API (mounted at `/plugins/agents/`, same-origin, JSON)

* `GET api/state?since=<version>&wait=25` → `{version, agents:[AgentSummary], pending:[Approval], rules, backends:[{id,name,available,detail}], host_tools:[{name:"plugin.capability", plugin, description}]}`
  AgentSummary = Agent without transcript + `pending_count`.
* `GET api/agents/<id>?transcript=200` → full Agent.
* `GET api/events` → SSE, one `data: {json}` per event: `{type:"agent", agent: AgentSummary}`,
  `{type:"transcript", agent_id, item}`, `{type:"approval", approval}`, `{type:"approval_resolved", id}`.
  This is the feed FluentOS live tiles / VR surfaces subscribe to.
* `POST api/agents` create body = create_agent args → AgentSummary
* `POST api/agents/<id>/message {text}`; `POST api/agents/<id>/cancel`; `POST api/agents/<id>/stop`;
  `POST api/agents/<id>/start`; `POST api/agents/<id>/delete`; `POST api/agents/<id>/access {tools?, dirs?, approval_mode?}`
* `GET api/backends/<id>/options` → `{backend, config_options, probed_at, error}`; spawns the backend once (blocks, ~60 s max) to read `configOptions` from `session/new`, then serves the cache (memory + `.settings/agents_backend_options.json`; also refreshed by every real agent start). Never probed at host startup. `POST api/backends/<id>/options/refresh` probes again.
* `POST api/agents/<id>/config {configId, value}` → `session/set_config_option` on a running agent; always saved to the agent config.
* `POST api/decide {id, decision: allow|deny, remember: none|agent|always, pattern?, note?}`
* `POST api/rules {tool, pattern, decision, agent_id?}`; `POST api/rules/delete {id}`
* Hooks (origin-exempt, token-auth): `POST hook/<agent_id>` (X-Approval-Token header; body is Claude's or agy's hook payload, the backend parses it).
* Per-agent MCP (origin-exempt, bearer token): `POST|GET mcp/<agent_id>`.

Approval = `{id, agent_id, agent_name, tool_name, title, kind, subject, tool_input, locations, cwd, created_at, suggested_pattern}`.
