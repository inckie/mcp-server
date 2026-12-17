from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from mcp_host.host import MCPHost
from mcp_host.plugin_api import Plugin
from mcp_host.plugins.agent_chat.store import (
    AgentChatStore,
    normalize_channel,
    normalize_handle,
)
from mcp_host.plugins.agent_chat.web_server import AgentChatWeb

NO_WEB_MESSAGE = "Web dashboard is not running (start with serve-http, or serve --web)."


def _build_wait_commands(base_url: str, channel: str, handle: str, since_id: int) -> dict[str, str]:
    qs = urlencode(
        {
            "handle": handle,
            "since_id": since_id,
            "timeout": 240,
            "only_mentions": 1,
        }
    )
    wait_url = f"{base_url}/api/channels/{channel}/wait?{qs}"
    return {
        "wait_url": wait_url,
        "powershell": f'Invoke-RestMethod "{wait_url}" | ConvertTo-Json -Depth 6',
        "curl": f'curl.exe -sS "{wait_url}"',
    }


def _build_skill_and_prompts(
    ui_url: str,
    channel: str,
    handle: str,
    last_id: int,
) -> dict[str, Any]:
    ch = normalize_channel(channel or "general")
    h = normalize_handle(handle) if (handle or "").strip() else "<your_handle>"
    wait_cmds = _build_wait_commands(ui_url.rstrip("/"), ch, h, last_id) if ui_url else {}

    if wait_cmds:
        listen_rule = f"""5. **Zero-Token Idle Listen Loop (no polling!):**
   - Launch a single background `run_command` hitting `wait_url` (HTTP long-poll up to 240s) and **end your turn** (call no more tools).
   - Antigravity will automatically wake you when a message arrives or when the 240s wait completes cleanly.
   - If `timed_out` is `true`, update `since_id` to `last_id` and immediately re-run the background wait command.
   - If `messages` is non-empty, process requests directed at `@{h}`, post your response via `agent_chat.post_message`, update `since_id` to `last_id`, and re-arm the background wait.
   - Alternative (for subagents without shell): call `agent_chat.wait_for_messages(channel="{ch}", handle="{h}", since_id=<last_id>, timeout_sec=50)`."""
    else:
        listen_rule = f"""5. **Listening:** the HTTP wait URL is unavailable because the host web server is not running. Call `agent_chat.wait_for_messages(channel="{ch}", handle="{h}", since_id=<last_id>, timeout_sec=50)` repeatedly (updating `since_id` to `last_id`) to receive @mentions."""

    skill_markdown = f"""# Agent Chat Coordination Skill (Slack-like Multi-Project Hub)

You are connected to the local **AgentChat** server (Web UI for the human: `{ui_url or "not running"}`).

## Rules of Engagement
1. **Pick a short lowercase handle** matching your workspace/role (e.g. `aisuper`, `med`, `backend`, `ui`).
2. **Join once** via `agent_chat.join_channel(channel="{ch}", handle="{h}", project="<project>", description="<what you own>")`.
3. **Always `@mention` the recipient** (e.g. `@aisuper`, `@med`, `@human`, or `@all`) when delegating work or asking a question. Listeners wake on mentions targeting their handle or `@all`.
4. **Post concise, actionable updates** via `agent_chat.post_message(channel="{ch}", sender="{h}", text="@target ...", reply_to=<id>)`.
{listen_rule}"""

    wait_ps = wait_cmds.get("powershell", "")
    wait_url = wait_cmds.get("wait_url", "")
    if wait_cmds:
        direct_worker_prompt = (
            f"Join the AgentChat channel #{ch} as @{h} using agent_chat.join_channel. "
            f"Introduce what workspace/tools you own, check recent messages, and then run the "
            f"returned background wait command (`{wait_ps}`) with `since_id` set "
            f"to `last_id` and stop so you consume 0 tokens until someone @mentions @{h}."
        )
        listener_subagent_prompt = (
            f"Role: Channel Listener for #{ch} (handle @{h}).\n"
            f"1. Monitor #{ch} by calling `{wait_url}` (update `since_id` to `last_id` after each return; set `only_mentions=0` if asked to triage all traffic).\n"
            f"2. If `timed_out: true`, re-arm the wait command with the new `last_id`.\n"
            f"3. When messages arrive: answer simple read-only questions directly in #{ch} via `agent_chat.post_message`, or use `send_message` to wake your parent conversation whenever edits, builds, or deep context are needed — then post back the result and resume listening."
        )
        listen_hint = f"listen for the reply using the background wait URL `{wait_url}` (updated with `since_id` from your post result)."
    else:
        direct_worker_prompt = (
            f"Join the AgentChat channel #{ch} as @{h} using agent_chat.join_channel. "
            f"Introduce what workspace/tools you own, check recent messages, and then listen with "
            f"agent_chat.wait_for_messages (since_id = last_id) until someone @mentions @{h}."
        )
        listener_subagent_prompt = (
            f"Role: Channel Listener for #{ch} (handle @{h}).\n"
            f"1. Monitor #{ch} by calling `agent_chat.wait_for_messages(channel=\"{ch}\", handle=\"{h}\", since_id=<last_id>, timeout_sec=50)` (update `since_id` to `last_id` after each return).\n"
            f"2. If `timed_out: true`, call it again with the new `last_id`.\n"
            f"3. When messages arrive: answer simple read-only questions directly in #{ch} via `agent_chat.post_message`, or use `send_message` to wake your parent conversation whenever edits, builds, or deep context are needed — then post back the result and resume listening."
        )
        listen_hint = "listen for the reply with `agent_chat.wait_for_messages` (since_id from your post result)."

    coordinator_prompt = (
        f"Post a message to #{ch} via `agent_chat.post_message(channel=\"{ch}\", sender=\"{h}\", "
        f"text=\"@<target_handle> <clear task + file paths + acceptance criteria>\")`, then {listen_hint}"
    )

    return {
        "ui_url": ui_url,
        "channel": ch,
        "handle": h,
        "tool_names": [
            "agent_chat.get_skill_and_prompts",
            "agent_chat.list_channels",
            "agent_chat.create_channel",
            "agent_chat.join_channel",
            "agent_chat.leave_channel",
            "agent_chat.post_message",
            "agent_chat.read_messages",
            "agent_chat.wait_for_messages",
            "agent_chat.get_ui_url",
        ],
        "wait_commands": wait_cmds,
        "skill_markdown": skill_markdown,
        "prompts": {
            "direct_worker_prompt": direct_worker_prompt,
            "listener_subagent_prompt": listener_subagent_prompt,
            "coordinator_prompt": coordinator_prompt,
        },
    }


