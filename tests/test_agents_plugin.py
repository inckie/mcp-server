from __future__ import annotations

import http.client
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import pytest

from mcp_host.host import MCPHost
from mcp_host.plugin_api import Plugin
from mcp_host.plugins.agents import agy_hook
from mcp_host.plugins.agents.backends import AntigravityBackend, ClaudeBackend
from mcp_host.plugins.agents.plugin import AgentsPlugin

# A stand-in ACP agent. Prompts are commands: hello | wait <s> | slow | hook <tool> <json> |
# fsread <path> | fswrite <path> | mcp; anything else is echoed.
FAKE_ACP = r'''
import json, os, sys, threading, time, urllib.request
out_lock = threading.Lock()
waiters = {}
cancel = threading.Event()
state = {"next": 1000, "new": {}}
CFG = [
    {"id": "model", "name": "Model", "category": "model", "type": "select", "currentValue": "default",
     "options": [{"value": "default", "name": "Default"}, {"value": "opus", "name": "Opus", "description": "big"}]},
    {"id": "thought_level", "name": "Thinking", "category": "thought_level", "type": "select", "currentValue": "medium",
     "options": [{"value": "low", "name": "Low"}, {"value": "medium", "name": "Medium"}, {"value": "high", "name": "High"}]},
    {"id": "mode", "name": "Mode", "category": "mode", "type": "select", "currentValue": "ask",
     "options": [{"value": "ask", "name": "Ask"}, {"value": "plan", "name": "Plan"}]},
]
def set_cfg(cid, value):
    for o in CFG:
        if o["id"] == cid:
            if value not in [v["value"] for v in o["options"]]:
                return False
            o["currentValue"] = value
            return True
    return False

def send(msg):
    with out_lock:
        sys.stdout.write(json.dumps(msg) + "\n"); sys.stdout.flush()

def call(method, params):
    state["next"] += 1
    rid = state["next"]; ev = threading.Event(); box = []
    waiters[rid] = (ev, box)
    send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
    ev.wait(30)
    return box[0] if box else {"error": {"message": "no answer"}}

def update(u):
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": "s1", "update": u}})

def chunk(text, kind="agent_message_chunk"):
    update({"sessionUpdate": kind, "content": {"type": "text", "text": text}})

def http_post(url, body, headers):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    return json.load(urllib.request.urlopen(req, timeout=30))

def run_prompt(rid, text):
    cancel.clear()
    cmd, _, arg = text.partition(" ")
    if cmd == "hello":
        chunk("thinking...", "agent_thought_chunk")
        update({"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "Reading notes", "kind": "read",
                "status": "in_progress", "locations": [{"path": "notes.txt"}], "rawInput": {"file_path": "notes.txt"}})
        chunk("he"); chunk("llo")
        update({"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed"})
        update({"sessionUpdate": "session_info_update", "title": "Greeting"})
        update({"sessionUpdate": "usage_update", "used": 12, "size": 1000})
        update({"sessionUpdate": "plan", "entries": [{"content": "say hi", "status": "completed", "priority": "high"}]})
    elif cmd == "wait":
        update({"sessionUpdate": "tool_call", "toolCallId": "w1", "title": "Sleeping", "kind": "other", "status": "in_progress"})
        cancel.wait(float(arg))
        update({"sessionUpdate": "tool_call_update", "toolCallId": "w1", "status": "completed"})
        chunk("woke")
    elif cmd == "slow":
        cancel.wait(30)
    elif cmd == "hook":
        tool, _, raw = arg.partition(" ")
        tool_input = json.loads(raw)
        opts = json.load(open(state["new"]["_meta"]["claudeCode"]["options"]["extraArgs"]["settings"]))
        hook = opts["hooks"]["PreToolUse"][0]["hooks"][0]
        body = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input, "cwd": os.getcwd()}
        res = http_post(hook["url"], body, {"X-Approval-Token": os.environ["MCP_HOST_APPROVAL_TOKEN"]})
        decision = res["hookSpecificOutput"]["permissionDecision"]
        perm = "-"
        if decision == "ask":
            r = call("session/request_permission", {"sessionId": "s1", "toolCall": {
                "toolCallId": "p1", "title": "Run " + tool, "kind": "read" if tool == "Read" else "edit",
                "rawInput": tool_input, "_meta": {"claudeCode": {"toolName": tool}}},
                "options": [{"optionId": "yes", "name": "Allow", "kind": "allow_once"},
                            {"optionId": "no", "name": "Reject", "kind": "reject_once"}]})
            perm = r["result"]["outcome"].get("optionId", r["result"]["outcome"]["outcome"])
        chunk("hook=%s perm=%s" % (decision, perm))
    elif cmd in ("fsread", "fswrite"):
        if cmd == "fsread":
            r = call("fs/read_text_file", {"sessionId": "s1", "path": arg})
            chunk("fs:" + (r["result"]["content"] if "result" in r else "ERR:" + r["error"]["message"]))
        else:
            r = call("fs/write_text_file", {"sessionId": "s1", "path": arg, "content": "written"})
            chunk("fs:ok" if "result" in r else "fs:ERR:" + r["error"]["message"])
    elif cmd == "cfgupdate":
        set_cfg("model", arg)
        update({"sessionUpdate": "config_option_update", "configOptions": CFG})
        chunk("cfg changed")
    elif cmd == "mcp":
        srv = state["new"]["mcpServers"][0]
        headers = {h["name"]: h["value"] for h in srv["headers"]}
        res = http_post(srv["url"], {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers)
        chunk(",".join(sorted(t["name"] for t in res["result"]["tools"])))
    else:
        chunk("echo:" + text)
    send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "cancelled" if cancel.is_set() else "end_turn"}})

for line in sys.stdin:
    msg = json.loads(line)
    if "method" in msg and "id" in msg:
        m = msg["method"]
        if m == "initialize":
            caps = {"loadSession": True} if os.environ.get("FAKE_ACP_LOAD") else {}
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": 1, "agentCapabilities": caps}})
        elif m == "session/load":
            state["new"] = msg["params"]
            with open(os.environ["FAKE_ACP_LOG"] + ".load", "a") as fh:
                fh.write(msg["params"]["sessionId"] + "\n")
            if os.environ.get("FAKE_ACP_LOAD_FAIL"):
                send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32602, "message": "no such session"}})
            else:
                chunk("REPLAYED")
                update({"sessionUpdate": "tool_call", "toolCallId": "old", "title": "Old tool", "kind": "read", "status": "completed"})
                send({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
        elif m == "session/new":
            state["new"] = msg["params"]
            with open(os.environ["FAKE_ACP_LOG"], "w") as fh:
                json.dump({"argv": sys.argv[1:], "params": msg["params"], "token": bool(os.environ.get("MCP_HOST_APPROVAL_TOKEN"))}, fh)
            with open(os.environ["FAKE_ACP_LOG"] + ".n", "a") as fh:
                fh.write("x")
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {"sessionId": "s1", "configOptions": CFG}})
        elif m == "session/set_config_option":
            p = msg["params"]
            with open(os.environ["FAKE_ACP_LOG"] + ".set", "a") as fh:
                fh.write(json.dumps([p["configId"], p["value"]]) + "\n")
            if set_cfg(p["configId"], p["value"]):
                send({"jsonrpc": "2.0", "id": msg["id"], "result": {"configOptions": CFG}})
            else:
                send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32602, "message": "bad option"}})
        elif m == "session/prompt":
            t = "".join(p.get("text", "") for p in msg["params"]["prompt"])
            threading.Thread(target=run_prompt, args=(msg["id"], t), daemon=True).start()
    elif msg.get("method") == "session/cancel":
        cancel.set()
    elif "id" in msg and msg["id"] in waiters:
        ev, box = waiters[msg["id"]]; box.append(msg); ev.set()
'''


