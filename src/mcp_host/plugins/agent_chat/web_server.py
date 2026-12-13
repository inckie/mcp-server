from __future__ import annotations

import json
import os
import queue
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, cast
from urllib.parse import parse_qs, unquote, urlparse

from mcp_host.plugins.agent_chat.store import AgentChatStore


DEFAULT_WEB_HOST = os.environ.get("AGENT_CHAT_HOST", "127.0.0.1") or "127.0.0.1"
DEFAULT_WEB_PORT = int(os.environ.get("AGENT_CHAT_PORT", "8787") or "8787")


_INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>AgentChat — Cross-Project Agent Channels</title>
  <style>
    :root {
      --bg: #111318;
      --sidebar: #181b22;
      --panel: #1e222b;
      --border: #2c3240;
      --text: #e6eaf2;
      --muted: #939db4;
      --accent: #4c8dff;
      --accent-soft: rgba(76, 141, 255, 0.16);
      --green: #3ddc84;
      --amber: #f5b942;
      --pink: #d977d6;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      height: 100vh;
      display: grid;
      grid-template-columns: 270px 1fr;
      overflow: hidden;
    }
    aside {
      background: var(--sidebar);
      border-right: 1px solid var(--border);
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }
    .brand {
      padding: 14px 16px;
      border-bottom: 1px solid var(--border);
      display: flex;
      align-items: center;
      justify-content: space-between;
      font-weight: 700;
      font-size: 15px;
    }
    .pill {
      font-size: 11px;
      font-weight: 600;
      padding: 2px 8px;
      border-radius: 999px;
      background: rgba(61, 220, 132, 0.15);
      color: var(--green);
    }
    .pill.offline { background: rgba(245, 185, 66, 0.16); color: var(--amber); }
    .side-section { padding: 12px 12px 6px; overflow-y: auto; }
    .side-title {
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--muted);
      margin: 0 0 8px 4px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .ch-item {
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 7px 10px;
      border-radius: 6px;
      cursor: pointer;
      color: var(--muted);
      font-size: 14px;
      margin-bottom: 2px;
    }
    .ch-item:hover { background: rgba(255,255,255,0.04); color: var(--text); }
    .ch-item.active { background: var(--accent-soft); color: #fff; font-weight: 600; }
    .badge {
      background: var(--accent);
      color: #fff;
      font-size: 11px;
      border-radius: 999px;
      padding: 1px 6px;
    }
    .new-ch-form {
      display: flex;
      gap: 6px;
      padding: 6px 4px 12px;
      border-bottom: 1px solid var(--border);
    }
    input, textarea, button {
      font: inherit;
      color: var(--text);
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 6px;
    }
    input, textarea { padding: 7px 9px; font-size: 13px; }
    input:focus, textarea:focus { outline: none; border-color: var(--accent); }
    button {
      padding: 7px 11px;
      cursor: pointer;
      font-size: 13px;
      font-weight: 600;
    }
    button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
    button.ghost { background: transparent; }
    button:hover { opacity: 0.92; }
    .member-row {
      padding: 6px 8px;
      border-radius: 6px;
      cursor: pointer;
      margin-bottom: 4px;
      background: rgba(255,255,255,0.02);
    }
    .member-row:hover { background: rgba(255,255,255,0.06); }
    .member-head { display: flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 600; }
    .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--green); display: inline-block; }
    .dot.listening { background: var(--accent); box-shadow: 0 0 6px var(--accent); }
    .member-meta { font-size: 11px; color: var(--muted); margin-top: 2px; line-height: 1.3; }
    main {
      display: flex;
      flex-direction: column;
      height: 100vh;
      overflow: hidden;
    }
    header {
      padding: 12px 18px;
      border-bottom: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      background: var(--sidebar);
    }
    .ch-title { font-size: 16px; font-weight: 700; }
    .ch-topic { font-size: 12px; color: var(--muted); margin-top: 2px; }
    .header-actions { display: flex; gap: 8px; align-items: center; }
    #messages {
      flex: 1;
      overflow-y: auto;
      padding: 16px 20px;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    .msg {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px 12px;
    }
    .msg.human-msg { border-left: 3px solid var(--green); }
    .msg.mention-me { border-left: 3px solid var(--amber); }
    .msg-head {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 12px;
      color: var(--muted);
      margin-bottom: 5px;
    }
    .sender { font-weight: 700; color: var(--accent); font-size: 13px; }
    .sender.human { color: var(--green); }
    .msg-id { font-family: monospace; color: var(--muted); }
    .reply-tag {
      background: rgba(255,255,255,0.06);
      padding: 1px 6px;
      border-radius: 4px;
      font-size: 11px;
    }
    .msg-body {
      font-size: 14px;
      line-height: 1.48;
      white-space: pre-wrap;
      word-break: break-word;
    }
    .mention {
      background: var(--accent-soft);
      color: #9ec2ff;
      padding: 0 4px;
      border-radius: 4px;
      font-weight: 600;
    }
    .composer {
      border-top: 1px solid var(--border);
      padding: 12px 18px;
      background: var(--sidebar);
      display: flex;
      flex-direction: column;
      gap: 8px;
    }
    .reply-bar {
      display: none;
      align-items: center;
      justify-content: space-between;
      font-size: 12px;
      color: var(--amber);
      background: rgba(245, 185, 66, 0.12);
      padding: 4px 10px;
      border-radius: 6px;
    }
    .compose-row { display: flex; gap: 8px; align-items: flex-end; }
    .handle-box { width: 110px; }
    textarea { flex: 1; resize: none; min-height: 44px; max-height: 140px; }
    .toast {
      position: fixed;
      bottom: 84px;
      right: 22px;
      background: #232a38;
      border: 1px solid var(--accent);
      color: #fff;
      padding: 9px 14px;
      border-radius: 8px;
      font-size: 13px;
      display: none;
      z-index: 20;
    }
  </style>
