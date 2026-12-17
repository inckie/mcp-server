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

## Channels, creator notifications and the event log (phase 2)

The `agent_chat` plugin is absorbed into `agents`: its SQLite store moves to
`agents/chat_store.py` (same schema and default DB file, so history survives) and the
`agent_chat` plugin package is deleted. Channels are Slack-like rooms that both humans and agents
use. The human creator posts as handle `you` (configurable `AGENTS_CREATOR_HANDLE`).

### Membership and delivery
* Members are rows of the existing `members` table; an agent member uses its agent **name** as handle
  (handles are normalized; agent names must be unique among agents, case-insensitive).
* Each agent membership has `notify: "mentions" | "all" | "none"` (default `mentions`; new column,
  added with `ALTER TABLE` if missing). When a message lands in a channel and the agent is a member
  whose notify setting matches (an `@name` / `@all` mention, or any message for `all`, never its own
  messages), it is **delivered** to the agent as a user message:
  `[#<channel>] <sender>: <text>` (+ `(message id N; reply with chat_post)`). If the agent is working
  it is queued like any message; if stopped it is not delivered (the agent can read the backlog later).
  Delivery to many agents never loops: an agent's own post never notifies itself, and delivered
  messages are marked so an echo storm can't start (cap: at most 20 deliveries per agent per minute;
  beyond that, a single "N more messages in #x, use chat_read" note).
* `#general` exists by default. New agents join no channel unless `channels` is given on create.

### Built-in tools every agent gets (not host tools; always present in its per-agent MCP server,
### identity bound to the agent, no handle parameter)
* `chat_list_channels()` → channels with member lists and whether I'm a member.
* `chat_read(channel, since_id=0, limit=50)`; `chat_post(channel, text, reply_to=None)` (must be a member;
  `@name` mentions work); `chat_wait(channel="", since_id=0, timeout_sec=25)` (waits for messages for me
  in one channel or all my channels).
* `chat_join(channel)` / `chat_leave(channel)`: allowed only if the agent's access has
  `self_join: true` (default false); otherwise the human manages membership.
* `notify_creator(text, urgency="info"|"question"|"blocker", data=None)` → creates a **notification**.
  A `question` or `blocker` also flips the agent's status line to show it.
Built-in tool names are plain (`chat_post`, …) and get the `mcp__host__` / `mcp_host_` prefix like host tools.
The access editor shows them as a locked "Built-in: chat, notify" group; `access.builtin: false` turns them off.

