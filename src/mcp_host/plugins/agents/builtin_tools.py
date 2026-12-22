"""Tools every agent gets in its per-agent MCP server, besides the host tools it was granted.

They are not host capabilities: the identity is the agent itself (no handle parameter), and they
cannot be shadowed by a host plugin (the toolbox reserves these names).
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Callable

from mcp_host.plugins.agents.policy import RW, granted_dirs, is_within, normalize_path

if TYPE_CHECKING:
    from mcp_host.plugins.agents.manager import Agent, AgentManager

_CH = {"type": "string", "description": "Channel name, with or without #."}
_POD = {"type": "string", "description": "Pod name (a channel of kind pod you are a member of)."}
_TAGS = {"type": "array", "items": {"type": "string"}}
_FOR = {"type": "array", "items": {"type": "string"}, "description": "Handles to notify like an @mention."}


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or []}


BUILTIN_TOOLS: dict[str, dict[str, Any]] = {
    "chat_list_channels": {
        "description": "List the chat channels with their members and whether you are a member. "
                       "Messages for you arrive as '[#channel] sender: text' in your conversation.",
        "inputSchema": _schema({}),
    },
    "chat_read": {
        "description": "Read messages of a channel you are a member of. Returns {messages, last_id}; pass last_id as since_id next time. "
                       "Roots of threads carry reply_count; thread_id reads one thread.",
        "inputSchema": _schema({"channel": _CH, "since_id": {"type": "integer", "default": 0},
                                "limit": {"type": "integer", "default": 50},
                                "thread_id": {"type": "integer", "description": "Read only this thread (id of its first message)."}},
                               ["channel"]),
    },
    "chat_post": {
        "description": "Post a message to a channel you are a member of. Use @name to address another member, @all for everyone.",
        "inputSchema": _schema({"channel": _CH, "text": {"type": "string"},
                                "reply_to": {"type": "integer", "description": "Id of the message you answer (replies form a thread)."}},
                               ["channel", "text"]),
    },
    "chat_wait": {
        "description": "Wait (max 25 s) for new messages addressed to you in one channel, or in all your channels when channel is empty. "
                       "Returns {timed_out, last_id, messages}; pass last_id as since_id to the next call.",
        "inputSchema": _schema({"channel": {"type": "string", "default": ""}, "since_id": {"type": "integer", "default": 0},
                                "timeout_sec": {"type": "number", "default": 25}}),
    },
    "chat_join": {
        "description": "Join a channel (only when your creator allowed it).",
        "inputSchema": _schema({"channel": _CH}, ["channel"]),
    },
    "chat_leave": {
        "description": "Leave a channel (only when your creator allowed it).",
        "inputSchema": _schema({"channel": _CH}, ["channel"]),
    },
    "notify_creator": {
        "description": "Send a notification to your human creator. urgency: info (FYI), question (you need an answer) "
                       "or blocker (you cannot continue). Optional data: any JSON, e.g. file URIs.",
        "inputSchema": _schema({"text": {"type": "string"},
                                "urgency": {"type": "string", "enum": ["info", "question", "blocker"], "default": "info"},
                                "data": {"description": "Optional structured details."}}, ["text"]),
    },
    "pod_list": {
        "description": "List the collaboration pods you are in: goal, members, board counts.",
        "inputSchema": _schema({}),
    },
    "board_read": {
        "description": "Read a pod's Blackboard (items without payloads). Returns {items, last_id}; pass last_id as since_id next time.",
        "inputSchema": _schema({"pod": _POD, "since_id": {"type": "integer", "default": 0},
                                "kind": {"type": "string", "enum": ["note", "data"], "description": "Omit for all kinds."},
                                "status": {"type": "string", "enum": ["open", "claimed", "done", "archived"], "description": "Omit for all statuses."},
                                "tag": {"type": "string"}, "limit": {"type": "integer", "default": 50}}, ["pod"]),
    },
    "board_post_note": {
        "description": "Post a short note to a pod's Blackboard (a claim, a question, a status). for_ lists handles to notify.",
        "inputSchema": _schema({"pod": _POD, "text": {"type": "string"}, "title": {"type": "string"}, "tags": _TAGS,
                                "for_": _FOR}, ["pod", "text"]),
    },
    "board_post_data": {
        "description": "Share data on a pod's Blackboard as a URI. Give exactly one source: content (text, or base64 with "
                       "encoding='base64'), path (a file you may read; copied into the pod) or uri (an existing reference). "
                       "note must say what it is, the format and size, and who it is for.",
        "inputSchema": _schema({"pod": _POD, "title": {"type": "string"}, "note": {"type": "string"},
                                "content": {"type": "string"}, "encoding": {"type": "string", "enum": ["text", "base64"], "default": "text"},
                                "path": {"type": "string"}, "uri": {"type": "string"}, "mime": {"type": "string"},
                                "tags": _TAGS, "for_": _FOR}, ["pod", "title", "note"]),
    },
    "board_fetch": {
        "description": "Fetch data by URI (pod://, or file:// within your folders): a text slice or {base64}. "
                       "save_to writes the whole object to a path you may write instead.",
        "inputSchema": _schema({"uri": {"type": "string"}, "offset": {"type": "integer", "default": 0},
                                "limit": {"type": "integer", "default": 65536}, "save_to": {"type": "string"}}, ["uri"]),
    },
    "agent_spawn": {
        "description": "Start a new agent for a task (only when your creator allowed it). It works in cwd, an existing folder, "
                       "asks the human before each tool call, and gets at most your host tools. Give it a complete prompt: "
                       "it does not see your conversation. Returns its id; follow it with agent_list_spawned.",
        "inputSchema": _schema({"name": {"type": "string", "description": "Short unique name, e.g. fix-login-bug."},
                                "cwd": {"type": "string", "description": "Absolute path of the project folder it works in."},
                                "prompt": {"type": "string", "description": "The task, complete and self-contained."},
                                "backend": {"type": "string", "description": "claude or antigravity; omit for your own backend."},
                                "tools": {"type": "array", "items": {"type": "string"},
                                          "description": "Host tools to grant, a subset of yours; omit for none."}},
                               ["name", "cwd", "prompt"]),
    },
    "agent_list_spawned": {
        "description": "The agents you started, with their status and what each is doing now.",
        "inputSchema": _schema({}),
    },
    "board_update": {
        "description": "Change a board item: status 'claimed' (before you work on it), 'done', 'open' (release) or 'archived'; "
                       "or its note or tags.",
        "inputSchema": _schema({"item_id": {"type": "integer"},
                                "status": {"type": "string", "enum": ["open", "claimed", "done", "archived"]},
                                "note": {"type": "string"}, "tags": _TAGS}, ["item_id"]),
    },
}
BUILTIN_NAMES = frozenset(BUILTIN_TOOLS)
SELF_JOIN_TOOLS = frozenset({"chat_join", "chat_leave"})
SPAWN_TOOLS = frozenset({"agent_spawn", "agent_list_spawned"})


def listed(policy: Any) -> list[dict[str, Any]]:
    """Definitions of the built-in tools this agent's policy offers."""
    if not policy.builtin:
        return []
    return [{"name": n, **d} for n, d in BUILTIN_TOOLS.items()
            if (n not in SELF_JOIN_TOOLS or policy.self_join) and (n not in SPAWN_TOOLS or policy.spawn)]