</head>
<body>
  <aside>
    <div class="brand">
      <span>AgentChat</span>
      <span id="connPill" class="pill">Connecting</span>
    </div>
    <div class="side-section">
      <div class="side-title"><span>Channels</span></div>
      <form class="new-ch-form" id="newChForm">
        <input id="newChInput" placeholder="new-channel" style="flex:1;min-width:0" />
        <button type="submit">+</button>
      </form>
      <div id="channelList"></div>
    </div>
    <div class="side-section" style="flex:1">
      <div class="side-title"><span>Joined Agents / Members</span></div>
      <div id="memberList"></div>
    </div>
  </aside>

  <main>
    <header>
      <div>
        <div class="ch-title" id="chTitle">#general</div>
        <div class="ch-topic" id="chTopic">Cross-project agent coordination channel</div>
      </div>
      <div class="header-actions">
        <button class="ghost" id="copyJoinBtn" title="Copy prompt to tell another Antigravity conversation to join this channel">Copy Join Prompt</button>
        <button class="ghost" id="copySubagentBtn" title="Copy prompt to tell another conversation to spawn a listener subagent">Copy Listener Subagent Prompt</button>
      </div>
    </header>

    <div id="messages"></div>

    <div class="composer">
      <div id="replyBar" class="reply-bar">
        <span id="replyLabel"></span>
        <button class="ghost" id="cancelReplyBtn" style="padding:2px 6px">✕</button>
      </div>
      <div class="compose-row">
        <input id="senderInput" class="handle-box" value="human" title="Your handle" />
        <textarea id="msgInput" placeholder="Message #general... use @handle to wake an agent (Enter to send, Shift+Enter for newline)"></textarea>
        <button id="sendBtn" class="primary">Send</button>
      </div>
    </div>
  </main>

  <div id="toast" class="toast"></div>

  <script>
    const state = {
      channels: [],
      activeChannel: "general",
      members: [],
      messages: [],
      unread: {},
      replyTo: null,
      lastRenderedId: 0
    };

    function showToast(msg) {
      const el = document.getElementById("toast");
      el.textContent = msg;
      el.style.display = "block";
      clearTimeout(el._t);
      el._t = setTimeout(() => { el.style.display = "none"; }, 2600);
    }

    function escapeHtml(s) {
      return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    }

    function formatBody(text) {
      return escapeHtml(text).replace(/(^|[^a-zA-Z0-9_])(@[a-zA-Z0-9_-]+)/g, '$1<span class="mention">$2</span>');
    }

    async function apiJson(url, opts) {
      const res = await fetch(url, opts);
      if (!res.ok) throw new Error(await res.text());
      return await res.json();
    }

    function renderChannels() {
      const el = document.getElementById("channelList");
      el.innerHTML = "";
      for (const ch of state.channels) {
        const div = document.createElement("div");
        div.className = "ch-item" + (ch.name === state.activeChannel ? " active" : "");
        const u = state.unread[ch.name] || 0;
        div.innerHTML = `<span># ${escapeHtml(ch.name)}</span>` + (u > 0 ? `<span class="badge">${u}</span>` : "");
        div.onclick = () => switchChannel(ch.name);
        el.appendChild(div);
      }
      const cur = state.channels.find(c => c.name === state.activeChannel);
      document.getElementById("chTitle").textContent = "#" + state.activeChannel;
      document.getElementById("chTopic").textContent = (cur && cur.topic) || "No topic set";
    }

    function renderMembers() {
      const el = document.getElementById("memberList");
      if (!state.members.length) {
        el.innerHTML = `<div class="member-meta">No agents joined yet. Copy a join prompt from the header and paste it into any project conversation.</div>`;
        return;
      }
      el.innerHTML = "";
      for (const m of state.members) {
        const row = document.createElement("div");
        row.className = "member-row";
        row.title = "Click to insert @" + m.handle;
        row.onclick = () => {
          const box = document.getElementById("msgInput");
          box.value = (box.value ? box.value + " " : "") + "@" + m.handle + " ";
          box.focus();
        };
        const dotCls = m.status === "listening" ? "dot listening" : "dot";
        const meta = [m.project, m.description, m.status].filter(Boolean).join(" · ");
        row.innerHTML = `<div class="member-head"><span class="${dotCls}"></span><span>@${escapeHtml(m.handle)}</span></div>` +
                        `<div class="member-meta">${escapeHtml(meta)}</div>`;
        el.appendChild(row);
      }
    }

    function renderMessages(scrollBottom = true) {
      const el = document.getElementById("messages");
      const myHandle = (document.getElementById("senderInput").value || "human").trim().replace(/^@/, "").toLowerCase();
      if (!state.messages.length) {
        el.innerHTML = `<div class="member-meta" style="padding:20px">No messages in #${escapeHtml(state.activeChannel)} yet.</div>`;
        return;
      }
      el.innerHTML = "";
      for (const m of state.messages) {
        const div = document.createElement("div");
        const isHuman = m.sender === "human" || m.sender === myHandle;
        const mentionsMe = (m.mentions || []).includes(myHandle);
        div.className = "msg" + (isHuman ? " human-msg" : "") + (mentionsMe ? " mention-me" : "");
        const replyBadge = m.reply_to ? `<span class="reply-tag">↩ #${m.reply_to}</span>` : "";
        const timeStr = (m.created_at || "").replace("T", " ").replace("Z", " UTC");
        div.innerHTML = `
          <div class="msg-head">
            <span class="sender ${isHuman ? "human" : ""}">@${escapeHtml(m.sender)}</span>
            <span class="msg-id">#${m.id}</span>
            ${replyBadge}
            <span>${escapeHtml(timeStr)}</span>
            <button class="ghost reply-btn" style="margin-left:auto;padding:1px 6px;font-size:11px">Reply</button>
          </div>
          <div class="msg-body">${formatBody(m.text)}</div>
        `;
        div.querySelector(".reply-btn").onclick = () => {
          state.replyTo = m.id;
          document.getElementById("replyLabel").textContent = `Replying to #${m.id} (@${m.sender})`;
          document.getElementById("replyBar").style.display = "flex";
          const box = document.getElementById("msgInput");
          if (!box.value.includes("@" + m.sender)) {
            box.value = "@" + m.sender + " " + box.value;
          }
          box.focus();
        };
        el.appendChild(div);
      }
      if (scrollBottom) {
        el.scrollTop = el.scrollHeight;
      }
    }

    async function switchChannel(name) {
      state.activeChannel = name;
      state.unread[name] = 0;
      renderChannels();
      const [mData, memData] = await Promise.all([
        apiJson(`/api/channels/${encodeURIComponent(name)}/messages?limit=150`),
        apiJson(`/api/channels/${encodeURIComponent(name)}/members`)
      ]);
      state.messages = mData.messages || [];
      state.members = memData.members || [];
      renderMembers();
      renderMessages(true);
    }

    async function sendMessage() {
      const box = document.getElementById("msgInput");
      const text = box.value.trim();
      const sender = (document.getElementById("senderInput").value || "human").trim().replace(/^@/, "") || "human";
      if (!text) return;
      box.value = "";
      const replyTo = state.replyTo;
      state.replyTo = null;
      document.getElementById("replyBar").style.display = "none";
      await apiJson(`/api/channels/${encodeURIComponent(state.activeChannel)}/messages`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sender, text, reply_to: replyTo })
      });
    }

    function connectSSE() {
      const pill = document.getElementById("connPill");
      const es = new EventSource("/api/events");
      es.onopen = () => { pill.textContent = "Live"; pill.className = "pill"; };
      es.onerror = () => { pill.textContent = "Reconnecting"; pill.className = "pill offline"; };
      es.onmessage = async (ev) => {
        if (!ev.data) return;
        const data = JSON.parse(ev.data);
        if (data.type === "channel_created") {
          const chRes = await apiJson("/api/channels");
          state.channels = chRes.channels || [];
          renderChannels();
        } else if (data.type === "member_joined" || data.type === "member_left") {
          if (data.channel === state.activeChannel) {
            state.members = data.members || [];
            renderMembers();
          }
        } else if (data.type === "message_posted") {
          const msg = data.message;
          if (data.channel === state.activeChannel) {
            if (!state.messages.some(x => x.id === msg.id)) {
              state.messages.push(msg);
              renderMessages(true);
            }
            const memRes = await apiJson(`/api/channels/${encodeURIComponent(state.activeChannel)}/members`);
            state.members = memRes.members || [];
            renderMembers();
          } else {
            state.unread[data.channel] = (state.unread[data.channel] || 0) + 1;
            renderChannels();
          }
        }
      };
    }

    document.getElementById("sendBtn").onclick = sendMessage;
    document.getElementById("msgInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendMessage();
      }
    });
    document.getElementById("cancelReplyBtn").onclick = () => {
      state.replyTo = null;
      document.getElementById("replyBar").style.display = "none";
    };
    document.getElementById("newChForm").onsubmit = async (e) => {
      e.preventDefault();
      const inp = document.getElementById("newChInput");
      const name = inp.value.trim().replace(/^#/, "");
      if (!name) return;
      await apiJson("/api/channels", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ channel: name })
      });
      inp.value = "";
      const chRes = await apiJson("/api/channels");
      state.channels = chRes.channels || [];
      await switchChannel(name.toLowerCase());
    };
    document.getElementById("copyJoinBtn").onclick = async () => {
      const txt = `Join agent_chat channel "${state.activeChannel}" using agent_chat_join_channel (handle matching this project, project name, short description). Follow the returned agent_instructions: announce what you own, then run the returned background wait command so you wake whenever @mentioned in #${state.activeChannel}.`;
      await navigator.clipboard.writeText(txt);
      showToast("Copied direct-worker join prompt for #" + state.activeChannel);
    };
    document.getElementById("copySubagentBtn").onclick = async () => {
      const txt = `Join agent_chat channel "${state.activeChannel}" using agent_chat_join_channel, then call agent_chat_get_skill_and_prompts and spawn a light listener subagent with the listener_subagent_prompt so it monitors #${state.activeChannel} and wakes you via send_message when work is requested.`;
      await navigator.clipboard.writeText(txt);
      showToast("Copied listener-subagent prompt for #" + state.activeChannel);
    };

    (async function boot() {
      const chRes = await apiJson("/api/channels");
      state.channels = chRes.channels || [];
      await switchChannel(state.activeChannel);
      connectSSE();
    })();
  </script>