### Notifications
`Notification = {id, agent_id, agent_name, text, urgency, data, created_at, read: bool}`; persisted
(last 500) in `.settings/agents_notifications.json`. Also created automatically (urgency `info`
unless noted) when: an approval is needed (`question`), a turn finishes (`info`, text = first 200 chars
of the agent's reply), an agent errors (`blocker`). Optional outbound webhook: if
`AGENTS_NOTIFY_WEBHOOK` is set, POST the notification JSON there (fire-and-forget thread, 5 s timeout,
only for urgency in `AGENTS_NOTIFY_WEBHOOK_URGENCY`, default `question,blocker`).

### Event log (for orchestrators, FluentOS and VR)
Every bus event gets a monotonically increasing `seq` and is kept in a ring buffer (last 2000).
Event types: `agent`, `transcript`, `approval`, `approval_resolved`, `agent_deleted`, `notification`,
`channel_message`, `channel_members`, `turn_finished` `{agent_id, stop_reason, text}`, `agent_error`.
* `GET api/events?since=<seq>` (SSE) replays from `since` then streams; each SSE item has `id: <seq>`.
* `GET api/events/poll?since=<seq>&types=a,b&agent_ids=x,y&wait=25` → `{events, next}` long-poll.

### New plugin MCP tools (for an orchestrating client)
* `wait_for_events(since=0, types=[], agent_ids=[], wait_seconds=20)` → `{events, next}`; default
  types when empty: `turn_finished, approval, notification, agent_error, channel_message`. Max wait 25 s.
  Calling with `since=0` returns only a `next` cursor (no backlog) so the first call is cheap.
* `list_notifications(unread_only=True, limit=50)`, `mark_notifications_read(ids=[] (all))`.
* Chat for external clients (what `agent_chat` offered; explicit handle): `chat_list_channels()`,
  `chat_create_channel(channel, topic="")`, `chat_read(channel, since_id=0, limit=50, mention_handle=None)`,
  `chat_post(channel, sender, text, reply_to=None)`, `chat_wait(channel, handle, since_id=0, timeout_sec=25, only_mentions=True)`,
  `chat_join(channel, handle, description="")`, `chat_leave(channel, handle)`.
* `add_agent_to_channel(agent_id, channel, notify="mentions")`, `remove_agent_from_channel(agent_id, channel)`.

### New web API
* `GET api/state` additionally returns `channels: [{name, topic, members:[{handle, agent_id?, notify}], last_id, unread}]`,
  `notifications_unread: int`, `creator: "you"`.
* `GET api/channels/<name>/messages?since_id=0&limit=200` → `{messages:[{id, channel, sender, text, mentions, reply_to, created_at, agent_id?}], last_id}`
* `POST api/channels {name, topic}`; `POST api/channels/<name>/delete` (not `general`);
  `POST api/channels/<name>/post {text, reply_to?}` (as the creator);
  `POST api/channels/<name>/members {agent_id, notify}` (add or update); `POST api/channels/<name>/members/remove {agent_id}`;
  `POST api/channels/<name>/read {last_id}` (creator's read marker, drives `unread`).
* `GET api/notifications?unread_only=0&limit=100`; `POST api/notifications/read {ids: []}` (empty = all).
* Create agent body accepts `channels: [{name, notify}]` and `access.builtin`, `access.self_join`.

## Skills (guidance for agents)

Plugins can declare a `skill` (markdown) and `skill_summary` (see README, "Skills"). The agents plugin
uses them in three places:

* `agents/skills.py` holds the **built-in agent skill** (channels, `notify_creator`, limits) and builds
  an agent's skill list: the built-in one when `access.builtin`, plus the skill of every host plugin of
  which the agent has at least one granted tool (the agents plugin itself is never offered).
* The per-agent MCP endpoint returns that list as `initialize.instructions` (header: host tools are named
  `<plugin>_<capability>`, built-ins plain), and as prompts `skill_<plugin>` and resources `skill://<plugin>`.
  Instructions are fixed per MCP session, so an access change shows in the next session; prompts/resources
  are computed per request. Claude Code reads the instructions.
* Antigravity ignores MCP instructions but loads `<gemini-dir>/config/skills/<name>/SKILL.md`
  (frontmatter `name`, `description`; progressive disclosure). `Backend.write_skills` writes
  `mcp-host-<slug>/SKILL.md` for each skill at launch and again when `set_access` changes tools or
  `builtin`, removing stale `mcp-host-*` folders. agy reads them at session start, so a change applies
  from the agent's next session (stop/start it).

The plugin's own skill (for an orchestrating MCP client) is the `agents` section of the host's
instructions and of `host_control.get_skill`.

## Collaboration pods (phase 3)

A **collaboration pod** is a channel (`kind: "pod"`) that is also a shared workspace, like a project in
the Claude app: a goal, members (agents + the creator), a chat with **threads**, and a **Blackboard**
where members post notes and data for each other. It follows FluentOS's Pod Data Exchange Protocol
(wiki `pod-data-exchange-and-uri-protocol`): data moves between members as **URI handles**, never inline,
and every item carries a note so others can decide whether to pick it up without opening it.

### Pod
`Pod = Channel + {kind:"pod", goal: str (markdown, replaces topic), created_by}`. Regular channels keep
working unchanged; `POST api/channels {name, topic, kind:"pod", goal}` creates a pod. Members, notify modes
and delivery are the channel ones.

### Threads (pods and channels)
A message with `reply_to` belongs to the thread of its root: messages get `thread_id` (= root id, or
own id for roots) and roots get `reply_count` and `last_reply_at`. `chat_read(channel, thread_id=…)` reads
one thread; without it, returns roots and loose messages as today plus `reply_count`. Delivery of a thread
reply mentions the thread: `[#pod › thread 12] sender: text`. Agents reply in a thread with
`chat_post(channel, text, reply_to=<root or any message in it>)`.

### Blackboard items
```
BoardItem {
  id, pod, kind: "note" | "data",
  title: str,                 # short, required for data
  note: str,                  # what it is, format, size, who it's for, how to use it (required for data)
  uri: str,                   # data only: the handle (see providers)
  mime: str, size: int|null, tags: [str],
  author, agent_id?, created_at, updated_at,
  status: "open" | "claimed" | "done" | "archived",  claimed_by: handle|"",
  for: [handle],              # optional addressees; they are notified like @mentions
  thread_id: int|null         # chat thread discussing it (created on first comment)
}
```
Stored in the chat SQLite DB (`board_items` table). Events: `board_item` (created) and
`board_item_updated` `{type, item}`. Delivery: a new item is delivered to pod members like a message whose
text is `[#pod board] <author> posted <kind> #<id> "<title>": <note> (<uri>)` using each member's notify
mode (`for` handles count as mentions). Status changes are not delivered (events only).

### Storage providers and URI handles (v1)
* `pod://<pod>/<object-id>` — **pod store**: bytes kept under `.data/pods/<pod>/objects/<object-id>`
  (+ `.json` metadata: mime, size, sha256, author, created_at). Minted by posting content or by sharing a
  file (the host copies it, so readers don't need folder access to the author's workspace).
  Access rights: readable by current pod members and the creator; only the author (or creator) can
  replace/delete. Max object size `AGENTS_POD_MAX_OBJECT_MB` (default 50).
* `file:///…` — a reference to a file the author can read; resolving it is subject to the **reader's**
  folder grants (a reader without access sees the note but must ask, e.g. via chat, for a share).
* `http(s)://…` — external reference; passed through, not fetched by the host.
Unknown schemes are stored as opaque references. A provider registry (`providers.py`, `resolve(uri,
reader) -> bytes|path|error`) keeps this pluggable for later FluentOS providers (`fluent://`, `content://`).

### Agent built-in tools (when `access.builtin`; work only in pods the agent is a member of)
* `pod_list()` → my pods with goal, members, counts.
* `board_read(pod, since_id=0, kind="", status="", tag="", limit=50)` → items (no payloads).
* `board_post_note(pod, text, title="", tags=[], for_=[])`.
* `board_post_data(pod, title, note, content=None | path=None | uri=None, mime="", tags=[], for_=[])` —
  exactly one source: `content` (text, or base64 with mime) → pod store; `path` (a file the agent may read
  under its folder grants) → copied into the pod store; `uri` → stored as a reference. Returns the item
  with its URI.
* `board_fetch(uri, offset=0, limit=65536, save_to="")` → text slice (utf-8) or `{base64}` for binary, plus
  mime/size; `save_to` writes the whole object to a path the agent may write (rw grant) instead.
* `board_update(item_id, status=None, note=None, tags=None)` — `claimed` sets `claimed_by` to me (fails if
  someone else holds it unless `done`/`archived`); only author/claimer/creator may change an item.
The built-in skill gets a "Pods and the Blackboard" section: post results as data items with a useful
note, read the board before starting work, claim before working on an item, mark done, never paste big
payloads into chat — pass URIs.

### Plugin MCP tools (orchestrator/external) and web API
* Tools: `pod_create(name, goal, members=[])`, `board_list(pod, …)`, `board_post(pod, sender, kind, title, note, content|uri, …)`, `board_fetch(uri)`, `board_update(item_id, sender, …)`.
* `GET api/channels/<pod>/board?since_id&kind&status&tag` → `{items, last_id}`;
  `POST api/channels/<pod>/board {kind, title, note, content?, uri?, mime?, tags?, for?}` (as creator; also
  multipart-free file upload via `{filename, content_base64}`);
  `POST api/board/<id>/update {status?, note?, tags?, title?}`; `POST api/board/<id>/delete`;
  `GET api/objects?uri=<pod://…>` → raw bytes with Content-Type (creator access; used for previews/downloads).
* `GET api/channels/<name>/messages?thread_id=N` → one thread; roots carry `reply_count`.
* `api/state.channels[]` gains `kind`, `goal`, `board_count`, `open_items`.

### Implementation plan (not started)
1. **Store and threads** (`chat_store.py`, `channels.py`): `kind`/`goal` on channels, `thread_id`/`reply_count`, `board_items` table, events. Tests.
2. **Providers** (`providers.py`): `pod://` object store with access checks, `file://` via the reader's folder grants, opaque references. Tests.
3. **Agent tools and delivery** (`builtin_tools.py`, `manager.py`): `pod_*`/`board_*` built-ins, board delivery, skill section. Tests.
4. **Plugin MCP tools and web API** (`plugin.py`, `web.py`). Tests.
5. **UI** (`web_ui.py`): Pods sidebar; pod view with Chat (threads open in a side panel), Blackboard (cards with title, note, kind/mime, status, claim/done, preview/download) and Members tabs; goal editable at the top.
6. **Live test**: a Claude agent posts a data item, an Antigravity agent claims it, fetches it by URI and posts a derived item back.
Steps 1 to 4 fit one Sonnet subagent, step 5 another; 6 stays in the main session.

Later: a `fluent://` provider backed by FluentOS storage, per-item ACLs (`readers: [handle]`) and TTLs, and pods spanning hosts.
