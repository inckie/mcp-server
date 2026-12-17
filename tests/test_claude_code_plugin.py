from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from mcp_host.host import MCPHost
from mcp_host.plugins.claude_code.approvals import ALLOW, ASK, DENY, ApprovalBroker, suggest_pattern
from mcp_host.plugins.claude_code.plugin import ClaudeCodePlugin
from mcp_host.plugins.claude_code.runner import build_hook_settings

# A stand-in for `claude -p`: asks the PreToolUse hook about one Bash call, then prints stream-json.
FAKE_CLAUDE = r'''
import json, os, sys, urllib.request
args = sys.argv[1:]
settings = json.load(open(args[args.index("--settings") + 1], encoding="utf-8"))
hook = settings["hooks"]["PreToolUse"][0]["hooks"][0]
prompt = sys.stdin.read()
print(json.dumps({"type": "system", "subtype": "init", "session_id": "sess-1", "model": "fake"}), flush=True)
body = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                   "tool_input": {"command": prompt}, "cwd": os.getcwd()}).encode()
req = urllib.request.Request(hook["url"], data=body, method="POST",
      headers={"Content-Type": "application/json", "X-Approval-Token": os.environ["MCP_HOST_APPROVAL_TOKEN"]})
out = json.load(urllib.request.urlopen(req, timeout=60))["hookSpecificOutput"]
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "session_id": "sess-1",
                  "result": out["permissionDecision"] + ": " + out["permissionDecisionReason"],
                  "total_cost_usd": 0.0, "num_turns": 1}), flush=True)
'''


