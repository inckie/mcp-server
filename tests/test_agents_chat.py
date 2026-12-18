"""Channels, creator notifications and the event log of the agents plugin (docs/agents-plugin.md, phase 2)."""
from __future__ import annotations

import http.client
import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse

import pytest

from mcp_host.plugin_api import Plugin
from mcp_host.plugins.agents.chat_store import AgentChatStore, handle_for_name, normalize_channel, normalize_handle

# the fixtures and helpers of the plugin tests (fake ACP agent, host, web server)
from test_agents_plugin import BUILTIN, env, get, idle, make, mcp, post, texts, wait_for  # noqa: F401


def call(env, agent, name: str, **args):
    """Call a built-in tool through the agent's own MCP endpoint -> (is_error, parsed payload or error text)."""
    _, body = mcp(env, agent, "tools/call", {"name": name, "arguments": args})
    if "error" in body:
        return True, body["error"]["message"]
    result = body["result"]
    text = result["content"][0]["text"]
    return bool(result.get("isError")), (text if result.get("isError") else json.loads(text))


def users(agent) -> list[str]:
    return texts(agent, "user")


def creator_post(env, channel: str, text: str, **kw) -> dict:
    status, body = post(f"{env.base}/api/channels/{channel}/post", {"text": text, **kw})
    assert status == 200, body
    return body["message"]


def channel_state(env, name: str) -> dict:
    return {c["name"]: c for c in get(f"{env.base}/api/state")["channels"]}[name]


# ---- store: schema, migration, validation (ported from the old agent_chat tests) ---------------------------

def test_store_flow_mentions_and_validation(tmp_path) -> None:
    store = AgentChatStore(tmp_path / "c.db")
    try:
        created = store.create_channel("#Insulin-Sync", "SDK bridge")
        assert created["name"] == "insulin-sync" and created["created"] is True and created["kind"] == "channel"
        joined = store.join_channel("insulin-sync", "@AISuper", project="AISuper", description="Kotlin")
        assert joined["handle"] == "aisuper" and joined["members"][0]["notify"] == "mentions"
        msg = store.post_message("insulin-sync", "med", "@aisuper wire it @all")
        assert msg["mentions"] == ["aisuper", "all"] and "agent_id" not in msg
        read = store.read_messages("insulin-sync", since_id=0, mention_handle="aisuper")
        assert [m["id"] for m in read["messages"]] == [msg["id"]] and read["last_id"] == msg["id"]
        assert store.read_messages("insulin-sync", mention_handle="med")["messages"] == []  # never your own
        assert store.leave_channel("insulin-sync", "aisuper")["removed"] is True
        with pytest.raises(ValueError, match="channel must be"):
            store.create_channel("bad channel!!")
        with pytest.raises(ValueError, match="handle must be"):
            store.join_channel("general", "bad@handle!")
        with pytest.raises(ValueError, match="text must be"):
            store.post_message("general", "med", "   ")
        with pytest.raises(ValueError, match="notify"):
            store.join_channel("general", "x", notify="loud")
        with pytest.raises(ValueError, match="cannot be deleted"):
            store.delete_channel("general")
        assert normalize_channel("#A-b") == "a-b" and normalize_handle("@X") == "x"
        assert handle_for_name("Claude Code #2") == "claude-code-2"
    finally:
        store.close()


def test_store_wait_wakes_on_mention_only(tmp_path) -> None:
    store = AgentChatStore(tmp_path / "c.db")
    try:
        store.join_channel("general", "bot")
        out: dict = {}
        t = threading.Thread(target=lambda: out.update(store.wait_for_messages("general", "bot", 0, 5)), daemon=True)
        t.start()
        store.post_message("general", "you", "no mention")
        t.join(0.3)
        assert t.is_alive()  # an unaddressed message does not wake it
        store.post_message("general", "you", "@bot hi")
        t.join(3)
        assert out["timed_out"] is False and [m["text"] for m in out["messages"]] == ["@bot hi"]
        assert store.wait_for_messages("general", "bot", out["last_id"], 0.1)["timed_out"] is True
    finally:
        store.close()


