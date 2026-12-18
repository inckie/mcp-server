"""Collaboration pods of the agents plugin: threads, Blackboard, providers, agent tools, web API (docs/agents-plugin.md)."""
from __future__ import annotations

import base64
import json
import sqlite3
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import urlopen

import pytest

from mcp_host.plugins.agents.chat_store import AgentChatStore
from mcp_host.plugins.agents.policy import RW, READ, granted_dirs, AccessPolicy, DirGrant
from mcp_host.plugins.agents.providers import (
    AccessDenied,
    External,
    NotFound,
    PodStore,
    Providers,
    ProviderError,
    Reader,
    path_to_file_uri,
    read_slice,
)

from test_agents_chat import call, channel_state, creator_post, users  # noqa: F401
from test_agents_plugin import env, get, make, post, texts, wait_for  # noqa: F401


def web_pod(env, name: str = "lab", goal: str = "Ship it", members: list | None = None) -> dict:
    status, body = post(f"{env.base}/api/channels", {"name": name, "kind": "pod", "goal": goal})
    assert status == 200, body
    for aid in members or []:
        status, body = post(f"{env.base}/api/channels/{name}/members", {"agent_id": aid, "notify": "mentions"})
        assert status == 200, body
    return body


def board_post(env, pod: str = "lab", **body) -> dict:
    status, res = post(f"{env.base}/api/channels/{pod}/board", body)
    assert status == 200, res
    return res["item"]


def raw_get(url: str) -> tuple[int, str, bytes]:
    try:
        with urlopen(url, timeout=10) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()
    except HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read()


# ---- store: pods, threads, migration ---------------------------------------------------------------------

def test_store_pod_threads_and_board(tmp_path) -> None:
    events: list[dict] = []
    store = AgentChatStore(tmp_path / "c.db", on_event=events.append)
    try:
        pod = store.create_channel("Lab", "", "pod", "  Build the **thing**  ", "you")
        assert pod["kind"] == "pod" and pod["goal"] == "Build the **thing**" and pod["created_by"] == "you"
        assert store.create_channel("lab", "", "pod", "new goal")["goal"] == "new goal"  # goal is editable
        store.create_channel("plain")
        with pytest.raises(ValueError, match="not a pod"):
            store.create_channel("plain", "", "pod", "x")
        with pytest.raises(ValueError, match="kind must be"):
            store.create_channel("odd", "", "weird")
        root = store.post_message("lab", "you", "start here")
        r1 = store.post_message("lab", "bob", "first reply", root["id"])
        r2 = store.post_message("lab", "you", "reply to the reply", r1["id"])  # joins the root's thread
        other = store.post_message("lab", "you", "separate")
        assert root["thread_id"] == root["id"] and r1["thread_id"] == root["id"] and r2["thread_id"] == root["id"]
        assert root["reply_count"] == 0 and "reply_count" not in r1  # only roots carry counts
        msgs = {m["id"]: m for m in store.read_messages("lab")["messages"]}
        assert msgs[root["id"]]["reply_count"] == 2 and msgs[root["id"]]["last_reply_at"]
        assert msgs[other["id"]]["reply_count"] == 0
        thread = store.read_messages("lab", thread_id=root["id"])["messages"]
        assert [m["id"] for m in thread] == [root["id"], r1["id"], r2["id"]]
        info = {c["name"]: c for c in store.list_channels()}
        assert info["lab"]["goal"] == "new goal" and info["lab"]["board_count"] == 0 and info["plain"]["kind"] == "channel"

        with pytest.raises(ValueError, match="not a pod"):
            store.add_board_item("plain", "note", "you", note="x")
        with pytest.raises(ValueError, match="needs a title"):
            store.add_board_item("lab", "data", "you", title="t", note="", uri="pod://lab/aaaaaaaa")
        note = store.add_board_item("lab", "note", "bob", note="I claim the parser", tags=["#Parser", "x"], for_=["@you"])
        data = store.add_board_item("lab", "data", "bob", "Result", "CSV, 10 rows", "pod://lab/abcdefgh", "text/csv", 10)
        assert note["tags"] == ["parser", "x"] and note["for"] == ["you"] and note["status"] == "open" and note["thread_id"] is None
        assert [e["type"] for e in events if e["type"].startswith("board")] == ["board_item", "board_item"]
        upd = store.update_board_item(data["id"], "claimed", claimed_by="bob", tags=["z"])
        assert upd["status"] == "claimed" and upd["claimed_by"] == "bob" and upd["tags"] == ["z"]
        assert events[-1]["type"] == "board_item_updated" and events[-1]["item"]["id"] == data["id"]
        assert [i["id"] for i in store.list_board_items("lab", kind="data")["items"]] == [data["id"]]
        assert [i["id"] for i in store.list_board_items("lab", tag="parser")["items"]] == [note["id"]]
        assert [i["id"] for i in store.list_board_items("lab", status="claimed")["items"]] == [data["id"]]
        res = store.list_board_items("lab", since_id=note["id"])
        assert [i["id"] for i in res["items"]] == [data["id"]] and res["last_id"] == data["id"]
        assert store.list_channels()[1]["open_items"] == 2  # open + claimed count as open work
        with pytest.raises(ValueError, match="status must be"):
            store.update_board_item(data["id"], "finished")
        store.delete_channel("lab")
        with pytest.raises(KeyError):
            store.get_board_item(note["id"])
    finally:
        store.close()