def _post(url: str, body: dict, headers: dict | None = None) -> tuple[int, dict]:
    req = Request(url, data=json.dumps(body).encode(), method="POST",
                  headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    except HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


@pytest.fixture
def plugin(tmp_path: Path, web_host):
    fake = tmp_path / "fake_claude.py"
    fake.write_text(FAKE_CLAUDE, encoding="utf-8")
    p = ClaudeCodePlugin(
        rules_path=tmp_path / "rules.json",
        approval_timeout=10,
        command_resolver=lambda: [sys.executable, str(fake)],
    )
    host = MCPHost(version="0.1.0", settings_path=None)
    host.register_plugin(p)
    with web_host(host) as server_url:
        p.base = f"{server_url}/plugins/claude_code"  # type: ignore[attr-defined]
        p.server_url = server_url  # type: ignore[attr-defined]
        yield host, p
    p.close()


def _wait_pending(p: ClaudeCodePlugin, timeout: float = 10.0) -> list[dict]:
    end = time.time() + timeout
    while time.time() < end:
        pending = p.broker.list_pending()
        if pending:
            return pending
        time.sleep(0.05)
    raise AssertionError("no pending approval appeared")


# ---- broker -------------------------------------------------------------

def test_rules_deny_wins_and_persist(tmp_path: Path) -> None:
    path = tmp_path / "rules.json"
    b = ApprovalBroker(path)
    b.add_rule("Bash", "git *", ALLOW)
    b.add_rule("Bash", "git push*", DENY)
    assert b.evaluate("Bash", {"command": "git status"}, "t")[0] == ALLOW
    assert b.evaluate("Bash", {"command": "git push origin"}, "t")[0] == DENY
    assert b.evaluate("Bash", {"command": "rm -rf x"}, "t")[0] == ASK

    reloaded = ApprovalBroker(path)
    assert {(r["pattern"], r["decision"]) for r in reloaded.list_rules()} == {("git *", ALLOW), ("git push*", DENY)}


def test_modes(tmp_path: Path) -> None:
    b = ApprovalBroker(tmp_path / "rules.json")
    b.set_mode("allow_reads")
    assert b.evaluate("Read", {"file_path": "/x"}, "t")[0] == ALLOW
    assert b.evaluate("Edit", {"file_path": "/x"}, "t")[0] == ASK
    b.add_rule("Edit", "*", ALLOW)
    b.set_mode("deny_all")
    assert b.evaluate("Edit", {"file_path": "/x"}, "t")[0] == DENY
    b.set_mode("allow_all")
    b.add_rule("Bash", "rm *", DENY)
    assert b.evaluate("Bash", {"command": "rm -rf /"}, "t")[0] == DENY
    assert b.evaluate("Bash", {"command": "ls"}, "t")[0] == ALLOW
    assert ApprovalBroker(tmp_path / "rules.json").mode == "allow_all"


def test_task_rules_are_scoped_and_not_saved(tmp_path: Path) -> None:
    path = tmp_path / "rules.json"
    b = ApprovalBroker(path)
    b.add_rule("Write", "*", ALLOW, task_id="t1")
    assert b.evaluate("Write", {"file_path": "a"}, "t1")[0] == ALLOW
    assert b.evaluate("Write", {"file_path": "a"}, "t2")[0] == ASK
    assert ApprovalBroker(path).list_rules() == []
    b.forget_task("t1")
    assert b.evaluate("Write", {"file_path": "a"}, "t1")[0] == ASK


def test_request_times_out_to_deny(tmp_path: Path) -> None:
    b = ApprovalBroker(None)
    decision, reason = b.request("Bash", {"command": "ls"}, task_id="t", timeout=0.1)
    assert decision == DENY and "timeout" in reason
    assert b.list_pending() == []


def test_always_allow_releases_other_waiting_calls(tmp_path: Path) -> None:
    b = ApprovalBroker(tmp_path / "rules.json")
    results: list[tuple[str, str]] = []
    threads = [
        threading.Thread(target=lambda c=c: results.append(b.request("Bash", {"command": c}, "t", timeout=5)))
        for c in ("npm test", "npm run lint")
    ]
    for t in threads:
        t.start()
    end = time.time() + 5
    while len(b.list_pending()) < 2 and time.time() < end:
        time.sleep(0.02)
    first = b.list_pending()[0]
    b.decide(first["id"], ALLOW, remember="always", pattern="npm *")
    for t in threads:
        t.join(5)
    assert [d for d, _ in results] == [ALLOW, ALLOW]


def test_suggest_pattern() -> None:
    assert suggest_pattern("Bash", "git status --short") == "git *"
    assert suggest_pattern("Bash", "ls") == "ls"
    assert suggest_pattern("Edit", "/a/b.py") == "/a/b.py"


def test_hook_settings_block_on_failure() -> None:
    hook = build_hook_settings("http://127.0.0.1:1/hook/pre_tool_use/x")["hooks"]["PreToolUse"][0]["hooks"][0]
    assert hook["type"] == "http" and hook["onFailure"] == "block"
    assert hook["allowedEnvVars"] == ["MCP_HOST_APPROVAL_TOKEN"]


# ---- plugin end to end ------------------------------------------------------

def test_plugin_exposes_tools_but_no_self_approval(plugin) -> None:
    host, _ = plugin
    assert set(host.list_capabilities("claude_code")) == {
        "run_task", "get_task", "list_tasks", "cancel_task", "get_approval_ui_url",
    }


def test_run_task_waits_for_human_approval(plugin, tmp_path: Path) -> None:
    host, p = plugin
    started = host.invoke("claude_code", "run_task", prompt="git status", cwd=str(tmp_path), wait_seconds=0)
    assert started["status"] in ("starting", "running")

    pending = _wait_pending(p)
    assert pending[0]["tool_name"] == "Bash" and pending[0]["subject"] == "git status"

    status, _ = _post(f"{p.base}/api/decide", {"id": pending[0]["id"], "decision": "allow", "remember": "always"})
    assert status == 200

    done = host.invoke("claude_code", "get_task", task_id=started["task_id"], wait_seconds=10)
    assert done["status"] == "done", done
    assert done["result"].startswith("allow")
    assert done["session_id"] == "sess-1"
    assert any(r["pattern"] == "git *" for r in p.broker.list_rules())

    # The saved rule now approves the same kind of call without asking.
    again = host.invoke("claude_code", "run_task", prompt="git log", cwd=str(tmp_path), wait_seconds=10)
    assert again["status"] == "done" and again["result"].startswith("allow: Allowed by rule")


def test_denied_call_reaches_claude_as_deny(plugin, tmp_path: Path) -> None:
    host, p = plugin
    started = host.invoke("claude_code", "run_task", prompt="rm -rf build", cwd=str(tmp_path), wait_seconds=0)
    pending = _wait_pending(p)
    p.broker.decide(pending[0]["id"], DENY)
    done = host.invoke("claude_code", "get_task", task_id=started["task_id"], wait_seconds=10)
    assert done["result"].startswith("deny")


def test_hook_rejects_unknown_token(plugin, tmp_path: Path) -> None:
    host, p = plugin
    started = host.invoke("claude_code", "run_task", prompt="ls", cwd=str(tmp_path), wait_seconds=0)
    _wait_pending(p)
    status, _ = _post(
        f"{p.base}/hook/pre_tool_use/{started['task_id']}",
        {"tool_name": "Bash", "tool_input": {"command": "whoami"}},
        headers={"X-Approval-Token": "wrong"},
    )
    assert status == 403
    host.invoke("claude_code", "cancel_task", task_id=started["task_id"])


def test_hook_path_is_exempt_from_origin_check(plugin, tmp_path: Path) -> None:
    host, p = plugin
    started = host.invoke("claude_code", "run_task", prompt="ls", cwd=str(tmp_path), wait_seconds=0)
    _wait_pending(p)
    status, body = _post(
        f"{p.base}/hook/pre_tool_use/{started['task_id']}",
        {"tool_name": "Bash", "tool_input": {"command": "whoami"}},
        headers={"Origin": "https://evil.example", "X-Approval-Token": "wrong"},
    )
    # Reaches the token check (bad token), not the cross-origin refusal.
    assert status == 403 and "token" in body["error"]
    host.invoke("claude_code", "cancel_task", task_id=started["task_id"])


def test_run_task_requires_web_server(tmp_path: Path) -> None:
    p = ClaudeCodePlugin(rules_path=tmp_path / "rules.json", approval_timeout=10)
    host = MCPHost(version="0.1.0", settings_path=None)
    host.register_plugin(p)
    try:
        info = host.invoke("claude_code", "get_approval_ui_url")
        assert info["running"] is False and info["url"] == ""
        with pytest.raises(RuntimeError, match="web dashboard"):
            host.invoke("claude_code", "run_task", prompt="ls", cwd=str(tmp_path))
    finally:
        p.close()


def test_cross_origin_post_refused(plugin) -> None:
    _, p = plugin
    status, _ = _post(f"{p.base}/api/mode", {"mode": "allow_all"}, headers={"Origin": "https://evil.example"})
    assert status == 403
    assert p.broker.mode == "ask"
    status, _ = _post(f"{p.base}/api/mode", {"mode": "allow_reads"}, headers={"Origin": p.server_url})
    assert status == 200 and p.broker.mode == "allow_reads"


def test_ui_page_and_state(plugin) -> None:
    _, p = plugin
    with urlopen(p.base + "/", timeout=5) as resp:
        assert b"Waiting for you" in resp.read()
    with urlopen(p.base + "/api/state", timeout=5) as resp:
        state = json.loads(resp.read())
    assert state["mode"] == "ask" and state["pending"] == [] and "tasks" in state