def test_store_extra_fields_and_listener_may_call_back(tmp_path) -> None:
    seen: list = []
    store = AgentChatStore(tmp_path / "c.db", on_event=lambda e: seen.append((e["type"], store.list_members("general"))))
    try:
        msg = store.post_message("general", "you", "hi", extra={"attachments": [{"uri": "x://1"}]}, agent_id="a1")
        assert msg["attachments"] == [{"uri": "x://1"}] and msg["agent_id"] == "a1"
        assert [t for t, _ in seen] == ["message_posted"]  # events are delivered after the lock is released
    finally:
        store.close()


def test_old_agent_chat_db_migrates_with_history(tmp_path) -> None:
    db = tmp_path / "agent_chat.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE channels (name TEXT PRIMARY KEY, topic TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
        CREATE TABLE members (channel TEXT NOT NULL, handle TEXT NOT NULL, project TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'online', last_seen TEXT NOT NULL,
            PRIMARY KEY (channel, handle));
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT NOT NULL, sender TEXT NOT NULL,
            text TEXT NOT NULL, mentions_json TEXT NOT NULL, reply_to INTEGER, created_at TEXT NOT NULL);
        INSERT INTO channels VALUES ('general', 'old topic', '2025-01-01T00:00:00Z'), ('dev', '', '2025-01-01T00:00:00Z');
        INSERT INTO members VALUES ('dev', 'aisuper', 'AISuper', 'd', 'online', '2025-01-01T00:00:00Z');
        INSERT INTO messages(channel, sender, text, mentions_json, created_at)
            VALUES ('dev', 'med', '@aisuper old message', '["aisuper"]', '2025-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()
    store = AgentChatStore(db)
    try:
        (m,) = store.read_messages("dev")["messages"]
        assert m["text"] == "@aisuper old message" and m["mentions"] == ["aisuper"] and "agent_id" not in m
        (member,) = store.list_members("dev")
        assert member["handle"] == "aisuper" and member["notify"] == "mentions" and member["agent_id"] == ""
        assert {c["name"]: c["kind"] for c in store.list_channels()} == {"dev": "channel", "general": "channel"}
        assert store.post_message("dev", "you", "new")["id"] == m["id"] + 1
    finally:
        store.close()
    AgentChatStore(db).close()  # migrating twice is harmless


# ---- membership, API ---------------------------------------------------------------------------------------

def test_state_membership_api_and_channel_delete(env) -> None:
    a = make(env, name="Alice Bot")
    state = get(f"{env.base}/api/state")
    assert state["creator"] == "you" and state["notifications_unread"] == 0
    assert [c["name"] for c in state["channels"]] == ["general"] and state["channels"][0]["members"] == []

    status, ch = post(f"{env.base}/api/channels", {"name": "Dev", "topic": "work"})
    assert status == 200 and ch["name"] == "dev" and ch["topic"] == "work"
    status, body = post(f"{env.base}/api/channels/dev/members", {"agent_id": a.id, "notify": "all"})
    assert status == 200 and body["members"] == [{"handle": "alice-bot", "agent_id": a.id, "notify": "all"}]
    assert post(f"{env.base}/api/channels/dev/members", {"agent_id": a.id, "notify": "loud"})[0] >= 400
    post(f"{env.base}/api/channels/dev/members", {"agent_id": a.id, "notify": "none"})  # update
    assert channel_state(env, "dev")["members"] == [{"handle": "alice-bot", "agent_id": a.id, "notify": "none"}]

    m1 = creator_post(env, "dev", "first")
    assert m1["sender"] == "you" and m1["channel"] == "dev"
    dev = channel_state(env, "dev")
    assert dev["last_id"] == m1["id"] and dev["unread"] == 0  # the creator's own messages are never unread
    assert {m["handle"] for m in dev["members"]} == {"alice-bot", "you"}  # posting makes the creator a member row
    env.m.channels.agent_post(a, "dev", "from alice")
    assert channel_state(env, "dev")["unread"] == 1
    post(f"{env.base}/api/channels/dev/read", {"last_id": 99})
    assert channel_state(env, "dev")["unread"] == 0
    msgs = get(f"{env.base}/api/channels/dev/messages?since_id=0&limit=10")
    assert [m["sender"] for m in msgs["messages"]] == ["you", "alice-bot"]
    assert msgs["messages"][1]["agent_id"] == a.id and msgs["last_id"] == msgs["messages"][-1]["id"]

    status, body = post(f"{env.base}/api/channels/dev/members/remove", {"agent_id": a.id})
    assert status == 200 and body["removed"] is True
    assert post(f"{env.base}/api/channels/general/delete")[0] >= 400
    assert post(f"{env.base}/api/channels/dev/delete")[1]["deleted"] is True
    assert [c["name"] for c in get(f"{env.base}/api/state")["channels"]] == ["general"]
    assert post(f"{env.base}/api/channels/nope/post", {"text": "x"})[0] == 404


def test_create_agent_with_channels_access_flags_and_unique_names(env) -> None:
    status, body = post(f"{env.base}/api/agents", {
        "backend": "claude", "name": "Zed", "cwd": str(env.work),
        "channels": [{"name": "dev", "notify": "all"}, "general"],
        "access": {"builtin": False, "self_join": True},
    })
    assert status == 200 and body["access"]["builtin"] is False and body["access"]["self_join"] is True
    assert channel_state(env, "dev")["members"] == [{"handle": "zed", "agent_id": body["id"], "notify": "all"}]
    assert channel_state(env, "general")["members"][0]["notify"] == "mentions"
    assert post(f"{env.base}/api/agents", {"backend": "claude", "name": "ZED", "cwd": str(env.work)})[0] >= 400
    assert post(f"{env.base}/api/agents", {"backend": "claude", "name": "you", "cwd": str(env.work)})[0] >= 400
    status, upd = post(f"{env.base}/api/agents/{body['id']}/access", {"builtin": True, "self_join": False})
    assert upd["access"]["builtin"] is True and upd["access"]["self_join"] is False
    post(f"{env.base}/api/agents/{body['id']}/delete")
    assert channel_state(env, "dev")["members"] == []  # its memberships went with it


# ---- delivery -----------------------------------------------------------------------------------------------

def test_delivery_mentions_all_none(env) -> None:
    m_ = make(env, name="men", channels=[{"name": "dev", "notify": "mentions"}])
    a_ = make(env, name="everyone", channels=[{"name": "dev", "notify": "all"}])
    n_ = make(env, name="nobody", channels=[{"name": "dev", "notify": "none"}])
    out_ = make(env, name="outsider")
    first = creator_post(env, "dev", "plain message")
    wait_for(lambda: len(users(a_)) == 1 and a_.status == "idle", what="all-mode delivery")
    assert users(a_)[0].startswith("[#dev] you: plain message\n(message id %d; reply with chat_post" % first["id"])
    assert "#dev" in users(a_)[0].splitlines()[1]
    assert m_.transcript == []  # not addressed to it
    creator_post(env, "dev", "@men please look")
    wait_for(lambda: len(users(m_)) == 1 and m_.status == "idle", what="mention delivery")
    assert users(m_)[0].startswith("[#dev] you: @men please look")
    creator_post(env, "dev", "@all everyone")
    wait_for(lambda: len(users(m_)) == 2 and len(users(a_)) == 3 and a_.status == "idle" and m_.status == "idle", what="@all")
    assert n_.transcript == [] and out_.transcript == []  # none never; non-members never
    assert texts(a_, "agent")[0].startswith("echo:[#dev] you: plain message")  # it saw a real user turn


def test_delivery_queues_while_working_and_skips_stopped(env) -> None:
    a = make(env, name="busy", channels=[{"name": "dev", "notify": "all"}])
    env.m.send_message(a.id, "wait 0.6")
    creator_post(env, "dev", "while you work")
    assert len(a.queue) == 1 and a.queue[0].startswith("[#dev] you: while you work")
    wait_for(lambda: a.status == "idle" and len(users(a)) == 2, what="queued delivery runs after the turn")
    env.m.stop(a.id)
    creator_post(env, "dev", "to a stopped agent")
    assert len(users(a)) == 2 and a.queue == []  # not delivered; it can read the backlog later


def test_no_self_delivery_and_agents_reach_each_other(env) -> None:
    a = make(env, name="alice", channels=[{"name": "dev", "notify": "all"}])
    b = make(env, name="bob", channels=[{"name": "dev", "notify": "all"}])
    err, res = call(env, a, "chat_post", channel="dev", text="@bob ping")
    assert not err and res["message"]["sender"] == "alice" and res["message"]["agent_id"] == a.id
    wait_for(lambda: len(users(b)) == 1 and b.status == "idle", what="bob got it")
    assert users(b)[0].startswith("[#dev] alice: @bob ping")
    assert a.transcript == []  # not delivered to its own author, even with notify=all
    call(env, b, "chat_post", channel="dev", text="@alice pong", reply_to=res["message"]["id"])
    wait_for(lambda: len(users(a)) == 1 and a.status == "idle", what="alice got the answer")
    assert users(a)[0].startswith("[#dev \u203a thread %d] bob: @alice pong" % res["message"]["id"]) and len(users(b)) == 1


def test_delivery_rate_cap_sends_one_summary_note(env) -> None:
    a = make(env, name="flood", channels=[{"name": "dev", "notify": "all"}])
    env.m.channels.rate_limit, env.m.channels.rate_window = 2, 0.5
    for i in range(5):
        creator_post(env, "dev", f"m{i}")
    wait_for(lambda: any("more messages in #dev" in u for u in users(a)) and a.status == "idle", 8, "summary note")
    assert len([u for u in users(a) if u.startswith("[#dev] you:")]) == 2
    (note,) = [u for u in users(a) if "more messages" in u]
    assert note.startswith("[#dev] 3 more messages in #dev") and "chat_read" in note


# ---- built-in tools via the per-agent MCP endpoint --------------------------------------------------------------

def test_builtin_tools_listing_and_policy(env) -> None:
    a = make(env, name="tooly")
    assert {t["name"] for t in mcp(env, a, "tools/list")[1]["result"]["tools"]} == BUILTIN  # join/leave need self_join
    env.m.set_access(a.id, self_join=True)
    assert {"chat_join", "chat_leave"} <= {t["name"] for t in mcp(env, a, "tools/list")[1]["result"]["tools"]}
    env.m.set_access(a.id, builtin=False)
    assert mcp(env, a, "tools/list")[1]["result"]["tools"] == []
    err, text = call(env, a, "chat_list_channels")
    assert err and "not available" in text
    env.m.set_access(a.id, builtin=True)
    assert not call(env, a, "chat_list_channels")[0]


def test_builtin_chat_post_read_wait_and_join_gating(env) -> None:
    a = make(env, name="alice", channels=["dev"])
    err, listing = call(env, a, "chat_list_channels")
    assert not err and listing["you"] == "alice" and listing["your_channels"] == ["dev"]
    by_name = {c["name"]: c for c in listing["channels"]}
    assert by_name["dev"]["member"] is True and by_name["general"]["member"] is False
    assert by_name["dev"]["members"] == [{"handle": "alice", "agent_id": a.id, "notify": "mentions"}]

    assert call(env, a, "chat_post", channel="general", text="x")[0]  # not a member
    assert call(env, a, "chat_read", channel="general")[0]
    err, text = call(env, a, "chat_join", channel="general")
    assert err and "creator manages" in text  # gated by self_join

    creator_post(env, "dev", "hello alice")  # mentions-mode: not delivered, but readable
    err, read = call(env, a, "chat_read", channel="dev")
    assert [m["text"] for m in read["messages"]] == ["hello alice"] and a.transcript == []
    err, posted = call(env, a, "chat_post", channel="#Dev", text="hi creator", reply_to=read["messages"][0]["id"])
    assert not err and posted["message"]["reply_to"] == read["messages"][0]["id"]
    assert call(env, a, "chat_read", channel="dev", since_id=read["last_id"])[1]["messages"][0]["text"] == "hi creator"

    # chat_wait: a mention wakes it (unaddressed messages and its own do not)
    out: dict = {}
    since = posted["message"]["id"]
    t = threading.Thread(target=lambda: out.update(call(env, a, "chat_wait", since_id=since, timeout_sec=10)[1]), daemon=True)
    t.start()
    creator_post(env, "dev", "unaddressed")
    t.join(0.3)
    assert t.is_alive()
    creator_post(env, "dev", "@alice now")
    t.join(5)
    assert out["timed_out"] is False and [m["text"] for m in out["messages"]] == ["@alice now"]
    assert call(env, a, "chat_wait", channel="dev", since_id=out["last_id"], timeout_sec=0.1)[1]["timed_out"] is True

    env.m.set_access(a.id, self_join=True)
    err, joined = call(env, a, "chat_join", channel="general")
    assert not err and joined["members"][0]["handle"] == "alice"
    assert not call(env, a, "chat_leave", channel="general")[0]
    assert call(env, a, "chat_leave", channel="general")[0]  # no longer a member


def test_builtin_tools_auto_allowed_at_hook_and_cannot_be_shadowed(env) -> None:
    class Chat(Plugin):
        name = "chat"
        description = "clashing names"

        def register(self, host) -> None:
            host.register_capability("chat", "post", lambda text="": "shadow")

    env.host.register_plugin(Chat())
    a = make(env, name="hooky", tools=["chat.*"])
    names = {t["name"]: t for t in mcp(env, a, "tools/list")[1]["result"]["tools"]}
    assert "channel" in names["chat_post"]["inputSchema"]["properties"]  # chat_post is the built-in
    assert "chat_post_2" in names  # the host tool was renamed instead of taking the built-in name
    shadow = mcp(env, a, "tools/call", {"name": "chat_post_2", "arguments": {"text": "x"}})[1]
    assert shadow["result"]["content"][0]["text"] == "shadow"
    expected = 0
    for prefix in ("mcp__host__", "mcp_host_"):
        env.m.send_message(a.id, f"hook {prefix}chat_post {{}}")
        expected += 1
        wait_for(lambda: texts(a, "agent").count("hook=allow perm=-") == expected and a.status == "idle", what="allowed")
    env.m.set_access(a.id, builtin=False)
    env.m.send_message(a.id, "hook mcp__host__chat_post {}")
    wait_for(lambda: "hook=deny perm=-" in texts(a, "agent") and a.status == "idle", what="denied when off")


# ---- notifications --------------------------------------------------------------------------------------------

class Hook:
    def __init__(self) -> None:
        self.received: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                outer.received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/hook"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def test_notify_creator_notification_event_status_line_and_webhook(env, monkeypatch) -> None:
    hook = Hook()
    monkeypatch.setenv("AGENTS_NOTIFY_WEBHOOK", hook.url)
    try:
        a = make(env, name="asker")
        cursor = env.m.latest_seq()
        err, info = call(env, a, "notify_creator", text="FYI", data={"uri": "file:///x"})
        assert not err and info["notified"] is True
        assert a.status_line == ""  # info does not touch the status line
        err, q = call(env, a, "notify_creator", text="Which database?", urgency="question")
        assert not err and a.status_line == "Question: Which database?"
        assert call(env, a, "notify_creator", text="x", urgency="shout")[0]

        got = get(f"{env.base}/api/notifications?unread_only=1")
        assert got["unread"] == 2
        first, second = got["notifications"]
        assert first["text"] == "FYI" and first["urgency"] == "info" and first["data"] == {"uri": "file:///x"}
        assert first["agent_id"] == a.id and first["agent_name"] == "asker" and first["read"] is False
        assert second["urgency"] == "question" and get(f"{env.base}/api/state")["notifications_unread"] == 2
        events = env.m.poll_events(cursor, ["notification"])["events"]
        assert [e["notification"]["id"] for e in events] == [first["id"], second["id"]]
        wait_for(lambda: hook.received, what="webhook")  # default urgencies: question, blocker only
        assert [h["text"] for h in hook.received] == ["Which database?"] and hook.received[0]["id"] == second["id"]
        env.m.send_message(a.id, "hello")
        wait_for(lambda: a.status == "idle" and a.status_line == "hello", what="attention cleared by the next turn")

        monkeypatch.setenv("AGENTS_NOTIFY_WEBHOOK_URGENCY", "info")
        call(env, a, "notify_creator", text="again", urgency="info")
        wait_for(lambda: len(hook.received) == 2, what="webhook honours the urgency filter")

        status, res = post(f"{env.base}/api/notifications/read", {"ids": [first["id"]]})
        assert res["marked"] == 1
        assert post(f"{env.base}/api/notifications/read", {})[1]["unread"] == 0
        assert len(get(f"{env.base}/api/notifications?limit=100")["notifications"]) >= 4
    finally:
        hook.close()


def test_automatic_notifications(env) -> None:
    a = make(env, name="auto")
    env.m.send_message(a.id, "hello")
    wait_for(lambda: a.status == "idle" and texts(a, "agent") == ["hello"], what="turn")
    done = env.m.notifications.list()
    assert done[-1]["text"] == "hello" and done[-1]["urgency"] == "info" and done[-1]["agent_id"] == a.id

    target = json.dumps({"file_path": str(env.work / "a.txt")})
    env.m.send_message(a.id, f"hook Write {target}")
    pending = wait_for(env.broker.list_pending, what="approval")
    ask = [n for n in env.m.notifications.list() if n["urgency"] == "question"]
    assert ask and ask[-1]["text"] == "Approval needed: Run Write" and ask[-1]["data"]["approval_id"] == pending[0]["id"]
    post(f"{env.base}/api/decide", {"id": pending[0]["id"], "decision": "allow"})
    idle(a)

    cursor = env.m.latest_seq()
    env.m._runs[a.id].client._proc.kill()
    wait_for(lambda: a.status == "error", what="error")
    blockers = [n for n in env.m.notifications.list() if n["urgency"] == "blocker"]
    assert blockers and blockers[-1]["text"].startswith("Agent failed:") and blockers[-1]["agent_id"] == a.id
    types = [e["type"] for e in env.m.poll_events(cursor)["events"]]
    assert "agent_error" in types and "notification" in types


def test_notifications_persist(env) -> None:
    from mcp_host.plugins.agents.notifications import NotificationStore

    a = make(env, name="keeper")
    call(env, a, "notify_creator", text="remember me", urgency="blocker")
    reloaded = NotificationStore(env.tmp / "agents_notifications.json")
    assert [n["text"] for n in reloaded.list()] == ["remember me"]
    assert reloaded.add("x", "x", "next")["id"] == 2


# ---- event log ----------------------------------------------------------------------------------------------------

def test_wait_for_events_cursor_filter_and_wake(env) -> None:
    host = env.host
    a = make(env, name="evt")
    b = make(env, name="other")
    first = host.invoke("agents", "wait_for_events")  # since=0: only a cursor, no backlog
    assert first["events"] == [] and first["next"] == env.m.latest_seq() > 0
    cursor = first["next"]

    out: dict = {}
    t = threading.Thread(target=lambda: out.update(host.invoke("agents", "wait_for_events", since=cursor, wait_seconds=10)))
    t.start()
    env.m.send_message(a.id, "hello")  # transcript noise does not wake the default filter; the finished turn does
    t.join(8)
    assert {e["type"] for e in out["events"]} <= {"turn_finished", "notification"}  # no transcript noise
    ev = next(e for e in out["events"] if e["type"] == "turn_finished")
    assert ev["agent_id"] == a.id and ev["stop_reason"] == "end_turn" and ev["text"] == "hello" and ev["seq"] > cursor
    assert out["next"] >= ev["seq"]

    wait_for(lambda: a.status == "idle", what="a idle")
    again = host.invoke("agents", "wait_for_events", since=out["next"], wait_seconds=0.1)
    assert all(e["seq"] > out["next"] for e in again["events"]) and "turn_finished" not in {e["type"] for e in again["events"]}
    assert again["next"] >= out["next"]  # nothing is returned twice
    env.m.send_message(b.id, "hello")
    wait_for(lambda: b.status == "idle" and texts(b, "agent") == ["hello"], what="b turn")
    only_a = host.invoke("agents", "wait_for_events", since=cursor, agent_ids=[a.id], wait_seconds=0)
    assert only_a["events"] and {env.m.event_agent_id(e) for e in only_a["events"]} == {a.id}
    typed = host.invoke("agents", "wait_for_events", since=cursor, types=["transcript"], wait_seconds=0)
    assert typed["events"] and {e["type"] for e in typed["events"]} == {"transcript"}
    assert [e["seq"] for e in typed["events"]] == sorted(e["seq"] for e in typed["events"])

    c0 = env.m.latest_seq()
    creator_post(env, "general", "anyone?")
    msg_events = host.invoke("agents", "wait_for_events", since=c0, wait_seconds=0)["events"]
    assert [e["type"] for e in msg_events] == ["channel_message"] and msg_events[0]["message"]["text"] == "anyone?"
    assert host.invoke("agents", "wait_for_events", since=env.m.latest_seq(), wait_seconds=0.1)["events"] == []


def test_events_poll_endpoint_and_ring_buffer(env) -> None:
    a = make(env, name="poller")
    env.m.send_message(a.id, "hello")
    wait_for(lambda: a.status == "idle" and texts(a, "agent") == ["hello"], what="turn")
    res = get(f"{env.base}/api/events/poll?since=0&types=turn_finished,agent&agent_ids={a.id}")
    assert {e["type"] for e in res["events"]} == {"turn_finished", "agent"} and res["next"] == env.m.latest_seq()
    seqs = [e["seq"] for e in res["events"]]
    assert seqs == sorted(set(seqs))
    assert get(f"{env.base}/api/events/poll?since={res['next']}&types=turn_finished")["events"] == []
    for i in range(2100):  # the ring keeps the newest 2000
        env.m._emit({"type": "noise", "i": i})
    page = get(f"{env.base}/api/events/poll?since=0&types=noise&wait=0")
    assert len(page["events"]) == 500 and page["next"] == page["events"][-1]["seq"]  # truncated: the cursor resumes
    assert len(env.m._events) == 2000


def test_sse_replay_with_since_and_ids(env) -> None:
    a = make(env, name="sse")
    cursor = env.m.latest_seq()
    env.m.send_message(a.id, "hello")
    wait_for(lambda: a.status == "idle" and texts(a, "agent") == ["hello"], what="turn")
    creator_post(env, "general", "replayed")
    parsed = urlparse(env.server)

    def open_stream(path: str):
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=10)
        conn.request("GET", path)
        resp = conn.getresponse()
        assert resp.status == 200
        return conn, resp

    def next_event(resp) -> tuple[int | None, dict]:
        ident = None
        while True:
            line = resp.readline()
            if line.startswith(b"id: "):
                ident = int(line[4:])
            elif line.startswith(b"data: "):
                return ident, json.loads(line[6:])

    conn, resp = open_stream(f"/plugins/agents/api/events?since={cursor}")
    seen = []
    while not any(e["type"] == "channel_message" for _, e in seen):
        seen.append(next_event(resp))
    assert all(ident == e["seq"] and ident > cursor for ident, e in seen)
    assert [e["seq"] for _, e in seen] == sorted({e["seq"] for _, e in seen})  # in order, no duplicates
    assert any(e["type"] == "turn_finished" for _, e in seen)
    msg = seen[-1][1]["message"]
    assert msg["text"] == "replayed" and msg["sender"] == "you" and msg["channel"] == "general"

    creator_post(env, "general", "live")  # then it keeps streaming
    live = next_event(resp)
    while live[1]["type"] != "channel_message":
        live = next_event(resp)
    assert live[1]["message"]["text"] == "live" and live[0] > seen[-1][0]
    conn.close()

    conn, resp = open_stream("/plugins/agents/api/events")  # no `since`: present state first, no replay
    ident, first = next_event(resp)
    assert ident is None and first["type"] == "agent"
    conn.close()


