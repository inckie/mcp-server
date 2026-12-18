"""Per-tool ask/allow modes, custom-rule exposure and approval scopes (tool / toolbox)."""
from __future__ import annotations

import threading

import pytest

from mcp_host.plugins.agents.policy import AccessPolicy

from test_agents_plugin import env, make, post, wait_for  # noqa: F401

ECHO_CLAUDE = "mcp__host__demo_echo"
ECHO_AGY = "mcp_host_demo_echo"
SECRET_CLAUDE = "mcp__host__demo_secret"


def ask_async(env, agent, tool, tool_input=None) -> dict:
    """Run a broker request on a thread (it blocks for a human) and return {"result": ...} once answered."""
    box: dict = {}

    def run() -> None:
        box["result"] = env.broker.request_detailed(tool, tool_input or {}, agent.id, agent.cwd, mode="ask")

    t = threading.Thread(target=run, daemon=True)
    t.start()
    box["thread"] = t
    return box


def pending_for(env, tool) -> dict:
    return wait_for(lambda: next((p for p in env.broker.list_pending() if p["tool_name"] == tool), None),
                    what=f"pending {tool}")


def test_policy_tool_modes_most_specific_wins() -> None:
    p = AccessPolicy()
    p.update(tools=["demo.*"], tool_modes={"demo.*": "ask", "demo.echo": "allow"})
    assert p.tool_mode("demo.echo") == "allow" and p.tool_mode("demo.secret") == "ask" and p.tool_mode("x.y") == "allow"
    assert AccessPolicy.from_dict(p.to_dict()).tool_modes == {"demo.*": "ask", "demo.echo": "allow"}
    with pytest.raises(ValueError):
        p.update(tool_modes={"demo.echo": "maybe"})
    assert p.tool_modes == {"demo.*": "ask", "demo.echo": "allow"}  # unchanged after a bad update


def test_precheck_modes_claude_and_agy(env) -> None:
    a = make(env, tools=["demo.*"], tool_modes={"demo.secret": "ask"})
    for name in (ECHO_CLAUDE, ECHO_AGY):
        assert env.m._precheck(a, name, {}, "")[0] == "allow"
    for name in (SECRET_CLAUDE, "mcp_host_demo_secret"):
        assert env.m._precheck(a, name, {}, "") is None  # goes to the broker
    env.m.set_access(a.id, tool_modes={"demo.*": "ask"})  # whole toolbox ask, via the web/MCP path too
    assert env.m._precheck(a, ECHO_CLAUDE, {}, "") is None
    env.m.set_access(a.id, tool_modes={"demo.*": "ask", "demo.echo": "allow"})  # mixed
    assert env.m._precheck(a, ECHO_AGY, {}, "")[0] == "allow" and env.m._precheck(a, SECRET_CLAUDE, {}, "") is None
    env.m.set_access(a.id, approval_mode="deny_all")
    assert env.m._precheck(a, ECHO_CLAUDE, {}, "")[0] == "deny"
    # an ungranted tool is still denied, whatever its mode
    b = make(env, name="b", tools=["demo.echo"], tool_modes={"demo.secret": "allow"})
    assert env.m._precheck(b, SECRET_CLAUDE, {}, "")[0] == "deny"


def test_hook_ask_goes_to_broker_rules(env) -> None:
    a = make(env, tools=["demo.*"], tool_modes={"demo.*": "ask"}, approval_mode="allow_all")
    assert env.m._precheck(a, ECHO_CLAUDE, {}, "") is None
    assert env.broker.evaluate(ECHO_CLAUDE, {}, a.id, mode=a.access.approval_mode)[0] == "allow"  # broker mode applies
    env.m.set_access(a.id, approval_mode="ask")
    env.broker.add_rule(ECHO_CLAUDE, "*", "allow", task_id=a.id)
    assert env.broker.evaluate(ECHO_CLAUDE, {}, a.id, mode="ask")[0] == "allow"