class DemoPlugin(Plugin):
    name = "demo"
    description = "demo tools"
    skill_summary = "Demo tools for tests."
    skill = "Use demo_echo to echo."

    def register(self, host: MCPHost) -> None:
        def echo(text: str) -> str:
            """Echo the text back."""
            return text

        def secret() -> str:
            """Not for everyone."""
            return "s3cret"

        def health() -> dict:
            """Awkward capability name."""
            return {"ok": True}

        host.register_capability("demo", "echo", echo)
        host.register_capability("demo", "secret", secret)
        host.register_capability("demo", "sub/health", health)


def post(url: str, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
    req = Request(url, data=json.dumps(body or {}).encode(), method="POST",
                  headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def get(url: str) -> dict:
    with urlopen(url, timeout=10) as resp:
        return json.loads(resp.read())


def wait_for(cond, timeout: float = 10.0, what: str = "condition"):
    end = time.time() + timeout
    while time.time() < end:
        value = cond()
        if value:
            return value
        time.sleep(0.03)
    raise AssertionError(f"timed out waiting for {what}")


class Env:
    pass


@pytest.fixture
def env(tmp_path: Path, web_host, monkeypatch):
    fake = tmp_path / "fake_acp.py"
    fake.write_text(FAKE_ACP, encoding="utf-8")
    monkeypatch.setenv("FAKE_ACP_LOG", str(tmp_path / "session_new.json"))
    cmd = [sys.executable, str(fake)]
    e = Env()
    e.tmp = tmp_path
    e.work = tmp_path / "work"
    e.other = tmp_path / "other"
    e.work.mkdir()
    e.other.mkdir()
    (e.work / "a.txt").write_text("alpha", encoding="utf-8")
    (e.other / "b.txt").write_text("bravo", encoding="utf-8")
    e.config = tmp_path / "agents.json"
    e.plugin = AgentsPlugin(
        rules_path=tmp_path / "rules.json", approval_timeout=10, state_root=tmp_path / "state",
        config_path=e.config, options_path=e.tmp / "options.json", backends={"claude": ClaudeBackend(cmd), "antigravity": AntigravityBackend(cmd)},
    )
    e.host = MCPHost(version="0.1.0", settings_path=None)
    e.host.register_plugin(DemoPlugin())
    e.host.register_plugin(e.plugin)
    e.m = e.plugin.manager
    e.broker = e.plugin.broker
    with web_host(e.host) as server_url:
        e.server = server_url
        e.base = f"{server_url}/plugins/agents"
        yield e
    e.plugin.close()


def make(env: Env, backend: str = "claude", **kw):
    kw.setdefault("cwd", str(env.work))
    agent = env.m.create(backend, kw.pop("name", "bot"), **kw)
    wait_for(lambda: agent.status in ("idle", "error"), what="agent ready")
    assert agent.status == "idle", agent.error
    return agent


def idle(agent, timeout: float = 10.0):
    wait_for(lambda: agent.status == "idle", timeout, "agent idle")


def texts(agent, type_: str) -> list[str]:
    return [i["text"] for i in agent.transcript if i["type"] == type_]


BUILTIN = {"chat_list_channels", "chat_read", "chat_post", "chat_wait", "notify_creator", "pod_list", "board_read",
           "board_post_note", "board_post_data", "board_fetch", "board_update"}  # chat_join/leave need self_join


def host_names(tools) -> set:
    return {t["name"] for t in tools} - BUILTIN


def mcp(env: Env, agent, method: str, params: dict | None = None, token: str | None = None):
    token = token or env.m._runs[agent.id].token
    return post(f"{env.base}/mcp/{agent.id}", {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                headers={"Authorization": f"Bearer {token}"})


# ---- lifecycle and session wiring -----------------------------------------------------------

def test_create_reaches_idle_and_passes_session_params(env) -> None:
    agent = make(env, tools=["demo.*"], dirs=[{"path": str(env.other), "mode": "read"}])
    assert agent.session_id == "s1" and agent.status_line == ""
    log = json.loads((env.tmp / "session_new.json").read_text())
    assert log["token"] is True
    params = log["params"]
    assert params["cwd"] == str(env.work)
    server = params["mcpServers"][0]
    assert server["type"] == "http" and server["name"] == "host"
    assert server["url"] == f"{env.base}/mcp/{agent.id}"
    assert server["headers"] == [{"name": "Authorization", "value": f"Bearer {env.m._runs[agent.id].token}"}]
    opts = params["_meta"]["claudeCode"]["options"]
    assert opts["additionalDirectories"] == [str(env.other)]
    settings = json.loads(Path(opts["extraArgs"]["settings"]).read_text())
    assert settings["hooks"]["PreToolUse"][0]["hooks"][0]["url"] == f"{env.base}/hook/{agent.id}"


def test_antigravity_command_and_hooks_file(env) -> None:
    agent = make(env, "antigravity", dirs=[{"path": str(env.other), "mode": "rw"}])
    argv = json.loads((env.tmp / "session_new.json").read_text())["argv"]
    assert argv[:1] == ["acp"] and "--gemini-dir" in argv and "--app-data-dir" in argv
    assert argv[argv.index("--add-dir") + 1] == str(env.other)
    hooks = json.loads((env.tmp / "state" / agent.id / "gemini" / "config" / "hooks.json").read_text())
    command = hooks["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert "agy_hook.py" in command and f"/hook/{agent.id}" in command and "\\" not in command
    assert (env.tmp / "state" / agent.id / "hook_token.txt").read_text() == env.m._runs[agent.id].token


def test_chat_builds_merged_transcript(env) -> None:
    agent = make(env)
    env.m.send_message(agent.id, "hello")
    wait_for(lambda: texts(agent, "agent") == ["hello"] and agent.status == "idle", what="reply")
    assert [i["type"] for i in agent.transcript] == ["user", "thought", "tool", "agent", "plan"]
    tool = next(i for i in agent.transcript if i["type"] == "tool")["tool"]
    assert tool["status"] == "completed" and tool["title"] == "Reading notes" and tool["kind"] == "read"
    assert tool["locations"] == [{"path": "notes.txt"}] and tool["input"] == {"file_path": "notes.txt"}
    assert agent.title == "Greeting" and agent.usage == {"used": 12, "size": 1000}
    assert agent.task == "hello" and agent.status_line == "hello"
    plan = agent.transcript[-1]
    assert plan["entries"] == [{"content": "say hi", "status": "completed", "priority": "high"}]
    detail = get(f"{env.base}/api/agents/{agent.id}?transcript=2")
    assert len(detail["transcript"]) == 2 and detail["id"] == agent.id


def test_status_transitions_and_queue(env) -> None:
    agent = make(env)
    env.m.send_message(agent.id, "wait 0.6")
    assert agent.status == "working"
    wait_for(lambda: agent.status_line == "Sleeping", what="tool title in status line")
    assert env.m.send_message(agent.id, "hello") == {"queued": True}
    assert agent.queue == ["hello"]
    assert get(f"{env.base}/api/state")["agents"][0]["queue"] == ["hello"]
    wait_for(lambda: texts(agent, "agent") == ["woke", "hello"] and agent.status == "idle", what="queue drained")
    assert agent.queue == [] and texts(agent, "user") == ["wait 0.6", "hello"]


def test_cancel_turn_and_stop_and_restart(env) -> None:
    agent = make(env)
    env.m.send_message(agent.id, "slow")
    env.m.send_message(agent.id, "hello")  # queued, dropped by cancel
    env.m.cancel_turn(agent.id)
    idle(agent)
    assert agent.queue == [] and "Turn cancelled." in texts(agent, "system")
    assert texts(agent, "user") == ["slow"]

    token = env.m._runs[agent.id].token
    env.m.stop(agent.id)
    assert agent.status == "stopped" and agent.status_line == "Stopped"
    assert mcp(env, agent, "tools/list", token=token)[0] == 401  # token died with the process
    with pytest.raises(ValueError, match="start it first"):
        env.m.send_message(agent.id, "hello")

    env.m.start(agent.id)
    wait_for(lambda: agent.status == "idle", what="restart")
    env.m.send_message(agent.id, "hello")
    wait_for(lambda: texts(agent, "agent")[-1:] == ["hello"] and agent.status == "idle", what="reply after restart")


def test_process_crash_marks_error(env) -> None:
    agent = make(env)
    env.m._runs[agent.id].client._proc.kill()
    wait_for(lambda: agent.status == "error", what="error status")
    assert "exited" in agent.error and agent.status_line.startswith("Error")


def test_missing_backend_command_is_an_error_not_a_crash(env) -> None:
    class Missing(ClaudeBackend):
        def base_command(self):
            raise FileNotFoundError("install it")

    env.m.backends["claude"] = Missing()
    agent = env.m.create("claude", "x", str(env.work))
    wait_for(lambda: agent.status == "error", what="error")
    assert "install it" in agent.error


# ---- gate 1: hook + approvals -----------------------------------------------------------------

def test_approval_via_api_decide_unblocks_agent(env) -> None:
    agent = make(env)
    target = json.dumps({"file_path": str(env.work / "a.txt")})
    env.m.send_message(agent.id, f"hook Write {target}")
    pending = wait_for(env.broker.list_pending, what="pending approval")
    p = pending[0]
    assert p["agent_id"] == agent.id and p["agent_name"] == "bot" and p["tool_name"] == "Write"
    assert p["kind"] == "edit" and p["title"] == "Run Write"
    wait_for(lambda: agent.status == "waiting_approval", what="waiting_approval")
    assert agent.status_line == "Waiting for approval: Run Write" and agent.pending_count == 1
    state = get(f"{env.base}/api/state")
    assert state["pending"][0]["id"] == p["id"] and state["agents"][0]["pending_count"] == 1
    status, _ = post(f"{env.base}/api/decide", {"id": p["id"], "decision": "allow", "remember": "none"})
    assert status == 200
    wait_for(lambda: agent.status == "idle", what="idle after approval")
    assert texts(agent, "agent") == ["hook=ask perm=yes"]
    assert agent.pending_count == 0


def test_always_allow_remember_agent_skips_next_ask(env) -> None:
    agent = make(env)
    target = json.dumps({"file_path": str(env.work / "a.txt")})
    env.m.send_message(agent.id, f"hook Write {target}")
    p = wait_for(env.broker.list_pending, what="pending")[0]
    post(f"{env.base}/api/decide", {"id": p["id"], "decision": "allow", "remember": "agent", "pattern": "*"})
    idle(agent)
    state = get(f"{env.base}/api/state")
    assert [(r["tool"], r["agent_id"]) for r in state["rules"]] == [("Write", agent.id)]
    env.m.send_message(agent.id, f"hook Write {target}")
    idle(agent)
    assert texts(agent, "agent")[-1] == "hook=allow perm=-"


def test_read_inside_granted_dir_is_allowed_without_asking(env) -> None:
    agent = make(env)
    env.m.send_message(agent.id, "hook Read " + json.dumps({"file_path": str(env.work / "a.txt")}))
    idle(agent)
    assert texts(agent, "agent") == ["hook=allow perm=-"]
    assert env.broker.list_pending() == []


def test_path_outside_granted_dirs_is_denied_without_asking(env) -> None:
    agent = make(env)
    target = json.dumps({"file_path": str(env.other / "b.txt")})
    env.m.send_message(agent.id, f"hook Read {target}")
    idle(agent)
    assert texts(agent, "agent") == ["hook=deny perm=-"]
    assert env.broker.list_pending() == []
    assert "outside the folders" in env.broker.history()[0]["reason"]


def test_read_dir_allows_reads_but_denies_writes(env) -> None:
    agent = make(env, approval_mode="allow_reads", dirs=[{"path": str(env.other), "mode": "read"}])
    env.m.send_message(agent.id, "hook Read " + json.dumps({"file_path": str(env.other / "b.txt")}))
    idle(agent)
    env.m.send_message(agent.id, "hook Write " + json.dumps({"file_path": str(env.other / "b.txt")}))
    idle(agent)
    assert texts(agent, "agent") == ["hook=allow perm=-", "hook=deny perm=-"]
    # access changes apply at once
    env.m.set_access(agent.id, dirs=[{"path": str(env.other), "mode": "rw"}], approval_mode="allow_all")
    env.m.send_message(agent.id, "hook Write " + json.dumps({"file_path": str(env.other / "b.txt")}))
    idle(agent)
    assert texts(agent, "agent")[-1] == "hook=allow perm=-"


def test_deny_with_note_is_sent_to_agent_as_next_message(env) -> None:
    agent = make(env)
    env.m.send_message(agent.id, "hook Write " + json.dumps({"file_path": str(env.work / "a.txt")}))
    p = wait_for(env.broker.list_pending, what="pending")[0]
    post(f"{env.base}/api/decide", {"id": p["id"], "decision": "deny", "remember": "none", "note": "read b.txt instead"})
    wait_for(lambda: len(texts(agent, "user")) == 2 and agent.status == "idle", what="note delivered")
    assert texts(agent, "agent")[0] == "hook=ask perm=no"
    assert "read b.txt instead" in texts(agent, "user")[1]


def test_hook_endpoint_auth_and_origin_exemption(env) -> None:
    agent = make(env)
    status, body = post(f"{env.base}/hook/{agent.id}", {"tool_name": "Read", "tool_input": {}},
                        headers={"Origin": "https://evil.example", "X-Approval-Token": "wrong"})
    assert status == 403 and "token" in body["error"]
    token = env.m._runs[agent.id].token
    status, body = post(f"{env.base}/hook/{agent.id}", {"tool_name": "Bash", "tool_input": {"command": "ls"}},
                        headers={"Origin": "https://evil.example", "X-Approval-Token": token})
    assert status == 200 and body["hookSpecificOutput"]["permissionDecision"] == "ask"
    status, _ = post(f"{env.base}/api/agents/{agent.id}/stop", {}, headers={"Origin": "https://evil.example"})
    assert status == 403


def test_host_tool_calls_follow_grants_in_hook(env) -> None:
    agent = make(env, tools=["demo.echo"])
    token = env.m._runs[agent.id].token

    def hook(name: str) -> str:
        _, body = post(f"{env.base}/hook/{agent.id}", {"tool_name": name, "tool_input": {}},
                       headers={"X-Approval-Token": token})
        return body["hookSpecificOutput"]["permissionDecision"]

    assert hook("mcp__host__demo_echo") == "allow"
    assert hook("mcp__host__demo_secret") == "deny"
    assert hook("mcp__other__thing") == "ask"


def test_acp_fs_handlers_apply_policy(env) -> None:
    agent = make(env, dirs=[{"path": str(env.other), "mode": "read"}])
    for command in (f"fsread {env.work / 'a.txt'}", f"fsread {env.other / 'b.txt'}", f"fsread {env.tmp / 'nope.txt'}",
                    f"fswrite {env.work / 'new' / 'c.txt'}", f"fswrite {env.other / 'c.txt'}"):
        env.m.send_message(agent.id, command)
        idle(agent)
    out = texts(agent, "agent")
    assert out[:2] == ["fs:alpha", "fs:bravo"]
    assert out[2].startswith("fs:ERR:") and "outside" in out[2]
    assert out[3] == "fs:ok" and (env.work / "new" / "c.txt").read_text() == "written"
    assert out[4].startswith("fs:ERR:") and "read-only" in out[4] and not (env.other / "c.txt").exists()


# ---- gate 2: per-agent MCP endpoint ------------------------------------------------------------------

def test_mcp_endpoint_lists_only_granted_tools(env) -> None:
    agent = make(env, tools=["demo.echo", "demo.sub/*"])
    status, body = mcp(env, agent, "tools/list")
    assert status == 200
    tools = {t["name"]: t for t in body["result"]["tools"]}
    assert set(tools) == BUILTIN | {"demo_echo", "demo_sub_health"}
    assert tools["demo_echo"]["inputSchema"]["required"] == ["text"] and tools["demo_echo"]["description"] == "Echo the text back."

    _, ok = mcp(env, agent, "tools/call", {"name": "demo_echo", "arguments": {"text": "hi"}})
    assert ok["result"]["content"] == [{"type": "text", "text": "hi"}]
    _, denied = mcp(env, agent, "tools/call", {"name": "demo_secret", "arguments": {}})
    assert "not granted" in denied["error"]["message"]
    _, unknown = mcp(env, agent, "tools/call", {"name": "nope", "arguments": {}})
    assert "error" in unknown
    assert mcp(env, agent, "initialize", {"protocolVersion": "2025-03-26"})[1]["result"]["capabilities"]["tools"]["listChanged"]

    # the agent process itself reaches it with the bearer token it was given in session/new
    env.m.send_message(agent.id, "mcp")
    idle(agent)
    assert texts(agent, "agent") == [",".join(sorted(BUILTIN | {"demo_echo", "demo_sub_health"}))]


def test_mcp_endpoint_auth(env) -> None:
    agent = make(env)
    assert mcp(env, agent, "tools/list", token="wrong")[0] == 401
    status, _ = post(f"{env.base}/mcp/{agent.id}", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert status == 401
    status, _ = post(f"{env.base}/mcp/unknown", {"jsonrpc": "2.0", "id": 1, "method": "ping"},
                     headers={"Authorization": "Bearer x"})
    assert status == 401


def test_agents_own_tools_are_never_granted(env) -> None:
    agent = make(env, tools=["*"])
    names = [t["name"] for t in mcp(env, agent, "tools/list")[1]["result"]["tools"]]
    assert "demo_echo" in names and not any(n.startswith("agents_") for n in names)
    assert mcp(env, agent, "tools/call", {"name": "agents_list_agents", "arguments": {}})[1]["error"]


def test_grant_changes_apply_immediately_and_notify(env) -> None:
    agent = make(env, tools=["demo.echo"])
    parsed = urlparse(env.server)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
    conn.request("GET", f"/plugins/agents/mcp/{agent.id}",
                 headers={"Authorization": f"Bearer {env.m._runs[agent.id].token}", "Accept": "text/event-stream"})
    resp = conn.getresponse()
    assert resp.status == 200 and resp.getheader("Content-Type") == "text/event-stream"
    assert resp.readline().startswith(b": connected")

    status, body = post(f"{env.base}/api/agents/{agent.id}/access", {"tools": ["demo.secret"]})
    assert status == 200 and body["access"]["tools"] == ["demo.secret"]
    seen = b""
    while b"list_changed" not in seen:
        seen += resp.readline()
    names = host_names(mcp(env, agent, "tools/list")[1]["result"]["tools"])
    assert names == {"demo_secret"}
    assert "not granted" in mcp(env, agent, "tools/call", {"name": "demo_echo", "arguments": {"text": "x"}})[1]["error"]["message"]

    env.host.disable_capability("demo", "secret")  # a host-side change also reaches the agent
    while seen.count(b"list_changed") < 2:
        seen += resp.readline()
    assert host_names(mcp(env, agent, "tools/list")[1]["result"]["tools"]) == set()
    conn.close()


# ---- skills -----------------------------------------------------------------------------------------

def test_endpoint_instructions_follow_grants_and_builtin_flag(env) -> None:
    agent = make(env, tools=["demo.echo"])
    result = mcp(env, agent, "initialize", {})[1]["result"]
    text = result["instructions"]
    assert "`<plugin>_<capability>`" in text and "## agents\n" in text and "## demo\nUse demo_echo" in text
    assert result["capabilities"]["prompts"] == {} and result["capabilities"]["resources"] == {}

    no_tools = make(env, name="plain")
    text = mcp(env, no_tools, "initialize", {})[1]["result"]["instructions"]
    assert "## agents\n" in text and "## demo" not in text

    env.m.set_access(no_tools.id, builtin=False)
    assert "instructions" not in mcp(env, no_tools, "initialize", {})[1]["result"]
    env.m.set_access(agent.id, tools=["demo.echo"], builtin=False)
    text = mcp(env, agent, "initialize", {})[1]["result"]["instructions"]
    assert "## demo" in text and "## agents" not in text


def test_endpoint_prompts_and_resources(env) -> None:
    agent = make(env, tools=["demo.*"])
    names = [p["name"] for p in mcp(env, agent, "prompts/list")[1]["result"]["prompts"]]
    assert names == ["skill_agents", "skill_demo"]
    got = mcp(env, agent, "prompts/get", {"name": "skill_demo"})[1]["result"]
    assert got["messages"][0]["role"] == "user" and got["messages"][0]["content"]["text"] == "Use demo_echo to echo."
    assert "error" in mcp(env, agent, "prompts/get", {"name": "skill_nope"})[1]
    uris = [r["uri"] for r in mcp(env, agent, "resources/list")[1]["result"]["resources"]]
    assert uris == ["skill://agents", "skill://demo"]
    read = mcp(env, agent, "resources/read", {"uri": "skill://demo"})[1]["result"]["contents"][0]
    assert read["mimeType"] == "text/markdown" and read["text"] == "Use demo_echo to echo."
    assert "error" in mcp(env, agent, "resources/read", {"uri": "skill://nope"})[1]


def test_antigravity_skill_files_written_and_refreshed(env) -> None:
    agent = make(env, "antigravity", tools=["demo.echo"])
    root = env.tmp / "state" / agent.id / "gemini" / "config" / "skills"
    assert sorted(p.name for p in root.iterdir()) == ["mcp-host-agents", "mcp-host-demo"]
    md = (root / "mcp-host-demo" / "SKILL.md").read_text(encoding="utf-8")
    assert md.startswith('---\nname: mcp-host-demo\ndescription: "Demo tools for tests."\n---\n') and "Use demo_echo to echo." in md
    assert "notify_creator" in (root / "mcp-host-agents" / "SKILL.md").read_text(encoding="utf-8")

    env.m.set_access(agent.id, tools=[])  # next session sees the new set
    assert sorted(p.name for p in root.iterdir()) == ["mcp-host-agents"]
    env.m.set_access(agent.id, builtin=False)
    assert list(root.iterdir()) == []


# ---- agy hook script ---------------------------------------------------------------------------------------

def _run_agy_hook_inprocess(url: str, token_file: Path, payload: dict, monkeypatch) -> dict:
    import io

    out = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode())))
    monkeypatch.setattr(sys, "stdout", out)
    assert agy_hook.main(["agy_hook.py", url, str(token_file)]) == 0
    return json.loads(out.getvalue())


def _run_agy_hook(url: str, token_file: Path, payload: dict) -> dict:
    proc = subprocess.run([sys.executable, str(Path(agy_hook.__file__)), url, str(token_file)],
                          input=json.dumps(payload), capture_output=True, text=True, timeout=20)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_agy_hook_script_end_to_end(env, monkeypatch) -> None:
    agent = make(env, "antigravity", approval_mode="allow_reads")
    token_file = env.tmp / "state" / agent.id / "hook_token.txt"
    url = f"{env.base}/hook/{agent.id}"

    def call(name: str, args: dict) -> dict:
        return _run_agy_hook_inprocess(url, token_file, {"toolCall": {"name": name, "args": args, "id": "1"},
                                                         "cwd": str(env.work), "hookEventName": "PreToolUse"}, monkeypatch)

    # once as a real subprocess, exactly how agy runs it
    real = _run_agy_hook(url, token_file, {"toolCall": {"name": "read_file", "args": {"Path": str(env.work / "a.txt")}},
                                           "cwd": str(env.work)})
    assert real["decision"] == "allow"
    outside = call("read_file", {"Path": str(env.other / "b.txt")})
    assert outside["decision"] == "deny" and "outside" in outside["reason"]
    assert call("write_file", {"Path": "rel.txt", "Content": "x"})["decision"] == "force_ask"  # in cwd: needs approval
    assert call("run_command", {"CommandLine": "ls"})["decision"] == "force_ask"
    assert call("read_file", {"Path": "a.txt"})["decision"] == "allow"  # relative to the agent's folder

    bad = env.tmp / "bad_token.txt"
    bad.write_text("wrong")
    denied = _run_agy_hook_inprocess(url, bad, {"toolCall": {"name": "read_file", "args": {}}}, monkeypatch)
    assert denied["decision"] == "deny" and "hook failed" in denied["reason"]
    gone = _run_agy_hook_inprocess("http://127.0.0.1:1/hook/x", token_file, {"toolCall": {"name": "read_file", "args": {}}}, monkeypatch)
    assert gone["decision"] == "deny"


# ---- persistence ----------------------------------------------------------------------------------------------

def test_configs_persist_and_reload_stopped(env) -> None:
    agent = make(env, tools=["demo.*"], dirs=[{"path": str(env.other), "mode": "rw"}], approval_mode="allow_reads", model="m1")
    env.m.set_access(agent.id, tools=["demo.echo"])
    env.m.send_message(agent.id, "hello")
    wait_for(lambda: agent.title == "Greeting" and agent.status == "idle", what="title")
    saved = json.loads(env.config.read_text())["agents"]
    assert saved[0]["access"]["tools"] == ["demo.echo"] and saved[0]["model"] == "m1" and saved[0]["config"] == {"model": "m1"} and saved[0]["title"] == "Greeting"
    assert "transcript" not in saved[0] and env.m._runs[agent.id].token not in json.dumps(saved)

    reloaded = AgentsPlugin(rules_path=env.tmp / "r2.json", state_root=env.tmp / "state", config_path=env.config,
                             options_path=env.tmp / "options.json")
    (again,) = reloaded.manager.summaries()
    assert again["id"] == agent.id and again["status"] == "stopped" and again["name"] == "bot"
    assert again["access"] == {"tools": ["demo.echo"], "dirs": [{"path": str(env.other), "mode": "rw"}], "approval_mode": "allow_reads",
                              "builtin": True, "self_join": False, "tool_modes": {}, "spawn": False}
    reloaded.close()


def test_delete_removes_agent_state_and_config(env) -> None:
    agent = make(env)
    state_dir = env.tmp / "state" / agent.id
    assert state_dir.exists()
    status, body = post(f"{env.base}/api/agents/{agent.id}/delete", {})
    assert status == 200 and body["deleted"]
    assert not state_dir.exists() and json.loads(env.config.read_text())["agents"] == []
    assert get(f"{env.base}/api/state")["agents"] == []
    assert post(f"{env.base}/api/agents/{agent.id}/stop", {})[0] == 404


# ---- web API --------------------------------------------------------------------------------------------------------

def test_web_state_create_and_rules(env) -> None:
    with urlopen(env.base + "/", timeout=5) as resp:
        assert b"<html" in resp.read()
    state = get(f"{env.base}/api/state")
    assert state["agents"] == [] and state["pending"] == [] and state["rules"] == []
    assert {b["id"] for b in state["backends"]} == {"claude", "antigravity"} and state["backends"][0]["available"]
    names = {t["name"] for t in state["host_tools"]}
    assert {"demo.echo", "demo.secret", "demo.sub/health"} <= names and not any(n.startswith("agents.") for n in names)

    status, created = post(f"{env.base}/api/agents", {
        "backend": "claude", "name": "web", "cwd": str(env.work), "model": "", "prompt": "hello",
        "tools": ["demo.*"], "dirs": [], "approval_mode": "ask"})
    assert status == 200 and created["id"] and created["name"] == "web" and created["cwd"] == str(env.work)
    agent = env.m.get(created["id"])
    wait_for(lambda: texts(agent, "agent") == ["hello"] and agent.status == "idle", what="initial prompt")
    assert post(f"{env.base}/api/agents", {"backend": "nope"})[0] == 400

    status, rule = post(f"{env.base}/api/rules", {"tool": "Bash", "pattern": "git *", "decision": "allow", "agent_id": agent.id})
    assert status == 200 and rule["agent_id"] == agent.id
    post(f"{env.base}/api/rules", {"tool": "Bash", "pattern": "ls", "decision": "deny"})
    rules = get(f"{env.base}/api/state")["rules"]
    assert {(r["pattern"], r["agent_id"]) for r in rules} == {("git *", agent.id), ("ls", "")}
    post(f"{env.base}/api/rules/delete", {"id": rule["id"]})
    assert len(get(f"{env.base}/api/state")["rules"]) == 1

    # partial access updates, also while stopped
    post(f"{env.base}/api/agents/{agent.id}/stop", {})
    status, body = post(f"{env.base}/api/agents/{agent.id}/access", {"approval_mode": "deny_all"})
    assert status == 200 and body["status"] == "stopped" and body["access"]["tools"] == ["demo.*"]
    assert body["access"]["approval_mode"] == "deny_all"
    assert post(f"{env.base}/api/agents/{agent.id}/access", {"approval_mode": "bogus"})[0] == 400


def test_state_long_poll_wakes_on_change(env) -> None:
    version = get(f"{env.base}/api/state")["version"]
    result: list[dict] = []
    t = threading.Thread(target=lambda: result.append(get(f"{env.base}/api/state?since={version}&wait=10")))
    t.start()
    time.sleep(0.2)
    make(env)
    t.join(5)
    assert result and result[0]["version"] > version and len(result[0]["agents"]) == 1


def test_event_stream_snapshot_and_live_items(env) -> None:
    agent = make(env)
    parsed = urlparse(env.server)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
    conn.request("GET", "/plugins/agents/api/events")
    resp = conn.getresponse()
    assert resp.status == 200

    def next_event() -> dict:
        while True:
            line = resp.readline()
            if line.startswith(b"data: "):
                return json.loads(line[6:])

    first = next_event()
    assert first["type"] == "agent" and first["agent"]["id"] == agent.id and first["agent"]["access"]["approval_mode"] == "ask"
    env.m.send_message(agent.id, "hello")
    seen = []
    while not any(e["type"] == "transcript" and e["item"]["type"] == "agent" and e["item"]["text"] == "hello" for e in seen):
        seen.append(next_event())
    assert {e["agent_id"] for e in seen if e["type"] == "transcript"} == {agent.id}
    assert any(e["type"] == "agent" and e["agent"]["status"] == "working" for e in seen)
    conn.close()


# ---- plugin tools ----------------------------------------------------------------------------------------------------

def test_plugin_tools(env) -> None:
    host = env.host
    assert set(host.list_capabilities("agents")) == {
        "list_backends", "create_agent", "list_agents", "get_agent", "send_message", "cancel_turn",
        "stop_agent", "start_agent", "delete_agent", "set_agent_access", "set_agent_option", "list_backend_options",
        "get_ui_url",
        "wait_for_events", "list_notifications", "mark_notifications_read", "chat_list_channels", "chat_create_channel",
        "chat_read", "chat_post", "chat_wait", "chat_join", "chat_leave", "add_agent_to_channel",
        "remove_agent_from_channel", "pod_create", "board_list", "board_post", "board_fetch", "board_update",
    }
    assert [b["id"] for b in host.invoke("agents", "list_backends")] == ["claude", "antigravity"]
    assert host.invoke("agents", "get_ui_url")["url"] == env.base + "/"

    created = host.invoke("agents", "create_agent", backend="claude", name="t", cwd=str(env.work), tools=["demo.echo"])
    assert created["status"] == "idle"
    aid = created["id"]
    reply = host.invoke("agents", "send_message", agent_id=aid, text="hello", wait_seconds=10)
    assert reply["status"] == "idle" and reply["reply"] == "hello" and reply["queued"] is False
    assert [i["type"] for i in reply["new_items"]][0] == "user"

    host.invoke("agents", "send_message", agent_id=aid, text="wait 5", wait_seconds=0)
    wait_for(lambda: host.invoke("agents", "get_agent", agent_id=aid)["status_line"] == "Sleeping", what="busy")
    queued = host.invoke("agents", "send_message", agent_id=aid, text="hello", wait_seconds=0)
    assert queued["queued"] is True and queued["new_items"] == []
    assert host.invoke("agents", "cancel_turn", agent_id=aid)["id"] == aid
    assert host.invoke("agents", "get_agent", agent_id=aid, wait_seconds=10)["status"] == "idle"

    updated = host.invoke("agents", "set_agent_access", agent_id=aid, dirs=[{"path": str(env.other), "mode": "read"}])
    assert updated["access"]["tools"] == ["demo.echo"] and updated["access"]["dirs"][0]["mode"] == "read"
    assert host.invoke("agents", "stop_agent", agent_id=aid)["status"] == "stopped"
    host.invoke("agents", "start_agent", agent_id=aid)
    assert host.invoke("agents", "get_agent", agent_id=aid, wait_seconds=10)["status"] == "idle"
    assert [a["id"] for a in host.invoke("agents", "list_agents")] == [aid]
    host.invoke("agents", "delete_agent", agent_id=aid)
    assert host.invoke("agents", "list_agents") == []
    with pytest.raises(KeyError):
        host.invoke("agents", "get_agent", agent_id=aid)
    with pytest.raises(ValueError, match="Unknown backend"):
        host.invoke("agents", "create_agent", backend="gpt", name="x", cwd=str(env.work))


# ---- session options (model, thinking level) ---------------------------------------------------------------

def _set_log(env) -> list:
    path = Path(str(env.tmp / "session_new.json") + ".set")
    return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []


def _spawns(env) -> int:
    path = Path(str(env.tmp / "session_new.json") + ".n")
    return len(path.read_text()) if path.exists() else 0


def test_backend_options_probe_filters_caches_and_persists(env) -> None:
    assert _spawns(env) == 0  # nothing probed at startup
    res = get(f"{env.base}/api/backends/claude/options")
    assert res["backend"] == "claude" and res["error"] == "" and res["probed_at"] > 0
    assert [o["id"] for o in res["config_options"]] == ["model", "thought_level"]  # mode is not offered up front
    assert res["config_options"][0]["options"][1] == {"value": "opus", "name": "Opus", "description": "big"}
    assert res["config_options"][0]["currentValue"] == "default"
    assert _spawns(env) == 1
    assert get(f"{env.base}/api/backends/claude/options")["probed_at"] == res["probed_at"] and _spawns(env) == 1
    assert json.loads((env.tmp / "options.json").read_text())["claude"]["config_options"][0]["id"] == "model"

    status, again = post(f"{env.base}/api/backends/claude/options/refresh")
    assert status == 200 and _spawns(env) == 2 and again["probed_at"] >= res["probed_at"]
    assert get(f"{env.base}/api/backends/antigravity/options")["config_options"] and _spawns(env) == 3
    with pytest.raises(HTTPError) as err:
        get(f"{env.base}/api/backends/gpt/options")
    assert err.value.code == 404

    # a restarted host reads the cache and does not probe again
    reloaded = AgentsPlugin(rules_path=env.tmp / "r2.json", state_root=env.tmp / "state", config_path=env.config,
                            options_path=env.tmp / "options.json", backends={"claude": ClaudeBackend([sys.executable, "-c", "raise SystemExit(1)"])})
    assert reloaded.manager.backend_options("claude")["config_options"][0]["id"] == "model"
    reloaded.close()


def test_backend_probe_failure_is_reported(env) -> None:
    broken = AgentsPlugin(rules_path=env.tmp / "r3.json", state_root=env.tmp / "s3", config_path=env.tmp / "a3.json",
                          options_path=env.tmp / "no-options.json", backends={"claude": ClaudeBackend([sys.executable, "-c", "raise SystemExit(1)"])})
    res = broken.manager.backend_options("claude")
    assert res["config_options"] == [] and res["error"]
    broken.close()


def test_real_session_new_refreshes_options_cache(env) -> None:
    make(env)
    assert _spawns(env) == 1
    cached = json.loads((env.tmp / "options.json").read_text())["claude"]
    assert [o["id"] for o in cached["config_options"]] == ["model", "thought_level"]
    assert env.m.backend_options("claude")["config_options"] and _spawns(env) == 1  # served from cache, no probe


def test_config_applied_at_start_and_exposed(env) -> None:
    agent = make(env, config={"thought_level": "high"}, model="opus")
    assert agent.config == {"thought_level": "high", "model": "opus"} and agent.model == "opus"
    assert sorted(_set_log(env)) == [["model", "opus"], ["thought_level", "high"]]
    summary = env.m.summary(agent.id)
    cur = {o["id"]: o["currentValue"] for o in summary["config_options"]}
    assert cur == {"model": "opus", "thought_level": "high"} and summary["model"] == "opus"
    assert json.loads((env.tmp / "session_new.json").read_text())["params"].get("_meta", {}).get("claudeCode", {}).get("options", {}).get("model") is None
    # values equal to the current one are not re-sent; a rejected value is reported but does not fail the agent
    other = make(env, name="b", config={"thought_level": "medium", "model": "nope"})
    assert other.status == "idle" and any("Could not set model" in t for t in texts(other, "system"))


def test_live_config_change_via_api_tool_and_update_notification(env) -> None:
    agent = make(env)
    status, body = post(f"{env.base}/api/agents/{agent.id}/config", {"configId": "model", "value": "opus"})
    assert status == 200 and body["config"] == {"model": "opus"} and body["model"] == "opus"
    assert ["model", "opus"] in _set_log(env)
    assert {o["id"]: o["currentValue"] for o in body["config_options"]}["model"] == "opus"
    assert json.loads(env.config.read_text())["agents"][0]["config"] == {"model": "opus"}

    out = env.host.invoke("agents", "set_agent_option", agent_id=agent.id, config_id="thought_level", value="low")
    assert out["config"]["thought_level"] == "low"
    status, err = post(f"{env.base}/api/agents/{agent.id}/config", {"configId": "model", "value": "bogus"})
    assert status == 400 and agent.config["model"] == "opus"

    env.m.send_message(agent.id, "cfgupdate default")
    wait_for(lambda: {o["id"]: o["currentValue"] for o in agent.config_options}["model"] == "default", what="config_option_update")
    idle(agent)

    env.m.stop(agent.id)
    assert post(f"{env.base}/api/agents/{agent.id}/config", {"configId": "model", "value": "opus"})[0] == 200
    assert agent.config["model"] == "opus" and agent.status == "stopped"
    env.m.start(agent.id)
    idle(agent)
    assert {o["id"]: o["currentValue"] for o in agent.config_options}["model"] == "opus"  # saved choice applied on restart


def test_legacy_persisted_model_maps_to_config(env) -> None:
    env.config.write_text(json.dumps({"agents": [{"id": "old1", "name": "old", "backend": "claude", "cwd": str(env.work), "model": "opus"}]}))
    legacy = AgentsPlugin(rules_path=env.tmp / "r4.json", state_root=env.tmp / "s4", config_path=env.config, options_path=None)
    (a,) = legacy.manager.summaries()
    assert a["config"] == {"model": "opus"} and a["model"] == "opus"
    legacy.close()


def test_create_requires_web_server(tmp_path: Path) -> None:
    plugin = AgentsPlugin(rules_path=tmp_path / "r.json", state_root=tmp_path / "s", config_path=tmp_path / "a.json")
    host = MCPHost(version="0.1.0", settings_path=None)
    host.register_plugin(plugin)
    try:
        assert host.invoke("agents", "get_ui_url")["running"] is False
        with pytest.raises(RuntimeError, match="web dashboard"):
            host.invoke("agents", "create_agent", backend="claude", name="x", cwd=str(tmp_path))
        assert plugin.manager.summaries() == []
    finally:
        plugin.close()


# ---- persistence: settings dir, transcript, session resume ------------------------------------

def _reopen(env: Env):
    """A fresh plugin over the same files, as after a host restart."""
    env.plugin.close()
    cmd = [sys.executable, str(env.tmp / "fake_acp.py")]
    plugin = AgentsPlugin(
        rules_path=env.tmp / "rules.json", approval_timeout=10, state_root=env.tmp / "state", config_path=env.config,
        options_path=env.tmp / "options.json", backends={"claude": ClaudeBackend(cmd)},
    )
    env.host.register_plugin  # the web host stays on the old plugin; the manager is used directly
    plugin.manager._web_url = env.plugin.manager._web_url
    env.plugin = plugin
    env.m = plugin.manager
    return plugin.manager


def test_settings_dir_env_var(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MCP_HOST_SETTINGS_DIR", str(tmp_path / "cfg"))
    from mcp_host.plugins.agents.plugin import _settings_dir
    assert _settings_dir() == tmp_path / "cfg"
    import importlib.util
    spec = importlib.util.spec_from_file_location("host_fresh", MCPHost.__init__.__globals__["__file__"])
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    host = fresh.MCPHost(version="0.1.0", settings_path=None)
    host._settings_path = fresh._DEFAULT_SETTINGS
    assert Path(host._get_settings_path()) == tmp_path / "cfg" / "ui_state.json"
    plugin = AgentsPlugin(backends={})
    assert plugin.manager._config_path == tmp_path / "cfg" / "agents.json"
    assert plugin.manager._state_root == tmp_path / "cfg" / "agents"
    plugin.close()


def test_transcript_persisted_and_restored(env) -> None:
    agent = make(env)
    env.m.send_message(agent.id, "hello")
    wait_for(lambda: texts(agent, "agent") == ["hello"] and agent.status == "idle", what="turn")
    tool_before = [i for i in agent.transcript if i["type"] == "tool"][0]["tool"]["status"]
    assert tool_before == "completed"
    aid = agent.id
    env.m.stop(aid)
    assert (env.tmp / "state" / aid / "transcript.jsonl").exists()
    m2 = _reopen(env)
    restored = m2.get(aid)
    assert restored.status == "stopped" and restored.session_id == "s1"
    assert texts(restored, "user") == ["hello"] and texts(restored, "agent") == ["hello"]
    tools = [i for i in restored.transcript if i["type"] == "tool"]
    assert len(tools) == 1 and tools[0]["tool"]["status"] == "completed"  # last write of the id wins
    assert m2.detail(aid)["transcript"][0]["type"] in ("user", "thought")
    assert restored.seq == max(i["id"] for i in restored.transcript)


def test_resume_uses_session_load_and_ignores_replay(env, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_ACP_LOAD", "1")
    agent = make(env)
    env.m.send_message(agent.id, "hello")
    wait_for(lambda: texts(agent, "agent") == ["hello"] and agent.status == "idle", what="turn")
    aid = agent.id
    env.m.stop(aid)
    m2 = _reopen(env)
    a2 = m2.get(aid)
    n_before = len(a2.transcript)
    m2.start(aid)
    wait_for(lambda: a2.status == "idle", what="restarted")
    assert (env.tmp / "session_new.json.load").read_text().split() == ["s1"]
    assert len((env.tmp / "session_new.json.n").read_text()) == 1  # session/new only on the first start
    assert "REPLAYED" not in texts(a2, "agent")
    assert not any(i["type"] == "tool" and i["tool"]["toolCallId"] == "old" for i in a2.transcript)
    assert [i["text"] for i in a2.transcript[n_before:]] == ["Restarted \u2014 resumed previous session"]
    assert a2.transcript[n_before]["type"] == "divider"
    assert a2.transcript[:n_before] == m2.detail(aid, None)["transcript"][:n_before]


def test_resume_without_saved_transcript_accepts_replay(env, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_ACP_LOAD", "1")
    agent = make(env)
    aid = agent.id
    env.m.stop(aid)
    data = json.loads(env.config.read_text())
    assert data["agents"][0]["session_id"] == "s1"
    m2 = _reopen(env)
    a2 = m2.get(aid)
    assert a2.transcript == []
    m2.start(aid)
    wait_for(lambda: a2.status == "idle", what="restarted")
    assert texts(a2, "agent") == ["REPLAYED"]


def test_resume_falls_back_to_new_session(env, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_ACP_LOAD", "1")
    monkeypatch.setenv("FAKE_ACP_LOAD_FAIL", "1")
    agent = make(env)
    env.m.send_message(agent.id, "hello")
    wait_for(lambda: texts(agent, "agent") == ["hello"] and agent.status == "idle", what="turn")
    aid = agent.id
    env.m.stop(aid)
    m2 = _reopen(env)
    a2 = m2.get(aid)
    m2.start(aid)
    wait_for(lambda: a2.status == "idle", what="restarted")
    assert len((env.tmp / "session_new.json.n").read_text()) == 2
    assert "Previous session could not be resumed; started a new one" in texts(a2, "system")
    assert a2.transcript[-1]["type"] == "divider" and "new session" in a2.transcript[-1]["text"]
    m2.send_message(aid, "again")
    wait_for(lambda: "echo:again" in texts(a2, "agent"), what="turn after fallback")


def test_no_load_without_capability_starts_new_session(env) -> None:
    agent = make(env)
    aid = agent.id
    env.m.send_message(aid, "hello")
    wait_for(lambda: texts(agent, "agent") == ["hello"] and agent.status == "idle", what="turn")
    env.m.stop(aid)
    m2 = _reopen(env)
    a2 = m2.get(aid)
    m2.start(aid)
    wait_for(lambda: a2.status == "idle", what="restarted")
    assert not (env.tmp / "session_new.json.load").exists()
    assert a2.transcript[-1]["type"] == "divider" and "new session" in a2.transcript[-1]["text"]


def test_transcript_compacts_and_delete_removes_it(env, monkeypatch) -> None:
    import mcp_host.plugins.agents.manager as mgr
    monkeypatch.setattr(mgr, "MAX_TRANSCRIPT", 5)
    agent = make(env)
    for i in range(14):
        with env.m._lock:
            env.m._add_item(agent, "system", text=f"n{i}")
    env.m.flush_transcripts(agent.id)
    path = env.tmp / "state" / agent.id / "transcript.jsonl"
    assert len(path.read_text().splitlines()) <= 10
    env.m.stop(agent.id)
    m2 = _reopen(env)
    assert [i["text"] for i in m2.get(agent.id).transcript] == [f"n{i}" for i in range(9, 14)]
    m2.delete(agent.id)
    assert not path.exists()