def call(manager: "AgentManager", agent: "Agent", name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Run a built-in tool; the MCP result. Errors come back as isError results the agent can read."""
    try:
        if not agent.access.builtin:
            raise ValueError("Built-in tools are turned off for this agent.")
        if name in SELF_JOIN_TOOLS and not agent.access.self_join:
            raise ValueError("Your creator manages your channel membership; ask them to add or remove you.")
        if name in SPAWN_TOOLS and not agent.access.spawn:
            raise ValueError("Your creator has not allowed you to start agents.")
        result = _HANDLERS[name](manager, agent, args)
        return {"content": [{"type": "text", "text": json.dumps(result)}]}
    except (ValueError, KeyError, TypeError, OSError) as exc:
        text = exc.args[0] if isinstance(exc, KeyError) and exc.args else str(exc)
        return {"content": [{"type": "text", "text": f"{type(exc).__name__}: {text}"}], "isError": True}


def _int(args: dict[str, Any], key: str, default: int) -> int:
    value = args.get(key)
    return default if value in (None, "") else int(value)


def _list(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    return m.channels.agent_list(a)


def _read(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    thread = args.get("thread_id")
    return m.channels.agent_read(a, args.get("channel", ""), _int(args, "since_id", 0), _int(args, "limit", 50),
                                 int(thread) if thread else None)


def _post(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    reply_to = args.get("reply_to")
    return m.channels.agent_post(a, args.get("channel", ""), args.get("text", ""), int(reply_to) if reply_to else None)


def _wait(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    return m.channels.agent_wait(a, args.get("channel") or "", _int(args, "since_id", 0), float(args.get("timeout_sec") or 25))


def _join(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    return m.channels.agent_join(a, args.get("channel", ""))


def _leave(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    return m.channels.agent_leave(a, args.get("channel", ""))


def _notify(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    item = m.notify_creator(a.id, str(args.get("text", "")), str(args.get("urgency") or "info"), args.get("data"))
    return {"notified": True, "id": item["id"], "urgency": item["urgency"]}


def _pod_list(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    return m.channels.agent_pod_list(a)


def _board_read(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    return m.channels.agent_board_read(a, args.get("pod", ""), _int(args, "since_id", 0), str(args.get("kind") or ""),
                                       str(args.get("status") or ""), str(args.get("tag") or ""), _int(args, "limit", 50))


def _for(args: dict[str, Any]) -> Any:
    return args.get("for_", args.get("for"))


def _board_note(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    return m.channels.agent_board_post(a, args.get("pod", ""), "note", title=str(args.get("title") or ""),
                                       note=str(args.get("text") or ""), tags=args.get("tags"), for_=_for(args))


def _board_data(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    return m.channels.agent_board_post(
        a, args.get("pod", ""), "data", title=str(args.get("title") or ""), note=str(args.get("note") or ""),
        content=args.get("content"), encoding=str(args.get("encoding") or "text"), path=args.get("path") or None,
        uri=args.get("uri") or None, mime=str(args.get("mime") or ""), tags=args.get("tags"), for_=_for(args))


def _board_fetch(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    return m.channels.agent_board_fetch(a, str(args.get("uri") or ""), _int(args, "offset", 0), _int(args, "limit", 65536),
                                        str(args.get("save_to") or ""))


def _spawn(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    wanted = args.get("tools") or []
    if not isinstance(wanted, list):
        raise ValueError("tools must be a list")
    extra = [t for t in wanted if not a.access.tool_granted(str(t))]
    if extra:
        raise ValueError(f"You can only grant host tools you have yourself; not granted to you: {extra}")
    # A child gets read-write on its own working folder, so it may only work where the parent can write.
    cwd = normalize_path(str(args.get("cwd") or "") or a.cwd, a.cwd)
    if not any(mode == RW and is_within(cwd, d) for d, mode in granted_dirs(a.access, a.cwd)):
        raise ValueError(f"cwd {cwd} is outside the folders you can write to; pick one of those (default: your own)")
    child = m.create(str(args.get("backend") or a.backend), str(args.get("name") or ""), cwd,
                     tools=[str(t) for t in wanted], approval_mode="ask", prompt=str(args.get("prompt") or ""),
                     parent=a.id)
    return {"id": child.id, "name": child.name, "cwd": child.cwd, "status": child.status}


def _list_spawned(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    return [{k: s.get(k) for k in ("id", "name", "cwd", "status", "task", "status_line", "title")}
            for s in m.summaries() if s.get("parent") == a.id]


def _board_update(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    return m.channels.agent_board_update(a, _int(args, "item_id", 0), args.get("status"), args.get("note"), args.get("tags"))


_HANDLERS: dict[str, Callable[["AgentManager", "Agent", dict[str, Any]], Any]] = {
    "chat_list_channels": _list, "chat_read": _read, "chat_post": _post, "chat_wait": _wait,
    "chat_join": _join, "chat_leave": _leave, "notify_creator": _notify,
    "pod_list": _pod_list, "board_read": _board_read, "board_post_note": _board_note, "board_post_data": _board_data,
    "board_fetch": _board_fetch, "board_update": _board_update,
    "agent_spawn": _spawn, "agent_list_spawned": _list_spawned,
}