def test_tool_modes_via_web_and_persisted(env) -> None:
    a = make(env, tools=["demo.*"])
    status, body = post(f"{env.base}/api/agents/{a.id}/access", {"tool_modes": {"demo.secret": "ask"}})
    assert status == 200 and body["access"]["tool_modes"] == {"demo.secret": "ask"}
    status, _ = post(f"{env.base}/api/agents/{a.id}/access", {"tool_modes": {"demo.secret": "bogus"}})
    assert status >= 400
    status, body = post(f"{env.base}/api/agents", {"backend": "claude", "cwd": str(env.work), "tools": ["demo.*"],
                                                  "tool_modes": {"demo.*": "ask"}})
    assert status == 200 and body["access"]["tool_modes"] == {"demo.*": "ask"}
    assert env.m.get(a.id).access.to_dict()["tool_modes"] == {"demo.secret": "ask"}


def test_custom_rules_exposed(env) -> None:
    a = make(env, tools=["demo.*"])
    other = make(env, name="other", tools=["demo.*"])
    env.broker.add_rule(ECHO_CLAUDE, "hello*", "allow", task_id=a.id)
    env.broker.add_rule("mcp_host_demo_secret", "*", "deny")  # a deny is always custom
    env.broker.add_rule("mcp_host_demo_*", "*", "allow")  # plain whole-toolbox allow is not
    rules = env.m.custom_rules(a.id)
    assert rules == {"demo.echo": ["allow hello*"], "demo.secret": ["deny *"]}
    assert env.m.custom_rules(other.id) == {"demo.secret": ["deny *"]}
    state = __import__("json").loads(__import__("urllib.request", fromlist=["urlopen"]).urlopen(f"{env.base}/api/state").read())
    row = next(x for x in state["agents"] if x["id"] == a.id)
    assert row["custom_rules"]["demo.echo"] == ["allow hello*"]


def test_decide_scope_tool_agent_and_all(env) -> None:
    a = make(env, tools=["demo.*"], tool_modes={"demo.*": "ask"})
    box = ask_async(env, a, "Bash", {"command": "ls -la"})
    req = pending_for(env, "Bash")
    other = ask_async(env, a, "Bash", {"command": "pwd"})
    wait_for(lambda: len(env.broker.list_pending()) == 2, what="two pending")
    env.m.decide(req["id"], "allow", scope="tool", share="agent")
    box["thread"].join(5)
    other["thread"].join(5)  # released by the new rule
    assert box["result"][0] == "allow" and other["result"][0] == "allow"
    rule = env.broker.list_rules()[-1]
    assert (rule["tool"], rule["pattern"], rule["task_id"]) == ("Bash", "*", a.id)
    # all agents: a permanent rule
    b2 = ask_async(env, a, "WebFetch", {"url": "http://x"})
    req = pending_for(env, "WebFetch")
    env.m.decide(req["id"], "allow", scope="tool", share="all")
    b2["thread"].join(5)
    rule = env.broker.list_rules()[-1]
    assert (rule["tool"], rule["pattern"], rule["task_id"]) == ("WebFetch", "*", "")
    # "call" saves nothing
    n = len(env.broker.list_rules())
    b3 = ask_async(env, a, "Edit", {"file_path": "x"})
    env.m.decide(pending_for(env, "Edit")["id"], "allow", scope="call")
    b3["thread"].join(5)
    assert len(env.broker.list_rules()) == n and b3["result"][0] == "allow"
    # legacy remember still works
    b4 = ask_async(env, a, "Edit", {"file_path": "y"})
    env.m.decide(pending_for(env, "Edit")["id"], "allow", remember="agent", pattern="y")
    b4["thread"].join(5)
    assert env.broker.list_rules()[-1]["pattern"] == "y"


def test_decide_toolbox_this_agent_releases_others(env) -> None:
    a = make(env, tools=["demo.*"], tool_modes={"demo.*": "ask", "demo.echo": "ask"})
    first = ask_async(env, a, ECHO_CLAUDE, {"text": "1"})
    req = pending_for(env, ECHO_CLAUDE)
    second = ask_async(env, a, "mcp_host_demo_secret", {})
    wait_for(lambda: len(env.broker.list_pending()) == 2, what="two pending")
    info = next(p for p in env.m.broker.list_pending() if p["id"] == req["id"])
    assert env.m.toolbox_of(info["tool_name"]) == {"kind": "host", "id": "demo", "label": "demo"}
    env.m.decide(req["id"], "allow", scope="toolbox", share="agent")
    first["thread"].join(5)
    second["thread"].join(5)
    assert first["result"][0] == "allow" and second["result"][0] == "allow"
    assert env.m.get(a.id).access.tool_modes == {"demo.*": "allow"}  # specific asks cleared
    assert env.m._precheck(a, SECRET_CLAUDE, {}, "")[0] == "allow"
    assert env.broker.list_rules() == []