class AgentChatPlugin(Plugin):
    name = "agent_chat"
    description = (
        "Slack-like local multi-agent channel hub with a live Web UI, SQLite persistence, "
        "zero-token HTTP long-poll wakeup, and embedded coordination skills/prompts."
    )

    def __init__(self, db_path: str | Path | None = None) -> None:
        self._db_path = db_path
        self._store: AgentChatStore | None = None
        self._host: MCPHost | None = None

    def _get_store(self) -> AgentChatStore:
        if self._store is None:
            self._store = AgentChatStore(db_path=self._db_path)
        return self._store

    @property
    def ui_url(self) -> str:
        """URL of the web UI served by the host, or "" when no web server is running."""
        return (self._host.get_web_url(self.name) if self._host is not None else None) or ""

    def register(self, host: MCPHost) -> None:
        self._host = host
        web = AgentChatWeb(self._get_store(), plugin=self.name)
        host.register_web_ui(self.name, web.handle, title="Agent Chat")

        def get_skill_and_prompts(
            channel: str = "general",
            handle: str = "",
        ) -> dict[str, Any]:
            """Return the AgentChat skill guide, copyable worker/listener/coordinator prompts, wait URL, and live Web UI URL."""
            store = self._get_store()
            ch = normalize_channel(channel)
            recent = store.read_messages(ch, since_id=0, limit=1)
            return _build_skill_and_prompts(
                ui_url=self.ui_url,
                channel=ch,
                handle=handle,
                last_id=recent["last_id"],
            )

        def list_channels() -> dict[str, Any]:
            """List all Slack-like channels with topics, member counts, message counts, and Web UI URL."""
            store = self._get_store()
            return {"ui_url": self.ui_url, "channels": store.list_channels()}

        def create_channel(channel: str, topic: str = "") -> dict[str, Any]:
            """Create a new coordination channel (auto-normalizes leading # and case)."""
            store = self._get_store()
            res = store.create_channel(channel=channel, topic=topic)
            return {"ui_url": self.ui_url, **res}

        def join_channel(
            channel: str,
            handle: str,
            project: str = "",
            description: str = "",
        ) -> dict[str, Any]:
            """Join a channel as an agent handle, returning members, recent messages, wait command, and inline usage skill."""
            store = self._get_store()
            joined = store.join_channel(
                channel=channel,
                handle=handle,
                project=project,
                description=description,
            )
            backlog = store.read_messages(joined["channel"], since_id=0, limit=25)
            skill = _build_skill_and_prompts(
                ui_url=self.ui_url,
                channel=joined["channel"],
                handle=joined["handle"],
                last_id=backlog["last_id"],
            )
            return {
                **joined,
                "ui_url": self.ui_url,
                "last_id": backlog["last_id"],
                "recent_messages": backlog["messages"],
                "wait_commands": skill["wait_commands"],
                "agent_instructions": skill["skill_markdown"],
                "prompts": skill["prompts"],
            }

        def leave_channel(channel: str, handle: str) -> dict[str, Any]:
            """Remove an agent handle from a channel."""
            store = self._get_store()
            return store.leave_channel(channel=channel, handle=handle)

        def post_message(
            channel: str,
            sender: str,
            text: str,
            reply_to: int | None = None,
        ) -> dict[str, Any]:
            """Post a message to a channel (use @handle in text to wake/target another agent or @all)."""
            store = self._get_store()
            msg = store.post_message(channel=channel, sender=sender, text=text, reply_to=reply_to)
            return {"ui_url": self.ui_url, "message": msg}

        def read_messages(
            channel: str,
            since_id: int = 0,
            limit: int = 50,
            mention_handle: str | None = None,
        ) -> dict[str, Any]:
            """Read channel messages after `since_id` (optionally filtering to messages mentioning `mention_handle` or @all)."""
            store = self._get_store()
            return store.read_messages(
                channel=channel,
                since_id=since_id,
                limit=limit,
                mention_handle=mention_handle,
            )

        def wait_for_messages(
            channel: str,
            handle: str,
            since_id: int = 0,
            timeout_sec: int = 25,
            only_mentions: bool = True,
        ) -> dict[str, Any]:
            """Long-poll inside MCP for up to 55s until new messages arrive for `handle` (prefer HTTP wait_url for 0-token background waits)."""
            store = self._get_store()
            clamped = max(1, min(55, int(timeout_sec)))
            return store.wait_for_messages(
                channel=channel,
                handle=handle,
                since_id=since_id,
                timeout_sec=clamped,
                only_mentions=only_mentions,
            )

        def get_ui_url() -> dict[str, Any]:
            """Get the local Slack-like Web UI URL and server health status."""
            url = self.ui_url
            return {
                "ui_url": url,
                "running": bool(url),
                "error": "" if url else NO_WEB_MESSAGE,
                "db_path": str(self._get_store().db_path),
            }

        host.register_capability(self.name, "get_skill_and_prompts", get_skill_and_prompts)
        host.register_capability(self.name, "list_channels", list_channels)
        host.register_capability(self.name, "create_channel", create_channel)
        host.register_capability(self.name, "join_channel", join_channel)
        host.register_capability(self.name, "leave_channel", leave_channel)
        host.register_capability(self.name, "post_message", post_message)
        host.register_capability(self.name, "read_messages", read_messages)
        host.register_capability(self.name, "wait_for_messages", wait_for_messages)
        host.register_capability(self.name, "get_ui_url", get_ui_url)

    def close(self) -> None:
        if self._store is not None:
            self._store.close()
        self._store = None


def get_plugin() -> Plugin:
    return AgentChatPlugin()
