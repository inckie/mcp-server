"""agent_spawn / agent_list_spawned: an agent starting other agents (the AgentVR "Sun" dispatcher)."""
from __future__ import annotations

import json

from test_agents_plugin import env, idle, make, mcp, wait_for  # noqa: F401


def call(env, agent, tool: str, **args):
    _, body = mcp(env, agent, "tools/call", {"name": tool, "arguments": args})
    if "error" in body:
        return True, body["error"]["message"]
    result = body["result"]
    text = result["content"][0]["text"]
    return bool(result.get("isError")), (text if result.get("isError") else json.loads(text))


def names(env, agent) -> set[str]:
    return {t["name"] for t in mcp(env, agent, "tools/list")[1]["result"]["tools"]}


def test_spawn_is_gated_by_the_spawn_flag(env) -> None:
    a = make(env, name="plain")
    assert not {"agent_spawn", "agent_list_spawned"} & names(env, a)
    assert call(env, a, "agent_spawn", name="x", cwd=str(env.work), prompt="hi")[0]
    env.m.set_access(a.id, spawn=True)
    assert {"agent_spawn", "agent_list_spawned"} <= names(env, a)
    assert env.m.summary(a.id)["access"]["spawn"] is True


def test_spawned_agent_asks_gets_subset_of_tools_and_lists_parent(env) -> None:
    sun = make(env, name="sun", spawn=True, tools=["datetime.*"])
    err, text = call(env, sun, "agent_spawn", name="child", cwd=str(env.work), prompt="do it", tools=["files.*"])
    assert err and "only grant host tools you have" in text
    err, made = call(env, sun, "agent_spawn", name="child", cwd=str(env.work), prompt="do it", tools=["datetime.now"])
    assert not err and made["name"] == "child"
    child = env.m.get(made["id"])
    assert child.parent == sun.id and child.access.approval_mode == "ask" and child.access.tools == ["datetime.now"]
    assert child.access.spawn is False
    assert env.m.summary(child.id)["parent"] == sun.id
    err, listing = call(env, sun, "agent_list_spawned")
    assert not err and [x["id"] for x in listing] == [child.id]
    assert call(env, sun, "agent_spawn", name="nowhere", cwd=str(env.work / "missing"), prompt="x")[0]


def test_spawn_cwd_must_be_writable_by_the_parent(env, tmp_path) -> None:
    other = tmp_path / "elsewhere"
    other.mkdir()
    sun = make(env, name="sun2", spawn=True)
    err, text = call(env, sun, "agent_spawn", name="out", cwd=str(other), prompt="x")
    assert err and "outside the folders you can write to" in text
    env.m.set_access(sun.id, dirs=[{"path": str(other), "mode": "read"}])
    assert call(env, sun, "agent_spawn", name="ro", cwd=str(other), prompt="x")[0]
    env.m.set_access(sun.id, dirs=[{"path": str(other), "mode": "rw"}])
    err, made = call(env, sun, "agent_spawn", name="rw", cwd=str(other / "."), prompt="x")
    assert not err
    err, made = call(env, sun, "agent_spawn", name="dflt", prompt="x")
    assert not err and env.m.get(made["id"]).cwd.lower() == sun.cwd.lower()
