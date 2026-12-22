from __future__ import annotations

import threading
import time
from pathlib import Path

from mcp_host.plugins.agents.approvals import ALLOW, ASK, DENY, ApprovalBroker


def _wait_pending(b: ApprovalBroker, n: int = 1) -> list[dict]:
    end = time.time() + 5
    while len(b.list_pending()) < n and time.time() < end:
        time.sleep(0.01)
    return b.list_pending()


def test_agent_scope_rules(tmp_path: Path) -> None:
    b = ApprovalBroker(tmp_path / "r.json")
    b.add_rule("Write", "*", ALLOW, task_id="agent1")
    assert b.evaluate("Write", {"file_path": "x"}, "agent1")[0] == ALLOW
    assert b.evaluate("Write", {"file_path": "x"}, "agent2")[0] == ASK
    assert ApprovalBroker(tmp_path / "r.json").list_rules() == []
    b.forget_agent("agent1")
    assert b.evaluate("Write", {"file_path": "x"}, "agent1")[0] == ASK


def test_pending_carries_agent_info_and_events() -> None:
    b = ApprovalBroker(None)
    events: list[dict] = []
    b.add_listener(events.append)
    out: list = []
    t = threading.Thread(target=lambda: out.append(b.request_detailed(
        "Bash", {"command": "ls"}, "a1", "/w", timeout=5, agent_name="Bot", title="List files",
        kind="execute", locations=[{"path": "/w"}])))
    t.start()
    p = _wait_pending(b)[0]
    assert p["agent_id"] == "a1" and p["agent_name"] == "Bot" and p["title"] == "List files"
    assert p["kind"] == "execute" and p["locations"] == [{"path": "/w"}] and p["cwd"] == "/w"
    b.decide(p["id"], DENY, remember="agent", note="use dir instead")
    t.join(5)
    assert out == [(DENY, "Denied in the approval UI: use dir instead", "use dir instead")]
    kinds = [e["type"] for e in events]
    assert "approval" in kinds and "approval_resolved" in kinds
    # "agent" scope stored the deny for this agent only
    assert b.evaluate("Bash", {"command": "ls"}, "a1")[0] == DENY
    assert b.evaluate("Bash", {"command": "ls"}, "a2")[0] == ASK


def test_per_agent_mode_override_and_kind() -> None:
    b = ApprovalBroker(None)
    assert b.evaluate("anything", {}, "a", kind="read", mode="allow_reads")[0] == ALLOW
    assert b.evaluate("anything", {}, "a", kind="edit", mode="allow_reads")[0] == ASK
    assert b.evaluate("Bash", {"command": "x"}, "a", mode="deny_all")[0] == DENY
    assert b.evaluate("Bash", {"command": "x"}, "a", mode="allow_all")[0] == ALLOW
    assert b.mode == "ask"  # global untouched


def test_task_alias_for_agent_scope() -> None:
    b = ApprovalBroker(None)
    t = threading.Thread(target=lambda: b.request("Edit", {"file_path": "f"}, "a1", timeout=5))
    t.start()
    p = _wait_pending(b)[0]
    b.decide(p["id"], ALLOW, remember="task")
    t.join(5)
    assert b.list_rules()[0]["task_id"] == "a1"


def test_cancel_agent_requests_denies_waiters() -> None:
    b = ApprovalBroker(None)
    out: list = []
    t = threading.Thread(target=lambda: out.append(b.request("Bash", {"command": "x"}, "a1", timeout=5)))
    t.start()
    _wait_pending(b)
    b.cancel_agent_requests("a1")
    t.join(5)
    assert out[0][0] == DENY


def test_antigravity_edit_rule_matches_by_path() -> None:
    b = ApprovalBroker(None)
    b.add_rule("edit_file", r"D:\proj\code\*", ALLOW)
    call = {"Path": r"D:\proj\code\js\world.js", "Target": "a", "Replacement": "b"}
    assert b.evaluate("edit_file", call, "a1")[0] == ALLOW
    assert b.evaluate("edit_file", {**call, "Path": r"D:\other\x.js"}, "a1")[0] == ASK


def test_path_rules_ignore_slash_direction_and_cover_subfolders() -> None:
    import os

    b = ApprovalBroker(None)
    b.add_rule("Edit", "D:/proj/*", ALLOW)
    b.add_rule("Edit", r"D:\proj\.git\*", DENY)
    assert b.evaluate("Edit", {"file_path": r"D:\proj\a\b\c.py"}, "a1")[0] == ALLOW
    assert b.evaluate("Edit", {"file_path": r"D:\proj\.git\config"}, "a1")[0] == DENY
    if os.name == "nt":
        assert b.evaluate("Edit", {"file_path": r"d:\PROJ\x.py"}, "a1")[0] == ALLOW
    # Shell rules keep exact, case-sensitive matching.
    b.add_rule("Bash", "git status*", ALLOW)
    assert b.evaluate("Bash", {"command": "GIT status"}, "a1")[0] == ASK


def test_tool_alternatives_and_chained_commands() -> None:
    b = ApprovalBroker(None)
    b.add_rule("Bash|PowerShell", "git status*", ALLOW)
    assert b.evaluate("PowerShell", {"command": "git status -sb"}, "a1")[0] == ALLOW
    assert b.evaluate("Bash", {"command": "git status"}, "a1")[0] == ALLOW
    for chained in ("git status && rm -rf x", "git status; rm x", "git status | sh", "git status > f", "git status $(rm x)"):
        assert b.evaluate("Bash", {"command": chained}, "a1")[0] == ASK
    b.add_rule("Bash", "*rm -rf*", DENY)
    assert b.evaluate("Bash", {"command": "git status && rm -rf x"}, "a1")[0] == DENY