def test_old_db_migrates_to_pods_and_threads(tmp_path) -> None:
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE channels (name TEXT PRIMARY KEY, topic TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'channel');
        CREATE TABLE members (channel TEXT NOT NULL, handle TEXT NOT NULL, project TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'online', last_seen TEXT NOT NULL,
            notify TEXT NOT NULL DEFAULT 'mentions', agent_id TEXT NOT NULL DEFAULT '', PRIMARY KEY (channel, handle));
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT NOT NULL, sender TEXT NOT NULL,
            text TEXT NOT NULL, mentions_json TEXT NOT NULL, reply_to INTEGER, created_at TEXT NOT NULL,
            agent_id TEXT NOT NULL DEFAULT '', extra_json TEXT NOT NULL DEFAULT '{}');
        INSERT INTO channels(name, topic, created_at) VALUES ('general', '', '2025-01-01T00:00:00Z'), ('dev', 't', '2025-01-01T00:00:00Z');
        INSERT INTO messages(channel, sender, text, mentions_json, reply_to, created_at) VALUES
            ('dev', 'a', 'root', '[]', NULL, '2025-01-01T00:00:00Z'),
            ('dev', 'b', 'reply', '[]', 1, '2025-01-01T00:00:01Z'),
            ('dev', 'a', 'nested', '[]', 2, '2025-01-01T00:00:02Z'),
            ('dev', 'a', 'other', '[]', NULL, '2025-01-01T00:00:03Z');
        """
    )
    conn.commit()
    conn.close()
    store = AgentChatStore(db)
    try:
        msgs = store.read_messages("dev")["messages"]
        assert [(m["id"], m["thread_id"]) for m in msgs] == [(1, 1), (2, 1), (3, 1), (4, 4)]
        assert msgs[0]["reply_count"] == 2
        assert {c["name"]: (c["kind"], c["goal"], c["created_by"]) for c in store.list_channels()}["dev"] == ("channel", "", "")
        store.create_channel("p", "", "pod", "goal")
        assert store.add_board_item("p", "note", "you", note="hi")["id"] == 1
        assert store.post_message("dev", "a", "later", 3)["thread_id"] == 1
    finally:
        store.close()
    AgentChatStore(db).close()  # migrating twice is harmless


# ---- providers --------------------------------------------------------------------------------------------

def test_pod_store_access_and_limits(tmp_path) -> None:
    pods = PodStore(tmp_path / "pods", max_bytes=16)
    uri = pods.put("lab", b"hello", "text/plain", "ann", "hello.txt")
    pod_dir = tmp_path / "pods" / "lab" / "objects"
    obj = uri.rsplit("/", 1)[1]
    assert (pod_dir / obj).read_bytes() == b"hello"
    meta = json.loads((pod_dir / f"{obj}.json").read_text())
    assert meta["mime"] == "text/plain" and meta["size"] == 5 and meta["author"] == "ann" and len(meta["sha256"]) == 64
    assert meta["created_at"].endswith("Z")
    member = Reader("bob", pods=frozenset({"lab"}))
    creator = Reader("you", creator=True)
    assert pods.resolve(uri, member).read() == b"hello" and pods.resolve(uri, creator).size == 5
    with pytest.raises(AccessDenied, match="Only members"):
        pods.resolve(uri, Reader("eve", pods=frozenset({"other"})))
    with pytest.raises(NotFound):
        pods.resolve("pod://lab/zzzzzzzzzz", member)
    with pytest.raises(ProviderError, match="Not a valid pod URI"):
        pods.resolve("pod://lab/../../etc", member)
    with pytest.raises(ProviderError, match="at most 16 bytes"):
        pods.put("lab", b"x" * 17, "text/plain", "ann")
    with pytest.raises(AccessDenied, match="author"):
        pods.replace(uri, b"nope", member)
    assert pods.replace(uri, b"hello again", Reader("ann", pods=frozenset({"lab"})))["size"] == 11
    assert pods.resolve(uri, member).read() == b"hello again"
    with pytest.raises(AccessDenied):
        pods.delete(uri, member)
    assert pods.delete(uri, creator) is True
    with pytest.raises(NotFound):
        pods.resolve(uri, creator)


def test_registry_file_grants_and_external(tmp_path) -> None:
    reg = Providers(tmp_path / "pods")
    work, other = tmp_path / "work", tmp_path / "other"
    work.mkdir(), other.mkdir()
    (work / "a.txt").write_text("alpha", encoding="utf-8")
    (other / "b.txt").write_text("bravo", encoding="utf-8")
    policy = AccessPolicy(dirs=[DirGrant(str(other), READ)])
    agent = Reader("ann", grants=granted_dirs(policy, str(work)))
    assert reg.resolve(path_to_file_uri(work / "a.txt"), agent).read() == b"alpha"
    assert reg.resolve(path_to_file_uri(other / "b.txt"), agent).mime == "text/plain"
    stranger = Reader("eve", grants=granted_dirs(AccessPolicy(), str(work)))
    with pytest.raises(AccessDenied, match="outside the folders"):
        reg.resolve(path_to_file_uri(other / "b.txt"), stranger)
    assert reg.resolve(path_to_file_uri(other / "b.txt"), Reader("you", creator=True)).size == 5
    with pytest.raises(NotFound):
        reg.resolve(path_to_file_uri(work / "missing.txt"), agent)
    assert agent.may_read(str(other / "b.txt")) and not agent.may_write(str(other / "b.txt")) and agent.may_write(str(work / "x"))
    for uri in ("https://example.com/x", "fluent://thing/1"):
        with pytest.raises(External, match="external reference"):
            reg.resolve(uri, agent)
        assert reg.describe(uri, agent) == {} and reg.is_external(uri)
    # pluggable: a new scheme resolves through the registry
    class Mem:
        def resolve(self, uri, reader):
            p = tmp_path / "mem.bin"
            p.write_bytes(b"\xff\xfe\x00binary")
            from mcp_host.plugins.agents.providers import Resolved
            return Resolved(uri, p, "application/octet-stream", p.stat().st_size)

    reg.register("mem", Mem())
    sl = read_slice(reg.resolve("mem://x", agent))
    assert "base64" in sl and base64.b64decode(sl["base64"]) == b"\xff\xfe\x00binary" and sl["eof"] is True
    uri = reg.mint("lab", "héllo wörld".encode(), "text/plain", "ann")
    part = read_slice(reg.resolve(uri, Reader("you", creator=True)), 0, 2)  # cuts the two-byte é
    assert part["text"] == "h" and part["next_offset"] == 1 and part["eof"] is False


# ---- agents and the pod API ---------------------------------------------------------------------------------

def test_pod_create_state_and_threads_via_api(env) -> None:
    a = make(env, name="ann")
    body = web_pod(env, "lab", "Ship **it**", [a.id])
    assert {"handle": "ann", "agent_id": a.id, "notify": "mentions"} in body["members"]
    lab = channel_state(env, "lab")
    assert lab["kind"] == "pod" and lab["goal"] == "Ship **it**" and lab["created_by"] == "you"
    assert lab["board_count"] == 0 and lab["open_items"] == 0
    assert {m["handle"] for m in lab["members"]} == {"ann", "you"}  # the creator is a member too
    assert channel_state(env, "general")["kind"] == "channel" and channel_state(env, "general")["goal"] == ""
    assert post(f"{env.base}/api/channels", {"name": "lab", "kind": "pod", "goal": "Edited"})[0] == 200  # edit the goal
    assert channel_state(env, "lab")["goal"] == "Edited"
    assert post(f"{env.base}/api/channels", {"name": "general", "kind": "pod"})[0] == 400

    root = creator_post(env, "lab", "kick-off")
    wait_for(lambda: a.status == "idle", what="idle")
    reply = creator_post(env, "lab", "@ann details here", reply_to=root["id"])
    assert reply["thread_id"] == root["id"]
    wait_for(lambda: len(users(a)) == 1 and a.status == "idle", what="thread delivery")
    assert users(a)[0].startswith("[#lab › thread %d] you: @ann details here" % root["id"])
    assert "reply_to=%d" % root["id"] in users(a)[0]
    msgs = get(f"{env.base}/api/channels/lab/messages")["messages"]
    assert next(m for m in msgs if m["id"] == root["id"])["reply_count"] == 1
    creator_post(env, "lab", "elsewhere")
    thread = get(f"{env.base}/api/channels/lab/messages?thread_id={root['id']}")["messages"]
    assert [m["id"] for m in thread] == [root["id"], reply["id"]]
    err, res = call(env, a, "chat_read", channel="lab", thread_id=root["id"])
    assert not err and [m["id"] for m in res["messages"]] == [root["id"], reply["id"]]
    assert [m["text"] for m in get(f"{env.base}/api/channels/lab/messages")["messages"]][-1] == "elsewhere"
    err, _ = call(env, a, "chat_post", channel="lab", text="in thread", reply_to=reply["id"])
    assert not err
    assert get(f"{env.base}/api/channels/lab/messages?thread_id={root['id']}")["messages"][-1]["thread_id"] == root["id"]
    # deleting a pod removes its board and objects
    item = board_post(env, kind="data", title="T", note="n", content="data")
    assert (env.m.channels.providers.pods.root / "lab").exists()
    assert post(f"{env.base}/api/channels/lab/delete", {})[0] == 200
    assert not (env.m.channels.providers.pods.root / "lab").exists() and item["uri"].startswith("pod://lab/")


def test_board_web_api_items_objects_and_comments(env) -> None:
    a = make(env, name="ann")
    web_pod(env, members=[a.id])
    seen = env.m.latest_seq()
    note = board_post(env, kind="note", note="Plan: parse first", tags=["plan"], **{"for": ["ann"]})
    assert note["author"] == "you" and note["for"] == ["ann"] and note["tags"] == ["plan"] and note["uri"] == ""
    data = board_post(env, title="Report", note="Markdown, 12 bytes, for everyone", content="# Hello you", mime="text/markdown",
                      tags=["report"])
    assert data["kind"] == "data" and data["uri"].startswith("pod://lab/") and data["size"] == 11 and data["mime"] == "text/markdown"
    upload = board_post(env, kind="data", note="A PNG-ish blob, 4 bytes", filename="pic.png",
                        content_base64=base64.b64encode(b"\x89PNG").decode())
    assert upload["title"] == "pic.png" and upload["mime"] == "image/png" and upload["size"] == 4
    ref = board_post(env, kind="data", title="Docs", note="external page", uri="https://example.com/doc")
    assert ref["uri"] == "https://example.com/doc" and ref["size"] is None

    board = get(f"{env.base}/api/channels/lab/board")
    assert [i["id"] for i in board["items"]] == [note["id"], data["id"], upload["id"], ref["id"]] and board["last_id"] == ref["id"]
    assert [i["id"] for i in get(f"{env.base}/api/channels/lab/board?kind=note")["items"]] == [note["id"]]
    assert [i["id"] for i in get(f"{env.base}/api/channels/lab/board?tag=report")["items"]] == [data["id"]]
    state = channel_state(env, "lab")
    assert state["board_count"] == 4 and state["open_items"] == 4

    status, ctype, raw = raw_get(f"{env.base}/api/objects?uri={quote(data['uri'])}")
    assert status == 200 and ctype == "text/markdown" and raw == b"# Hello you"
    status, ctype, raw = raw_get(f"{env.base}/api/objects?uri={quote(upload['uri'])}")
    assert (status, ctype, raw) == (200, "image/png", b"\x89PNG")
    assert raw_get(f"{env.base}/api/objects?uri={quote(ref['uri'])}")[0] == 400  # external: not fetched
    assert raw_get(f"{env.base}/api/objects?uri={quote('pod://lab/zzzzzzzzzz')}")[0] == 404
    status, _, raw = raw_get(f"{env.base}/api/objects?uri={quote(env.work.joinpath('a.txt').as_uri())}")
    assert status == 200 and raw == b"alpha"  # the creator may read any file

    status, res = post(f"{env.base}/api/board/{data['id']}/update", {"status": "done", "note": "Final report", "tags": ["x"]})
    assert status == 200 and res["item"]["status"] == "done" and res["item"]["note"] == "Final report" and res["item"]["tags"] == ["x"]
    assert post(f"{env.base}/api/board/{data['id']}/update", {"status": "bogus"})[0] == 400
    assert post(f"{env.base}/api/board/9999/update", {"status": "done"})[0] == 404
    assert channel_state(env, "lab")["open_items"] == 3

    status, res = post(f"{env.base}/api/board/{note['id']}/comment", {"text": "what about tests?"})
    assert status == 200 and res["item"]["thread_id"] == res["message"]["thread_id"] != res["message"]["id"]
    status, res2 = post(f"{env.base}/api/board/{note['id']}/comment", {"text": "and docs"})
    assert res2["message"]["thread_id"] == res["item"]["thread_id"]  # same thread the second time
    thread = get(f"{env.base}/api/channels/lab/messages?thread_id={res['item']['thread_id']}")["messages"]
    assert len(thread) == 3 and thread[0]["text"].startswith("Discussing board item #%d" % note["id"])

    status, res = post(f"{env.base}/api/board/{upload['id']}/delete", {})
    assert status == 200 and res["deleted"] is True
    assert raw_get(f"{env.base}/api/objects?uri={quote(upload['uri'])}")[0] == 404  # its object went with it
    assert [i["id"] for i in get(f"{env.base}/api/channels/lab/board?since_id={data['id']}")["items"]] == [ref["id"]]
    kinds = [e["type"] for e in env.m.poll_events(seen, ["board_item", "board_item_updated", "board_item_deleted"], [], 0)["events"]]
    assert kinds.count("board_item") == 4 and "board_item_updated" in kinds and kinds[-1] == "board_item_deleted"
    assert post(f"{env.base}/api/channels/general/board", {"kind": "note", "note": "x"})[0] == 400  # not a pod
    assert post(f"{env.base}/api/channels/lab/board", {"kind": "data", "title": "t", "note": "n"})[0] == 400  # no source
    assert post(f"{env.base}/api/channels/lab/board", {"kind": "data", "title": "t", "note": "n", "content": "x", "uri": "pod://a/b"})[0] == 400


def test_board_delivery_by_notify_mode_and_for(env) -> None:
    poster = make(env, name="poster")
    men = make(env, name="men")
    every = make(env, name="every")
    quiet = make(env, name="quiet")
    web_pod(env, members=[poster.id, men.id])
    for agent, mode in ((every, "all"), (quiet, "none")):
        assert post(f"{env.base}/api/channels/lab/members", {"agent_id": agent.id, "notify": mode})[0] == 200
    item = board_post(env, kind="data", title="Numbers", note="CSV, 3 rows, for ann", content="1\n2\n3")
    wait_for(lambda: len(users(every)) == 1 and every.status == "idle", what="notify=all gets board items")
    text = users(every)[0]
    assert text.startswith('[#lab board] you posted data #%d "Numbers": CSV, 3 rows, for ann (%s)' % (item["id"], item["uri"]))
    assert "board item %d" % item["id"] in text
    assert users(men) == [] and users(poster) == [] and users(quiet) == []  # mentions mode: not addressed
    # `for` counts as a mention; an @mention in the note too
    note = board_post(env, kind="note", note="please look", **{"for": ["men"]})
    wait_for(lambda: len(users(men)) == 1 and men.status == "idle" and len(users(every)) == 2, what="for-mention")
    assert users(men)[0].startswith("[#lab board] you posted note #%d: please look" % note["id"])
    board_post(env, kind="note", note="@poster ping")
    wait_for(lambda: len(users(poster)) == 1 and poster.status == "idle", what="note mention")
    assert len(users(men)) == 1 and users(quiet) == []
    # status changes are events only
    before = (len(users(every)), len(users(men)))
    assert post(f"{env.base}/api/board/{note['id']}/update", {"status": "done"})[0] == 200
    assert (len(users(every)), len(users(men))) == before
    # an agent's own post is never delivered back to it, others get it per mode
    err, res = call(env, men, "board_post_note", pod="lab", text="done with parsing", for_=["poster"])
    assert not err and res["item"]["author"] == "men" and res["item"]["agent_id"] == men.id
    wait_for(lambda: len(users(poster)) == 2 and len(users(every)) == 4 and poster.status == "idle", what="agent post delivered")
    assert len(users(men)) == 1


def test_agent_board_tools_flow(env) -> None:
    ann = make(env, name="ann")
    bob = make(env, name="bob", dirs=[{"path": str(env.other), "mode": "read"}])
    out = make(env, name="outsider")
    web_pod(env, members=[ann.id, bob.id])
    web_pod(env, "empty", "Nothing here", [])

    err, res = call(env, ann, "pod_list")
    assert not err and [p["name"] for p in res["pods"]] == ["lab"] and res["you"] == "ann"
    assert res["pods"][0]["goal"] == "Ship it" and set(res["pods"][0]["members"]) == {"ann", "bob", "you"}
    assert call(env, out, "pod_list")[1]["pods"] == []
    err, text = call(env, out, "board_read", pod="lab")
    assert err and "not a member of #lab" in text
    err, text = call(env, ann, "board_read", pod="general")
    assert err and "not a member" in text
    err, res = call(env, ann, "board_read", pod="lab")
    assert not err and res["items"] == [] and res["last_id"] == 0

    # content -> pod store; text slices; base64 for binary
    err, res = call(env, ann, "board_post_data", pod="lab", title="Draft", note="Markdown draft, 5 chars, for bob",
                    content="hello", mime="text/markdown", tags=["draft"], for_=["bob"])
    assert not err, res
    item = res["item"]
    assert item["uri"].startswith("pod://lab/") and item["size"] == 5 and item["author"] == "ann" and item["for"] == ["bob"]
    wait_for(lambda: len(users(bob)) == 1 and bob.status == "idle", what="for-delivery to bob")
    err, got = call(env, bob, "board_fetch", uri=item["uri"])
    assert not err and got["text"] == "hello" and got["mime"] == "text/markdown" and got["size"] == 5 and got["eof"] is True
    err, got = call(env, bob, "board_fetch", uri=item["uri"], offset=1, limit=2)
    assert got["text"] == "el" and got["next_offset"] == 3 and got["eof"] is False
    err, text = call(env, out, "board_fetch", uri=item["uri"])
    assert err and "Only members of #lab" in text  # fetch denied for non-members
    err, res = call(env, ann, "board_post_data", pod="lab", title="Blob", note="binary, 3 bytes", mime="application/octet-stream",
                    content=base64.b64encode(b"\xff\x00\x01").decode(), encoding="base64")
    assert not err and res["item"]["size"] == 3
    err, got = call(env, bob, "board_fetch", uri=res["item"]["uri"]); assert not err, got
    assert base64.b64decode(got["base64"]) == b"\xff\x00\x01" and "text" not in got

    # validation
    err, text = call(env, ann, "board_post_data", pod="lab", title="x", note="y")
    assert err and "exactly one of" in text
    err, text = call(env, ann, "board_post_data", pod="lab", title="x", note="y", content="a", uri="https://x.test/")
    assert err and "exactly one of" in text
    err, text = call(env, ann, "board_post_data", pod="lab", title="x", note="", content="a")
    assert err and "needs a title and a note" in text
    err, text = call(env, ann, "board_post_note", pod="lab", text="  ")
    assert err and "needs text" in text
    err, text = call(env, ann, "board_post_data", pod="lab", title="x", note="y", content="a", encoding="base64x")
    assert err and "encoding" in text
    assert len(call(env, ann, "board_read", pod="lab")[1]["items"]) == 2  # nothing orphaned or half-posted
    assert len(list((env.m.channels.providers.pods.root / "lab" / "objects").glob("*.json"))) == 2

    # path: a file within the grants is copied into the pod store; relative paths use the cwd
    err, res = call(env, ann, "board_post_data", pod="lab", title="Alpha", note="text file, 5 bytes, for all", path="a.txt")
    assert not err and res["item"]["uri"].startswith("pod://lab/") and res["item"]["mime"] == "text/plain" and res["item"]["size"] == 5
    err, got = call(env, bob, "board_fetch", uri=res["item"]["uri"])
    assert got["text"] == "alpha"  # bob has no access to ann's folder; the pod copy is readable
    # path outside the grants is denied (ann has only her cwd), a granted read-only folder is fine for reading
    err, text = call(env, ann, "board_post_data", pod="lab", title="B", note="n", path=str(env.other / "b.txt"))
    assert err and "outside the folders" in text
    err, text = call(env, ann, "board_post_data", pod="lab", title="B", note="n", path=str(env.work / ".." / "other" / "b.txt"))
    assert err and "outside the folders" in text
    err, res = call(env, bob, "board_post_data", pod="lab", title="B", note="bravo file, 5 bytes", path=str(env.other / "b.txt"))
    assert not err and res["item"]["size"] == 5
    err, text = call(env, ann, "board_post_data", pod="lab", title="gone", note="n", path="nope.txt")
    assert err and "No such file" in text

    # uri references: file:// is checked against the poster's grants and resolved with the reader's
    b_uri = (env.other / "b.txt").as_uri()
    err, text = call(env, ann, "board_post_data", pod="lab", title="Ref", note="reference", uri=b_uri)
    assert err and "outside the folders" in text
    err, res = call(env, bob, "board_post_data", pod="lab", title="Ref", note="reference to a file in my folder", uri=b_uri)
    assert not err and res["item"]["uri"] == b_uri and res["item"]["size"] == 5
    err, got = call(env, bob, "board_fetch", uri=b_uri)
    assert not err and got["text"] == "bravo"  # with the grant
    err, text = call(env, ann, "board_fetch", uri=b_uri)
    assert err and "outside the folders" in text  # without the grant
    err, res = call(env, ann, "board_post_data", pod="lab", title="Web", note="external page", uri="https://example.com/x")
    assert not err and res["item"]["size"] is None
    err, text = call(env, ann, "board_fetch", uri="https://example.com/x")
    assert err and "external reference" in text
    err, text = call(env, ann, "board_post_data", pod="lab", title="Other", note="n", uri="pod://empty/abcdefgh")
    assert err and "Only members of #empty" in text

    # save_to needs a rw grant
    uri = item["uri"]
    err, text = call(env, bob, "board_fetch", uri=uri, save_to=str(env.other / "saved.txt"))  # read-only grant
    assert err and "outside the folders you may write" in text and not (env.other / "saved.txt").exists()
    err, text = call(env, ann, "board_fetch", uri=uri, save_to=str(env.other / "saved.txt"))
    assert err and "outside the folders you may write" in text
    err, res = call(env, ann, "board_fetch", uri=uri, save_to="out/draft.md")
    assert not err and res["size"] == 5 and (env.work / "out" / "draft.md").read_text() == "hello"
    env.m.set_access(bob.id, dirs=[{"path": str(env.other), "mode": "rw"}])
    err, res = call(env, bob, "board_fetch", uri=uri, save_to=str(env.other / "saved.txt"))
    assert not err and (env.other / "saved.txt").read_text() == "hello"

    # claim / done / conflicts
    err, res = call(env, bob, "board_update", item_id=item["id"], status="claimed")
    assert not err and res["item"]["status"] == "claimed" and res["item"]["claimed_by"] == "bob"
    err, text = call(env, ann, "board_update", item_id=item["id"], status="claimed")  # ann is the author but bob holds it
    assert err and "already claimed by bob" in text
    err, text = call(env, out, "board_update", item_id=item["id"], status="claimed")
    assert err and "not a member" in text
    err, res = call(env, bob, "board_update", item_id=item["id"], note="Reviewed")
    assert not err and res["item"]["note"] == "Reviewed"
    err, res = call(env, ann, "board_update", item_id=item["id"], status="open")  # the author may release it
    assert not err and res["item"]["claimed_by"] == "" and res["item"]["status"] == "open"
    err, res = call(env, ann, "board_update", item_id=item["id"], status="claimed")
    assert not err and res["item"]["claimed_by"] == "ann"
    err, text = call(env, bob, "board_update", item_id=item["id"], status="done")  # not author, not claimer
    assert err and "Only the author" in text
    err, text = call(env, bob, "board_update", item_id=item["id"], note="hijack")
    assert err and "Only the author" in text
    err, text = call(env, ann, "board_update", item_id=item["id"])
    assert err and "Nothing to update" in text
    err, res = call(env, ann, "board_update", item_id=item["id"], status="done", tags=["final"])
    assert not err and res["item"]["status"] == "done" and res["item"]["claimed_by"] == "ann" and res["item"]["tags"] == ["final"]
    err, text = call(env, bob, "board_update", item_id=item["id"], status="claimed")
    assert err and "cannot be claimed" in text
    # a claim on someone else's item: any member may, the creator may override with done/archived
    other = call(env, bob, "board_post_note", pod="lab", text="who wants to test?")[1]["item"]
    assert call(env, ann, "board_update", item_id=other["id"], status="claimed")[1]["item"]["claimed_by"] == "ann"
    status, res = post(f"{env.base}/api/board/{other['id']}/update", {"status": "archived"})
    assert status == 200 and res["item"]["status"] == "archived"
    err, res = call(env, ann, "board_read", pod="lab", status="done")
    assert [i["id"] for i in res["items"]] == [item["id"]]
    err, res = call(env, ann, "board_read", pod="lab", kind="note", tag="")
    assert [i["id"] for i in res["items"]] == [other["id"]]


def test_pod_builtins_policy_and_skill(env) -> None:
    from mcp_host.plugins.agents.skills import BUILTIN_SKILL
    a = make(env, name="ann")
    web_pod(env, members=[a.id])
    env.m.set_access(a.id, builtin=False)
    err, text = call(env, a, "board_read", pod="lab")
    assert err and "not available" in text
    env.m.set_access(a.id, builtin=True)
    assert not call(env, a, "board_read", pod="lab")[0]
    # built-ins are auto-allowed at the hook like the chat ones, even under allow_reads
    env.m.set_access(a.id, approval_mode="ask")
    decision = env.m._precheck(a, "mcp__host__board_post_data", {"path": "/outside/file.txt"}, "")
    assert decision is not None and decision[0] == "allow"  # path args of built-ins are checked by the tool itself
    for needle in ("Pods and the Blackboard", "board_read", "claimed", "board_post_data", "URIs", "thread"):
        assert needle in BUILTIN_SKILL
    assert "pod_create" in env.plugin.skill and "board_list" in env.plugin.skill


# ---- plugin MCP tools ---------------------------------------------------------------------------------------------

def test_plugin_pod_tools(env) -> None:
    host = env.host
    a = make(env, name="ann")
    b = make(env, name="bob")
    cursor = host.invoke("agents", "wait_for_events", since=0)["next"]
    made = host.invoke("agents", "pod_create", name="Crew", goal="Do the thing", members=[a.id, {"agent": "bob", "notify": "all"}])
    assert made["created"] is True and made["pod"] == "crew" and made["goal"] == "Do the thing" and made["kind"] == "pod"
    assert {m["handle"]: m["notify"] for m in made["members"]} == {"ann": "mentions", "bob": "all", "you": "none"}
    again = host.invoke("agents", "pod_create", name="crew", goal="Sharper goal")
    assert again["created"] is False and again["goal"] == "Sharper goal"
    with pytest.raises(KeyError, match="Unknown agent"):
        host.invoke("agents", "pod_create", name="other", goal="g", members=["nobody"])
    with pytest.raises(ValueError, match="not a pod"):
        host.invoke("agents", "pod_create", name="general", goal="x")

    posted = host.invoke("agents", "board_post", pod="crew", sender="orch", kind="data", title="Spec", note="JSON, 8 bytes, for ann",
                         content='{"a": 1}', mime="application/json", tags=["spec"], for_=["ann"])
    item = posted["item"]
    assert item["author"] == "orch" and item["uri"].startswith("pod://crew/") and item["size"] == 8
    wait_for(lambda: len(users(a)) == 1 and a.status == "idle" and len(users(b)) == 1 and b.status == "idle", what="delivery")
    assert users(a)[0].startswith('[#crew board] orch posted data #%d "Spec"' % item["id"])
    listed = host.invoke("agents", "board_list", pod="crew")
    assert [i["id"] for i in listed["items"]] == [item["id"]] and listed["last_id"] == item["id"]
    assert host.invoke("agents", "board_list", pod="crew", kind="note")["items"] == []
    fetched = host.invoke("agents", "board_fetch", uri=item["uri"])
    assert fetched["text"] == '{"a": 1}' and fetched["mime"] == "application/json"
    note = host.invoke("agents", "board_post", pod="crew", sender="orch", kind="note", note="starting")["item"]
    assert host.invoke("agents", "board_update", item_id=note["id"], sender="orch", status="claimed")["item"]["claimed_by"] == "orch"
    with pytest.raises(ValueError, match="already claimed by orch"):
        host.invoke("agents", "board_update", item_id=note["id"], sender="rival", status="claimed")
    with pytest.raises(ValueError, match="Only the author"):
        host.invoke("agents", "board_update", item_id=note["id"], sender="rival", note="x")
    done = host.invoke("agents", "board_update", item_id=note["id"], sender="you", status="done")  # the creator handle
    assert done["item"]["status"] == "done"
    with pytest.raises(ValueError, match="exactly one of"):
        host.invoke("agents", "board_post", pod="crew", sender="orch", kind="data", title="t", note="n")
    with pytest.raises(ValueError, match="external reference"):
        host.invoke("agents", "board_fetch", uri="https://example.com/x")
    events = host.invoke("agents", "wait_for_events", since=cursor, types=["board_item", "board_item_updated"], wait_seconds=0.1)["events"]
    assert [e["type"] for e in events] == ["board_item", "board_item", "board_item_updated", "board_item_updated"]
    assert events[0]["item"]["id"] == item["id"] and events[0]["pod"] == "crew"
    # chat_read of the plugin takes thread_id too
    root = host.invoke("agents", "chat_post", channel="crew", sender="orch", text="root")["message"]
    host.invoke("agents", "chat_post", channel="crew", sender="orch", text="reply", reply_to=root["id"])
    thread = host.invoke("agents", "chat_read", channel="crew", thread_id=root["id"])["messages"]
    assert [m["text"] for m in thread] == ["root", "reply"] and thread[0]["reply_count"] == 1


def test_builtin_schemas_have_no_empty_enum_values():
    """Gemini (Antigravity) rejects a tool list whose enums contain an empty string."""
    from mcp_host.plugins.agents import builtin_tools

    def walk(node):
        if isinstance(node, dict):
            assert "" not in node.get("enum", []), node
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    policy = AccessPolicy(builtin=True, self_join=True)
    for tool in builtin_tools.listed(policy):
        walk(tool["inputSchema"])
