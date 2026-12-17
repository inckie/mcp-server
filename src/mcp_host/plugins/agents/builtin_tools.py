"""Tools every agent gets in its per-agent MCP server, besides the host tools it was granted.

They are not host capabilities: the identity is the agent itself (no handle parameter), and they
cannot be shadowed by a host plugin (the toolbox reserves these names).
"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from mcp_host.plugins.agents.manager import Agent, AgentManager

_CH = {"type": "string", "description": "Channel name, with or without #."}


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required or []}


BUILTIN_TOOLS: dict[str, dict[str, Any]] = {
    "chat_list_channels": {
        "description": "List the chat channels with their members and whether you are a member. "
                       "Messages for you arrive as '[#channel] sender: text' in your conversation.",
        "inputSchema": _schema({}),
    },
    "chat_read": {
        "description": "Read messages of a channel you are a member of. Returns {messages, last_id}; pass last_id as since_id next time.",
        "inputSchema": _schema({"channel": _CH, "since_id": {"type": "integer", "default": 0},
                                "limit": {"type": "integer", "default": 50}}, ["channel"]),
    },
    "chat_post": {
        "description": "Post a message to a channel you are a member of. Use @name to address another member, @all for everyone.",
        "inputSchema": _schema({"channel": _CH, "text": {"type": "string"},
                                "reply_to": {"type": "integer", "description": "Id of the message you answer."}},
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
}
BUILTIN_NAMES = frozenset(BUILTIN_TOOLS)
SELF_JOIN_TOOLS = frozenset({"chat_join", "chat_leave"})


def listed(policy: Any) -> list[dict[str, Any]]:
    """Definitions of the built-in tools this agent's policy offers."""
    if not policy.builtin:
        return []
    return [{"name": n, **d} for n, d in BUILTIN_TOOLS.items() if n not in SELF_JOIN_TOOLS or policy.self_join]


def call(manager: "AgentManager", agent: "Agent", name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Run a built-in tool; the MCP result. Errors come back as isError results the agent can read."""
    try:
        if not agent.access.builtin:
            raise ValueError("Built-in tools are turned off for this agent.")
        if name in SELF_JOIN_TOOLS and not agent.access.self_join:
            raise ValueError("Your creator manages your channel membership; ask them to add or remove you.")
        result = _HANDLERS[name](manager, agent, args)
        return {"content": [{"type": "text", "text": json.dumps(result)}]}
    except (ValueError, KeyError, TypeError) as exc:
        text = exc.args[0] if isinstance(exc, KeyError) and exc.args else str(exc)
        return {"content": [{"type": "text", "text": f"{type(exc).__name__}: {text}"}], "isError": True}


def _int(args: dict[str, Any], key: str, default: int) -> int:
    value = args.get(key)
    return default if value in (None, "") else int(value)


def _list(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    return m.channels.agent_list(a)


def _read(m: "AgentManager", a: "Agent", args: dict[str, Any]) -> Any:
    return m.channels.agent_read(a, args.get("channel", ""), _int(args, "since_id", 0), _int(args, "limit", 50))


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


_HANDLERS: dict[str, Callable[["AgentManager", "Agent", dict[str, Any]], Any]] = {
    "chat_list_channels": _list, "chat_read": _read, "chat_post": _post, "chat_wait": _wait,
    "chat_join": _join, "chat_leave": _leave, "notify_creator": _notify,
}