def test_decide_toolbox_all_agents_rules_cover_both_backends(env) -> None:
    a = make(env, tools=["demo.*"], tool_modes={"demo.*": "ask"})
    agy = make(env, "antigravity", name="agy", tools=["demo.*"], tool_modes={"demo.*": "ask"})
    box = ask_async(env, a, ECHO_CLAUDE, {"text": "1"})
    other = ask_async(env, agy, ECHO_AGY, {"text": "2"})
    wait_for(lambda: len(env.broker.list_pending()) == 2, what="two pending")
    env.m.decide(pending_for(env, ECHO_CLAUDE)["id"], "allow", scope="toolbox", share="all")
    box["thread"].join(5)
    other["thread"].join(5)
    assert box["result"][0] == "allow" and other["result"][0] == "allow"
    assert all(r["task_id"] == "" and r["pattern"] == "*" for r in env.broker.list_rules())
    for name in (ECHO_CLAUDE, ECHO_AGY, SECRET_CLAUDE, "mcp_host_demo_sub_health"):
        assert env.broker.evaluate(name, {}, a.id, mode="ask")[0] == "allow", name
    assert env.broker.evaluate("mcp__host__other_echo", {}, a.id, mode="ask")[0] == "ask"
    assert env.broker.evaluate("mcp__host__demoX_echo", {}, a.id, mode="ask")[0] == "ask"


def test_decide_toolbox_for_other_mcp_server_and_harness(env) -> None:
    a = make(env)
    assert env.m.toolbox_of("Bash") is None and env.m.toolbox_of("mcp__host__chat_post") is None
    assert env.m.toolbox_of("mcp__github__list_prs")["glob"] == "mcp__github__*"
    box = ask_async(env, a, "mcp__github__list_prs", {})
    env.m.decide(pending_for(env, "mcp__github__list_prs")["id"], "allow", scope="toolbox", share="agent")
    box["thread"].join(5)
    rule = env.broker.list_rules()[-1]
    assert (rule["tool"], rule["pattern"], rule["task_id"]) == ("mcp__github__*", "*", a.id)
    assert env.broker.evaluate("mcp__github__create_issue", {}, a.id, mode="ask")[0] == "allow"
    assert env.broker.evaluate("mcp__github__create_issue", {}, "someone-else", mode="ask")[0] == "ask"
    # a harness tool cannot be allowed as a toolbox
    box = ask_async(env, a, "Bash", {"command": "ls"})
    with pytest.raises(ValueError):
        env.m.decide(pending_for(env, "Bash")["id"], "allow", scope="toolbox")
    env.m.decide(pending_for(env, "Bash")["id"], "deny")
    box["thread"].join(5)


def test_state_pending_carries_toolbox(env) -> None:
    import json
    from urllib.request import urlopen
    a = make(env, tools=["demo.*"], tool_modes={"demo.*": "ask"})
    ask_async(env, a, ECHO_CLAUDE, {})
    pending_for(env, ECHO_CLAUDE)
    state = json.loads(urlopen(f"{env.base}/api/state").read())
    p = next(x for x in state["pending"] if x["tool_name"] == ECHO_CLAUDE)
    assert p["toolbox"]["id"] == "demo"
    status, _ = post(f"{env.base}/api/decide", {"id": p["id"], "decision": "allow", "scope": "toolbox", "share": "agent"})
    assert status == 200


def test_approval_events_carry_toolbox(env_factory=None):
    """The dashboard builds the approval card from the SSE event, so the event needs the toolbox too."""
    import inspect
    from mcp_host.plugins.agents import manager as mgr
    src = inspect.getsource(mgr.AgentManager)
    assert '"toolbox": self.toolbox_of(event["approval"]["tool_name"])' in src