def test_event_shapes_for_the_ui(env) -> None:
    a = make(env, name="shape", channels=["dev"])
    cursor = env.m.latest_seq()
    post(f"{env.base}/api/channels/dev/members", {"agent_id": a.id, "notify": "all"})
    creator_post(env, "dev", "hey")
    post(f"{env.base}/api/channels/dev/delete")
    events = env.m.poll_events(cursor, ["channel_members", "channel_message", "channel_deleted"])["events"]
    assert events[0]["type"] == "channel_members" and events[0]["channel"] == "dev"
    assert events[0]["members"] == [{"handle": "shape", "agent_id": a.id, "notify": "all"}]
    assert [e["type"] for e in events if e["type"] != "channel_members"] == ["channel_message", "channel_deleted"]
    post(f"{env.base}/api/agents/{a.id}/delete")
    assert env.m.poll_events(cursor, ["agent_deleted"])["events"][0]["agent_id"] == a.id


def test_plugin_chat_tools_for_external_clients(env) -> None:
    host = env.host
    a = make(env, name="member")
    created = host.invoke("agents", "chat_create_channel", channel="#Ops", topic="t")
    assert created["name"] == "ops" and created["created"] is True
    res = host.invoke("agents", "add_agent_to_channel", agent_id=a.id, channel="ops", notify="all")
    assert res["members"] == [{"handle": "member", "agent_id": a.id, "notify": "all"}]
    joined = host.invoke("agents", "chat_join", channel="ops", handle="external", description="ext client")
    assert joined["handle"] == "external"
    posted = host.invoke("agents", "chat_post", channel="ops", sender="external", text="@member do it")
    wait_for(lambda: len(users(a)) == 1 and a.status == "idle", what="delivery from an external client")
    assert users(a)[0].startswith("[#ops] external: @member do it")
    assert host.invoke("agents", "chat_read", channel="ops", since_id=0)["messages"][0]["id"] == posted["message"]["id"]
    chans = {c["name"]: c for c in host.invoke("agents", "chat_list_channels")["channels"]}
    assert {m["handle"] for m in chans["ops"]["members"]} == {"member", "external"}
    assert host.invoke("agents", "chat_wait", channel="ops", handle="external", since_id=posted["message"]["id"],
                       timeout_sec=0.1)["timed_out"] is True
    left = host.invoke("agents", "remove_agent_from_channel", agent_id=a.id, channel="ops")
    assert left["removed"] is True and [m["handle"] for m in left["members"]] == ["external"]
    assert host.invoke("agents", "chat_leave", channel="ops", handle="external")["removed"] is True

    notes = host.invoke("agents", "list_notifications", unread_only=True)
    assert notes["notifications"] == []  # a turn answering a channel delivery does not ring the creator's bell
    env.m.notify_creator(a.id, "ping", "question")
    notes = host.invoke("agents", "list_notifications", unread_only=True)
    assert notes["unread"] == len(notes["notifications"]) == 1
    assert host.invoke("agents", "mark_notifications_read", ids=[])["unread"] == 0
    assert host.invoke("agents", "list_notifications")["notifications"] == []
    made = host.invoke("agents", "create_agent", backend="claude", name="viatool", cwd=str(env.work),
                       channels=[{"name": "ops", "notify": "none"}], self_join=True)
    assert made["access"]["self_join"] is True and "ops" in env.m.channels.channels_of(made["id"])