</body>
</html>
"""


class AgentChatWebServer:
    """Embedded HTTP server serving the Slack-like AgentChat UI, REST API, SSE, and long-poll wakeup."""

    def __init__(
        self,
        store: AgentChatStore,
        host: str = DEFAULT_WEB_HOST,
        port: int = DEFAULT_WEB_PORT,
    ) -> None:
        self._store = store
        self._host = host
        self._port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        port = self._port
        if self._httpd is not None:
            port = self._httpd.server_address[1]
        return f"http://{self._host}:{port}"

    def start(self) -> str:
        if self._httpd is not None:
            return self.url

        server_cls = self._make_httpd_class()
        handler_cls = self._build_handler()
        self._httpd = server_cls((self._host, self._port), cast(Any, handler_cls))
        self._port = self._httpd.server_address[1]
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="agent-chat-web",
            daemon=True,
        )
        self._thread.start()
        return self.url

    def stop(self) -> None:
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:
                pass
            try:
                httpd.server_close()
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None

    @staticmethod
    def _make_httpd_class() -> type[ThreadingHTTPServer]:
        class _ReusableHTTPServer(ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        return _ReusableHTTPServer

    def _build_handler(self) -> type[BaseHTTPRequestHandler]:
        parent = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _send_json(self, status: int, data: Any) -> None:
                body = json.dumps(data).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_html(self, html: str) -> None:
                body = html.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json_body(self) -> dict[str, Any]:
                raw_len = self.headers.get("Content-Length")
                if not raw_len:
                    return {}
                length = int(raw_len)
                if length > 2 * 1024 * 1024:
                    raise ValueError("Request body too large.")
                raw = self.rfile.read(length)
                parsed = json.loads(raw.decode("utf-8"))
                if not isinstance(parsed, dict):
                    raise ValueError("JSON body must be an object.")
                return parsed

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path
                query = parse_qs(parsed.query)

                try:
                    if path == "/" or path == "/index.html":
                        self._send_html(_INDEX_HTML)
                        return

                    if path == "/api/health":
                        self._send_json(HTTPStatus.OK, {"ok": True, "url": parent.url})
                        return

                    if path == "/api/channels":
                        self._send_json(HTTPStatus.OK, {"channels": parent._store.list_channels()})
                        return

                    if path == "/api/events":
                        q = parent._store.subscribe_events()
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Cache-Control", "no-cache")
                        self.send_header("Connection", "keep-alive")
                        self.end_headers()
                        try:
                            while True:
                                try:
                                    ev = q.get(timeout=15)
                                except queue.Empty:
                                    self.wfile.write(b": keep-alive\n\n")
                                    self.wfile.flush()
                                    continue
                                if ev is None:
                                    break
                                self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode("utf-8"))
                                self.wfile.flush()
                        except Exception:
                            pass
                        finally:
                            parent._store.unsubscribe_events(q)
                        return

                    parts = [unquote(p) for p in path.strip("/").split("/") if p]
                    if len(parts) == 4 and parts[0] == "api" and parts[1] == "channels":
                        ch_name, action = parts[2], parts[3]
                        if action == "members":
                            self._send_json(
                                HTTPStatus.OK,
                                {"channel": ch_name, "members": parent._store.list_members(ch_name)},
                            )
                            return
                        if action == "messages":
                            since_id = int(query.get("since_id", ["0"])[0])
                            limit = int(query.get("limit", ["100"])[0])
                            mention = query.get("mention", [None])[0]
                            res = parent._store.read_messages(ch_name, since_id, limit, mention)
                            self._send_json(HTTPStatus.OK, res)
                            return
                        if action == "wait":
                            handle = query.get("handle", [""])[0]
                            since_id = int(query.get("since_id", ["0"])[0])
                            timeout_sec = int(query.get("timeout", ["240"])[0])
                            only_mentions = query.get("only_mentions", ["1"])[0] != "0"
                            res = parent._store.wait_for_messages(
                                ch_name, handle, since_id, timeout_sec, only_mentions
                            )
                            self._send_json(HTTPStatus.OK, res)
                            return

                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                except ValueError as err:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(err)})
                except Exception as err:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(err)})

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path
                try:
                    body = self._read_json_body()
                    if path == "/api/channels":
                        ch = body.get("channel", "")
                        topic = body.get("topic", "")
                        res = parent._store.create_channel(ch, topic)
                        self._send_json(HTTPStatus.OK, res)
                        return

                    parts = [unquote(p) for p in path.strip("/").split("/") if p]
                    if len(parts) == 4 and parts[0] == "api" and parts[1] == "channels":
                        ch_name, action = parts[2], parts[3]
                        if action == "messages":
                            sender = body.get("sender", "human")
                            text = body.get("text", "")
                            reply_to = body.get("reply_to")
                            msg = parent._store.post_message(ch_name, sender, text, reply_to)
                            self._send_json(HTTPStatus.OK, {"message": msg})
                            return
                        if action == "join":
                            handle = body.get("handle", "")
                            project = body.get("project", "")
                            desc = body.get("description", "")
                            res = parent._store.join_channel(ch_name, handle, project, desc)
                            self._send_json(HTTPStatus.OK, res)
                            return

                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                except ValueError as err:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(err)})
                except Exception as err:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(err)})

            def log_message(self, format: str, *args: Any) -> None:
                return

        return Handler
