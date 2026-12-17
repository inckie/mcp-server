"""AgentChat web UI: a handler the host mounts at /plugins/agent_chat/ (REST API, SSE, long-poll wakeup)."""
from __future__ import annotations

import json
import queue
from collections.abc import Iterator
from http import HTTPStatus
from urllib.parse import unquote

from mcp_host.plugins.agent_chat.store import AgentChatStore
from mcp_host.web import WebRequest, render_page

_STYLE = r"""
    .chat-app { display: grid; grid-template-columns: 270px 1fr; height: 100%; overflow: hidden; }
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
    .brand .pill { font-weight: 600; border: 0; background: rgba(61, 220, 132, 0.15); color: var(--green); }
    .brand .pill.offline { background: rgba(245, 185, 66, 0.16); color: var(--amber); }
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
    input, textarea { font-size: 13px; }
    button { font-size: 13px; font-weight: 600; }
    button.ghost { background: transparent; }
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
      height: 100%;
      overflow: hidden;
      min-width: 0;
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
"""

_BODY = r"""
  <div class="chat-app">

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
  </div>
"""

_SCRIPT = r"""
    const state = {
      channels: [],
      activeChannel: "general",
      members: [],
      messages: [],
      unread: {},
      replyTo: null,
      lastRenderedId: 0
    };

    const showToast = MCPHost.toast;
    const escapeHtml = MCPHost.esc;

    function formatBody(text) {
      return escapeHtml(text).replace(/(^|[^a-zA-Z0-9_])(@[a-zA-Z0-9_-]+)/g, '$1<span class="mention">$2</span>');
    }

    const apiJson = (url, opts) => MCPHost.api(url, opts && opts.body ? JSON.parse(opts.body) : undefined);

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
        apiJson(`api/channels/${encodeURIComponent(name)}/messages?limit=150`),
        apiJson(`api/channels/${encodeURIComponent(name)}/members`)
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
      await apiJson(`api/channels/${encodeURIComponent(state.activeChannel)}/messages`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sender, text, reply_to: replyTo })
      });
    }

    function connectSSE() {
      const pill = document.getElementById("connPill");
      const es = new EventSource("api/events");
      es.onopen = () => { pill.textContent = "Live"; pill.className = "pill"; };
      es.onerror = () => { pill.textContent = "Reconnecting"; pill.className = "pill offline"; };
      es.onmessage = async (ev) => {
        if (!ev.data) return;
        const data = JSON.parse(ev.data);
        if (data.type === "channel_created") {
          const chRes = await apiJson("api/channels");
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
            const memRes = await apiJson(`api/channels/${encodeURIComponent(state.activeChannel)}/members`);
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
      await apiJson("api/channels", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ channel: name })
      });
      inp.value = "";
      const chRes = await apiJson("api/channels");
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
      const chRes = await apiJson("api/channels");
      state.channels = chRes.channels || [];
      await switchChannel(state.activeChannel);
      connectSSE();
    })();
  """

def _int(req: WebRequest, name: str, default: int) -> int:
    try:
        return int(req.arg(name, str(default)))
    except ValueError:
        raise ValueError(f"{name} must be an integer") from None


class AgentChatWeb:
    """Slack-like AgentChat UI, REST API, SSE and long-poll wakeup, mounted by the host at /plugins/agent_chat/."""

    def __init__(self, store: AgentChatStore, plugin: str = "agent_chat") -> None:
        self._store = store
        self._plugin = plugin

    def page(self) -> str:
        return render_page("AgentChat", _BODY, style=_STYLE, script=_SCRIPT, plugin=self._plugin)

    def handle(self, req: WebRequest) -> None:
        path = req.path
        store = self._store
        if req.method in ("GET", "HEAD"):
            if path in ("/", "/index.html"):
                req.send_html(self.page())
                return
            if path == "/api/health":
                req.send_json(HTTPStatus.OK, {"ok": True})
                return
            if path == "/api/channels":
                req.send_json(HTTPStatus.OK, {"channels": store.list_channels()})
                return
            if path == "/api/events":
                self._events(req)
                return
            parts = [unquote(p) for p in path.strip("/").split("/") if p]
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "channels":
                ch_name, action = parts[2], parts[3]
                if action == "members":
                    req.send_json(HTTPStatus.OK, {"channel": ch_name, "members": store.list_members(ch_name)})
                    return
                if action == "messages":
                    mention = req.query.get("mention", [None])[0]
                    res = store.read_messages(ch_name, _int(req, "since_id", 0), _int(req, "limit", 100), mention)
                    req.send_json(HTTPStatus.OK, res)
                    return
                if action == "wait":
                    res = store.wait_for_messages(
                        ch_name,
                        req.arg("handle", ""),
                        _int(req, "since_id", 0),
                        _int(req, "timeout", 240),
                        req.arg("only_mentions", "1") != "0",
                    )
                    req.send_json(HTTPStatus.OK, res)
                    return
        elif req.method == "POST":
            body = req.json()
            if path == "/api/channels":
                req.send_json(HTTPStatus.OK, store.create_channel(body.get("channel", ""), body.get("topic", "")))
                return
            parts = [unquote(p) for p in path.strip("/").split("/") if p]
            if len(parts) == 4 and parts[0] == "api" and parts[1] == "channels":
                ch_name, action = parts[2], parts[3]
                if action == "messages":
                    msg = store.post_message(ch_name, body.get("sender", "human"), body.get("text", ""), body.get("reply_to"))
                    req.send_json(HTTPStatus.OK, {"message": msg})
                    return
                if action == "join":
                    res = store.join_channel(ch_name, body.get("handle", ""), body.get("project", ""), body.get("description", ""))
                    req.send_json(HTTPStatus.OK, res)
                    return
        req.not_found()

    def _events(self, req: WebRequest) -> None:
        q = self._store.subscribe_events()

        def gen() -> Iterator[str | None]:
            try:
                while True:
                    try:
                        ev = q.get(timeout=15)
                    except queue.Empty:
                        yield None
                        continue
                    if ev is None:
                        return
                    yield f"data: {json.dumps(ev)}\n\n"
            finally:
                self._store.unsubscribe_events(q)

        req.stream_events(gen())
