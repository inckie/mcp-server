from __future__ import annotations

import json
import threading
import time
from urllib.request import Request, urlopen

import pytest

from mcp_host.host import MCPHost
from mcp_host.plugins.agent_chat.plugin import AgentChatPlugin
from mcp_host.stdio_server import StdioMCPServer


def _http_json(url: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = Request(url, data=data, headers=headers, method=method)
    with urlopen(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_agent_chat_plugin_registers_and_exposes_schemas(tmp_path) -> None:
    db_file = tmp_path / "chat.db"
    plugin = AgentChatPlugin(db_path=db_file, start_ui=False)
    host = MCPHost(version="0.1.0", settings_path=None)
    host.register_plugin(plugin)
    try:
        caps = set(host.list_capabilities("agent_chat"))
        assert caps == {
            "get_skill_and_prompts",
            "list_channels",
            "create_channel",
            "join_channel",
            "leave_channel",
            "post_message",
            "read_messages",
            "wait_for_messages",
            "get_ui_url",
        }

        server = StdioMCPServer(host)
        list_resp = server.process_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert list_resp is not None
        tools = {t["name"]: t for t in list_resp["result"]["tools"]}
        assert "agent_chat.join_channel" in tools
        schema = tools["agent_chat.join_channel"]["inputSchema"]
        assert schema["required"] == ["channel", "handle"]
        assert "project" in schema["properties"]
        assert "description" in schema["properties"]
    finally:
        host.remove_plugin("agent_chat")


def test_agent_chat_channel_flow_and_skills(tmp_path) -> None:
    db_file = tmp_path / "chat.db"
    plugin = AgentChatPlugin(db_path=db_file, start_ui=False)
    host = MCPHost(version="0.1.0", settings_path=None)
    host.register_plugin(plugin)
    try:
        created = host.invoke("agent_chat", "create_channel", channel="#Insulin-Sync", topic="SDK bridge")
        assert created["name"] == "insulin-sync"
        assert created["created"] is True

        joined = host.invoke(
            "agent_chat",
            "join_channel",
            channel="insulin-sync",
            handle="@AISuper",
            project="AISuper",
            description="Kotlin/Android host",
        )
        assert joined["channel"] == "insulin-sync"
        assert joined["handle"] == "aisuper"
        assert "agent_instructions" in joined
        assert "wait_commands" in joined and "wait_url" in joined["wait_commands"]
        assert "prompts" in joined and "listener_subagent_prompt" in joined["prompts"]

        posted = host.invoke(
            "agent_chat",
            "post_message",
            channel="insulin-sync",
            sender="med",
            text="@aisuper Please wire samsungHealth module @all",
        )
        msg = posted["message"]
        assert msg["sender"] == "med"
        assert msg["mentions"] == ["aisuper", "all"]

        read = host.invoke(
            "agent_chat",
            "read_messages",
            channel="insulin-sync",
            since_id=0,
            mention_handle="aisuper",
        )
        assert len(read["messages"]) == 1
        assert read["last_id"] == msg["id"]

        skill = host.invoke("agent_chat", "get_skill_and_prompts", channel="insulin-sync", handle="med")
        assert skill["handle"] == "med"
        assert "Agent Chat Coordination Skill" in skill["skill_markdown"]

        left = host.invoke("agent_chat", "leave_channel", channel="insulin-sync", handle="aisuper")
        assert left["removed"] is True
    finally:
        host.remove_plugin("agent_chat")


def test_agent_chat_validation_errors(tmp_path) -> None:
    plugin = AgentChatPlugin(db_path=tmp_path / "chat.db", start_ui=False)
    host = MCPHost(version="0.1.0", settings_path=None)
    host.register_plugin(plugin)
    try:
        with pytest.raises(ValueError, match="channel must be"):
            host.invoke("agent_chat", "create_channel", channel="bad channel!!")
        with pytest.raises(ValueError, match="handle must be"):
            host.invoke("agent_chat", "join_channel", channel="general", handle="bad@handle!")
        with pytest.raises(ValueError, match="text must be"):
            host.invoke("agent_chat", "post_message", channel="general", sender="med", text="   ")
    finally:
        host.remove_plugin("agent_chat")


def test_agent_chat_web_ui_and_long_poll_wakeup(tmp_path) -> None:
    plugin = AgentChatPlugin(db_path=tmp_path / "chat.db", web_port=0, start_ui=True)
    host = MCPHost(version="0.1.0", settings_path=None)
    host.register_plugin(plugin)
    try:
        ui_info = host.invoke("agent_chat", "get_ui_url")
        assert ui_info["running"] is True
        base = ui_info["ui_url"]

        # Verify Web UI HTML serves cleanly
        with urlopen(f"{base}/", timeout=5) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "AgentChat" in html
            assert "Copy Join Prompt" in html

        # Create channel and join via MCP, then trigger long-poll wakeup via HTTP POST
        host.invoke("agent_chat", "join_channel", channel="insulin-sync", handle="aisuper")

        wait_holder: dict = {}

        def _waiter() -> None:
            status, payload = _http_json(
                f"{base}/api/channels/insulin-sync/wait?handle=aisuper&since_id=0&timeout=10&only_mentions=1"
            )
            wait_holder["status"] = status
            wait_holder["payload"] = payload

        t = threading.Thread(target=_waiter, daemon=True)
        t.start()
        time.sleep(0.15)

        status_post, post_res = _http_json(
            f"{base}/api/channels/insulin-sync/messages",
            method="POST",
            body={"sender": "human", "text": "@aisuper implement AAR bridge"},
        )
        assert status_post == 200
        assert post_res["message"]["mentions"] == ["aisuper"]

        t.join(timeout=5.0)
        assert not t.is_alive()
        assert wait_holder["status"] == 200
        assert wait_holder["payload"]["timed_out"] is False
        assert len(wait_holder["payload"]["messages"]) == 1
        assert wait_holder["payload"]["messages"][0]["sender"] == "human"
    finally:
        host.remove_plugin("agent_chat")
