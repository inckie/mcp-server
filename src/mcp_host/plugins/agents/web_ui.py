"""Browser UI for the agents plugin: a control room for coding agents and their channels.

Served at /plugins/agents/. All fetch paths are relative to that page. See docs/agents-plugin.md
for the API and data shapes this page consumes.
"""
from __future__ import annotations

from mcp_host.web import render_page

_STYLE = r"""
  .ag-app { display:grid; grid-template-columns: 290px minmax(0,1fr) 330px; height:100%; min-height:0; }
  .ag-col { min-height:0; overflow:auto; padding:12px; border-right:1px solid var(--border); }
  .ag-col:last-child { border-right:none; }
  .ag-col.center { display:flex; flex-direction:column; padding:0; overflow:hidden; }
  h2.ag-h { margin:0 0 10px; font-size:12px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); display:flex; align-items:center; gap:8px; }
  h2.ag-h .sp { flex:1; }
  .live { font-size:11px; text-transform:none; letter-spacing:0; }
  .live::before { content:""; display:inline-block; width:8px; height:8px; border-radius:50%; background:var(--green); margin-right:5px; }
  .live.off { color:var(--red); }
  .live.off::before { background:var(--red); }
  .muted { color:var(--muted); }
  .small { font-size:12px; }
  .row { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
  .grow { flex:1; min-width:0; }
  .ellip { white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
  button.sm { padding:2px 8px; font-size:12px; }
  button.warn { border-color:var(--amber); color:var(--amber); }
  button.bad { border-color:var(--red); color:var(--red); }
  [hidden] { display:none !important; }
  .view { display:flex; flex-direction:column; flex:1; min-height:0; }

  /* agent cards */
  .card { border:1px solid var(--border); border-radius:8px; padding:9px 10px; margin-bottom:8px; cursor:pointer; background:var(--panel); position:relative; }
  .card:hover { border-color:var(--accent); }
  .card.sel { border-color:var(--accent); background:var(--accent-soft); }
  .card .top { display:flex; align-items:center; gap:6px; }
  .card .name { font-weight:600; }
  .card .line { margin-top:4px; font-size:12px; }
  .card .task { font-size:12px; color:var(--muted); }
  .badge { display:inline-block; padding:0 7px; border-radius:999px; font-size:11px; border:1px solid var(--border); color:var(--muted); }
  .badge.red { background:var(--red); border-color:var(--red); color:var(--on-red); font-weight:700; }
  .st { display:inline-block; padding:1px 9px; border-radius:999px; font-size:11px; border:1px solid var(--border); color:var(--muted); white-space:nowrap; }
  .st.idle { color:var(--green); border-color:var(--green); background:var(--green-soft); }
  .st.working { color:var(--accent); border-color:var(--accent); background:var(--accent-soft); animation:pulse 1.6s ease-in-out infinite; }
  .st.waiting_approval { color:var(--amber); border-color:var(--amber); background:var(--amber-soft); }
  .st.error { color:var(--red); border-color:var(--red); background:var(--red-soft); }
  @keyframes pulse { 50% { opacity:.55; } }
  .spin { display:inline-block; width:11px; height:11px; border:2px solid var(--border); border-top-color:var(--accent); border-radius:50%; animation:rot .8s linear infinite; vertical-align:-2px; margin-right:6px; }
  @keyframes rot { to { transform:rotate(360deg); } }
  #list-toggle { display:none; }

  /* channel list, bell, notifications */
  .chrow { display:flex; align-items:center; gap:6px; padding:5px 9px; border-radius:6px; cursor:pointer; border:1px solid transparent; }
  .chrow:hover { border-color:var(--accent); }
  .chrow.sel { background:var(--accent-soft); border-color:var(--accent); }
  .chrow.unread { font-weight:700; }
  button.bell { position:relative; padding:1px 7px; }
  button.bell .badge { position:absolute; top:-6px; right:-6px; padding:0 5px; font-size:10px; }
  #np { position:fixed; top:calc(var(--host-nav-h) + 8px); left:12px; width:min(390px,94vw); max-height:72vh; display:flex; flex-direction:column; background:var(--panel); border:1px solid var(--border); border-radius:10px; box-shadow:var(--shadow); z-index:50; }
  .np-h, .np-f { padding:8px 12px; display:flex; align-items:center; gap:8px; }
  .np-h { border-bottom:1px solid var(--border); }
  .np-f { border-top:1px solid var(--border); }
  #np-list { overflow:auto; flex:1; min-height:60px; }
  .nt { padding:8px 12px; border-bottom:1px solid var(--border); cursor:pointer; border-left:3px solid transparent; }
  .nt:hover { background:var(--accent-soft); }
  .nt .tx { font-size:13px; overflow-wrap:anywhere; display:-webkit-box; -webkit-line-clamp:4; -webkit-box-orient:vertical; overflow:hidden; }
  .nt.info { color:var(--muted); }
  .nt.question { border-left-color:var(--amber); }
  .nt.blocker { border-left-color:var(--red); background:var(--red-soft); }
  .nt.read { opacity:.62; }
  .nt:not(.read) .nm { font-weight:700; }
  .u-question { color:var(--amber); } .u-blocker { color:var(--red); } .u-info { color:var(--muted); }

  /* chat */
  .chat-head { padding:10px 14px; border-bottom:1px solid var(--border); display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
  .chat-head .title { font-weight:700; font-size:15px; }
  #tr { flex:1; min-height:0; overflow:auto; padding:14px; }
  .msg { max-width:80%; margin:6px 0; padding:8px 12px; border-radius:12px; word-wrap:break-word; overflow-wrap:anywhere; }
  .msg.user { margin-left:auto; background:var(--accent); color:var(--on-accent); border-bottom-right-radius:3px; white-space:pre-wrap; }
  .msg.agent { background:var(--panel); border:1px solid var(--border); border-bottom-left-radius:3px; }
  .msg.agent pre { margin:6px 0; }
  .msg code.i { background:var(--pre-bg); padding:0 4px; border-radius:4px; font-size:12px; }
  .thought { margin:4px 0; color:var(--muted); font-size:12px; font-style:italic; cursor:pointer; }
  .thought .body { white-space:pre-wrap; margin-top:4px; padding-left:10px; border-left:2px solid var(--border); }
  .tool { margin:4px 0; border:1px solid var(--border); border-radius:6px; padding:4px 8px; font-size:12px; background:var(--panel); }
  .tool .hd { display:flex; align-items:center; gap:8px; cursor:pointer; }
  .tool .ic { width:16px; text-align:center; color:var(--muted); font-family:ui-monospace,Consolas,monospace; }
  .tool .ti { flex:1; min-width:0; }
  .tool .loc { color:var(--muted); font-size:11px; margin-left:24px; }
  .tool pre { margin-top:6px; max-height:220px; white-space:pre-wrap; word-break:break-all; }
  .chip { padding:0 7px; border-radius:999px; font-size:11px; border:1px solid var(--border); color:var(--muted); }
  .chip.in_progress { color:var(--accent); border-color:var(--accent); }
  .chip.completed { color:var(--green); border-color:var(--green); }
  .chip.failed { color:var(--red); border-color:var(--red); }
  .plan { margin:6px 0; border:1px dashed var(--border); border-radius:8px; padding:6px 10px; font-size:12px; }
  .plan div.e { padding:1px 0; }
  .plan .e.completed { color:var(--muted); text-decoration:line-through; }
  .plan .e.in_progress { color:var(--accent); font-weight:600; }
  .sys { text-align:center; color:var(--muted); font-size:12px; margin:8px 0; }
  .statusbar { padding:6px 14px; border-top:1px solid var(--border); background:var(--sidebar); font-size:12px; min-height:30px; display:flex; align-items:center; }
  .approvals { padding:0 14px; }
  .appr { border:2px solid var(--amber); background:var(--amber-soft); border-radius:8px; padding:10px; margin:8px 0; }
  .appr .tn { font-weight:700; color:var(--amber); }
  .appr pre { margin:6px 0; max-height:140px; white-space:pre-wrap; word-break:break-all; }
  .appr input.pat { flex:1; min-width:140px; }
  .composer { padding:10px 14px; border-top:1px solid var(--border); background:var(--sidebar); }
  .composer textarea { width:100%; resize:vertical; min-height:44px; max-height:200px; }
  .composer.rel { position:relative; }
  .queued { display:flex; gap:6px; flex-wrap:wrap; margin-bottom:6px; }
  .queued .chip { color:var(--amber); border-color:var(--amber); max-width:260px; }

  /* channel view */
  .av { display:inline-flex; align-items:center; justify-content:center; width:22px; height:22px; border-radius:50%; font-size:11px; font-weight:700; color:#fff; flex:none; }
  .chipm { display:inline-flex; align-items:center; gap:5px; padding:1px 8px 1px 2px; border:1px solid var(--border); border-radius:999px; font-size:12px; }
  .chipm[data-agent] { cursor:pointer; }
  .chipm[data-agent]:hover { border-color:var(--accent); }
  #cm-list { flex:1; min-height:0; overflow:auto; padding:10px 14px; }
  .cm { margin:0 0 10px; }
  .cm .cm-h { display:flex; align-items:center; gap:7px; font-size:12px; }
  .cm .who { font-weight:700; }
  .cm .who.me { color:var(--accent); }
  .cm a.who, .cm a.act { cursor:pointer; }
  .cm a.who:hover { text-decoration:underline; }
  .cm .cm-t { margin:2px 0 0 29px; overflow-wrap:anywhere; }
  .cm .cm-t pre { margin:6px 0; }
  .cm .quote { margin:3px 0 0 29px; font-size:12px; color:var(--muted); border-left:2px solid var(--border); padding-left:8px; }
  .cm a.act { opacity:0; margin-left:auto; }
  .cm:hover a.act { opacity:1; }
  .cm code.i { background:var(--pre-bg); padding:0 4px; border-radius:4px; font-size:12px; }
  .mention { color:var(--accent); background:var(--accent-soft); border-radius:4px; padding:0 3px; }
  .mention.me { color:var(--amber); background:var(--amber-soft); font-weight:700; }
  #mpop { position:absolute; left:14px; bottom:calc(100% - 6px); min-width:160px; max-height:180px; overflow:auto; background:var(--panel); border:1px solid var(--border); border-radius:8px; box-shadow:var(--shadow); z-index:20; }
  #mpop div { padding:4px 10px; cursor:pointer; font-size:13px; }
  #mpop div.on, #mpop div:hover { background:var(--accent-soft); }
  .mrow { border:1px solid var(--border); border-radius:6px; padding:6px 8px; margin-bottom:6px; }
  .mrow .top { display:flex; align-items:center; gap:6px; }
  .mrow select, .ach select { padding:2px 6px; font-size:12px; }
  .ach { display:flex; align-items:center; gap:6px; margin-bottom:5px; }

  /* access */
  .acc h3 { margin:12px 0 6px; font-size:12px; color:var(--muted); text-transform:uppercase; letter-spacing:.05em; }
  .acc .grp { border:1px solid var(--border); border-radius:6px; padding:6px 8px; margin-bottom:6px; }
  .acc .grp .gh { display:flex; align-items:center; gap:6px; font-weight:600; }
  .acc details.grp > summary { cursor:pointer; display:flex; align-items:center; gap:6px; font-weight:600; list-style:none; }
  .acc details.grp > summary::-webkit-details-marker { display:none; }
  .acc details.grp > summary::before { content:"\25B8"; color:var(--muted); width:10px; }
  .acc details.grp[open] > summary::before { content:"\25BE"; }
  .acc details.grp > summary .cnt { margin-left:auto; }
  .acc details.grp[open] > summary { margin-bottom:3px; }
  .acc .hint { margin:6px 0 4px; }
  .chat-head select.cfg { padding:1px 4px; font-size:12px; max-width:160px; }
  #n-opts .optdesc { margin:2px 0 0; }
  a.refresh { cursor:pointer; margin-left:6px; text-decoration:none; }
  .acc label.t { display:flex; align-items:flex-start; gap:6px; font-size:12px; padding:1px 0 1px 4px; }
  .acc label.t span { overflow-wrap:anywhere; }
  .acc .dir { display:flex; gap:6px; align-items:center; margin-bottom:5px; }
  .acc .dir code { flex:1; min-width:0; overflow-wrap:anywhere; font-size:12px; }
  .acc select, .acc input[type=text] { padding:2px 6px; font-size:12px; }
  .acc input[type=checkbox] { padding:0; }
  table.rules { font-size:12px; }
  table.rules td, table.rules th { padding:3px 4px; }
  .d-allow { color:var(--green); } .d-deny { color:var(--red); }
  details.rules { margin-top:14px; border-top:1px solid var(--border); padding-top:8px; }
  details.rules summary { cursor:pointer; font-weight:600; color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.05em; }

  /* overlays */
  #newwrap, #chwrap { position:fixed; inset:0; background:rgba(0,0,0,.5); z-index:40; display:none; align-items:flex-start; justify-content:center; padding-top:calc(var(--host-nav-h) + 20px); overflow:auto; }
  #newwrap.open, #chwrap.open { display:flex; }
  #newform, #chform { width:min(560px,94vw); background:var(--panel); border:1px solid var(--border); border-radius:10px; padding:16px; box-shadow:var(--shadow); margin-bottom:30px; }
  #chform { width:min(420px,94vw); }
  #newform label.f, #chform label.f { display:block; margin:8px 0 2px; font-size:12px; color:var(--muted); }
  #newform input[type=text], #newform select, #newform textarea, #chform input[type=text] { width:100%; }

  @media (max-width: 900px) {
    .host-page { height:auto; }
    .ag-app { display:block; height:auto; }
    .ag-col { border-right:none; border-bottom:1px solid var(--border); overflow:visible; }
    .ag-col.center { height:80vh; }
    #list-toggle { display:inline-block; }
    #agents.collapsed { display:none; }
    .msg { max-width:94%; }
  }
"""

_BODY = r"""
<div class="ag-app">
  <div class="ag-col" id="left">
    <h2 class="ag-h">Agents <span class="sp"></span><span id="conn" class="live off">connecting&hellip;</span>
      <button id="bell" class="sm ghost bell" type="button" title="Notifications">&#128276;<span id="bell-n" class="badge red" hidden>0</span></button>
      <button id="list-toggle" class="sm ghost" type="button">Hide</button></h2>
    <div id="agents"></div>
    <button id="new-btn" class="primary" type="button" style="width:100%">+ New agent</button>
    <h2 class="ag-h" style="margin-top:18px">Channels <span class="sp"></span><button id="ch-add" class="sm" type="button" title="New channel">+</button></h2>
    <div id="channels"></div>
  </div>
  <div class="ag-col center" id="centercol">
    <div class="view" id="chat">
      <div class="chat-head" id="chat-head"><span class="muted">Select or create an agent.</span></div>
      <div id="tr"></div>
      <div class="approvals" id="approvals"></div>
      <div class="statusbar" id="statusbar"></div>
      <div class="composer">
        <div class="queued" id="queued"></div>
        <textarea id="msg" rows="2" placeholder="Message the agent (Enter sends, Shift+Enter for a new line)" disabled></textarea>
        <div class="row small muted" style="margin-top:4px"><span id="hint"></span></div>
      </div>
    </div>
    <div class="view" id="chan" hidden>
      <div class="chat-head" id="cn-head"></div>
      <div id="cm-list"></div>
      <div class="composer rel">
        <div id="mpop" hidden></div>
        <div class="small muted" id="reply-lbl" hidden style="margin-bottom:4px"></div>
        <textarea id="cmsg" rows="2" placeholder="Message the channel as you (Enter sends, Shift+Enter for a new line, @ to mention)"></textarea>
      </div>
    </div>
  </div>
  <div class="ag-col" id="right">
    <div id="r-agent">
      <h2 class="ag-h">Access <span class="sp"></span><span id="acc-who" class="live" style="display:none"></span></h2>
      <div id="access" class="acc"></div>
      <div id="agent-chans" class="acc"></div>
      <details class="rules" open>
        <summary>Rules</summary>
        <div id="rules" style="margin-top:6px"></div>
        <div class="row" style="margin-top:8px">
          <input id="r-tool" type="text" placeholder="Tool" size="9" />
          <input id="r-pattern" type="text" placeholder="Pattern (*)" size="11" />
          <select id="r-decision"><option value="allow">allow</option><option value="deny">deny</option></select>
          <select id="r-scope"><option value="agent">this agent</option><option value="always">always</option></select>
          <button id="r-add" class="sm" type="button">Add</button>
        </div>
      </details>
    </div>
    <div id="r-chan" class="acc" hidden>
      <h2 class="ag-h">Members</h2>
      <div id="members"></div>
    </div>
  </div>
</div>

<div id="np" hidden>
  <div class="np-h"><b>Notifications</b><span class="sp grow"></span><button id="np-all" class="sm" type="button">Mark all read</button></div>
  <div id="np-list"></div>
  <label class="np-f small muted"><input type="checkbox" id="desk" /> Enable desktop alerts</label>
</div>

<div id="chwrap">
  <form id="chform" autocomplete="off">
    <h2 class="ag-h">New channel <span class="sp"></span><button type="button" class="sm ghost" id="ch-close">Close</button></h2>
    <label class="f">Name</label><input id="ch-name" type="text" placeholder="e.g. design-review" />
    <label class="f">Topic (optional)</label><input id="ch-topic" type="text" />
    <div class="row" style="margin-top:14px"><button class="primary" type="submit">Create channel</button>
      <span class="muted small" id="ch-err"></span></div>
  </form>
</div>

<div id="newwrap">
  <form id="newform" autocomplete="off">
    <h2 class="ag-h">New agent <span class="sp"></span><button type="button" class="sm ghost" id="new-close">Close</button></h2>
    <label class="f">Backend</label><select id="n-backend"></select>
    <label class="f">Name</label><input id="n-name" type="text" placeholder="e.g. refactor-bot" />
    <label class="f">Working folder</label><input id="n-cwd" type="text" placeholder="D:\path\to\project" />
    <div id="n-opts"></div>
    <label class="f">Initial message (optional)</label><textarea id="n-prompt" rows="3"></textarea>
    <div class="acc" id="n-access"></div>
    <div class="acc" id="n-chans"></div>
    <div class="row" style="margin-top:14px"><button class="primary" type="submit" id="n-go">Create agent</button>
      <span class="muted small" id="n-err"></span></div>
  </form>
</div>
"""

_SCRIPT = r"""
const $ = (id) => document.getElementById(id);
const esc = MCPHost.esc;
const RUNNING = ["starting", "idle", "working", "waiting_approval"];
const MODE_LABELS = {
  ask: "Ask for everything without a rule",
  allow_reads: "Auto-approve read-only tools",
  allow_all: "Auto-approve all (deny rules win)",
  deny_all: "Deny everything",
};
const BACKEND_LABELS = { claude: "Claude", antigravity: "Antigravity" };
const KIND_ICON = { read: "R", edit: "\u270E", delete: "\u2715", move: "\u2192", search: "\u2315", execute: "\u25B6", think: "\u2026", fetch: "\u2193", other: "\u2022" };
const NOTIFY_MODES = ["mentions", "all", "none"];

let S = { agents: [], pending: [], rules: [], backends: [], host_tools: [], channels: [], notifications_unread: 0, creator: "you" };
let version = 0;
let sel = null;          // selected agent id
let selCh = null;        // selected channel name (mutually exclusive with sel)
let cur = null;          // full agent (with transcript) for sel
let items = [];          // transcript items for sel
let chMsgs = [];         // messages of the selected channel
let replyTo = null;      // message being replied to in the composer
let notifs = [];         // notifications, newest first
let lastSeq = 0;         // last SSE event seq seen
const expanded = new Set();
const seenMsgs = new Set();

async function api(path, body) {
  try { return await MCPHost.api(path, body); }
  catch (e) { MCPHost.toast(e.message); throw e; }
}
const enc = encodeURIComponent;
const selAgent = () => S.agents.find(a => a.id === sel) || null;
const selChan = () => S.channels.find(c => c.name === selCh) || null;
const agentById = (id) => S.agents.find(a => a.id === id) || null;
const isRunning = (a) => !!a && RUNNING.includes(a.status);
const norm = (p) => String(p || "").replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
const clone = (o) => JSON.parse(JSON.stringify(o));
const statusLabel = (s) => String(s || "").replace(/_/g, " ");
const pill = (s) => `<span class="st ${esc(s)}">${esc(statusLabel(s))}</span>`;
const backendName = (b) => BACKEND_LABELS[b] || b;
const creatorName = () => S.creator || "you";
function tsMs(v) {
  if (v == null || v === "") return 0;
  if (typeof v === "number") return v < 1e12 ? v * 1000 : v;
  const n = Date.parse(v); return isNaN(n) ? 0 : n;
}
function fmtTime(v) {
  const ms = tsMs(v); if (!ms) return "";
  const d = new Date(ms), t = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return d.toDateString() === new Date().toDateString() ? t : d.toLocaleDateString([], { month: "short", day: "numeric" }) + " " + t;
}
function avatar(name) {
  let h = 0; const s = String(name || "?");
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return `<span class="av" style="background:hsl(${h % 360},45%,42%)">${esc(s.replace(/^[@#]/, "").charAt(0).toUpperCase() || "?")}</span>`;
}
const notifySelect = (attrs, v) => `<select ${attrs}>${NOTIFY_MODES.map(m => `<option value="${m}" ${v === m ? "selected" : ""}>${m}</option>`).join("")}</select>`;

/* ---------- minimal safe markdown (always escape first) ---------- */
function inline(t) {
  return esc(t)
    .replace(/`([^`\n]+)`/g, '<code class="i">$1</code>')
    .replace(/\*\*([^*\n]+)\*\*/g, "<b>$1</b>")
    .replace(/\n/g, "<br>");
}
function md(text) {
  const re = /```[^\n`]*\n?([\s\S]*?)```/g;
  let out = "", last = 0, m;
  text = String(text == null ? "" : text);
  while ((m = re.exec(text))) {
    out += inline(text.slice(last, m.index));
    out += "<pre>" + esc(m[1].replace(/\n$/, "")) + "</pre>";
    last = re.lastIndex;
  }
  return out + inline(text.slice(last));
}
function hlMentions(html) {   // html is already escaped; handles are [\w-]+ so nothing unsafe is introduced
  return html.replace(/(^|[^\w@])@([\w-]+)/g, (s, p, n) => {
    const l = n.toLowerCase(), me = l === creatorName().toLowerCase() || l === "all";
    return `${p}<span class="mention${me ? " me" : ""}">@${n}</span>`;
  });
}

/* ---------- title / bell ---------- */
function updateTitle() {
  const n = S.pending.length + (S.notifications_unread || 0);
  document.title = n ? `(${n}) Agents` : "Agents";
}
function renderBell() {
  const n = S.notifications_unread || 0, b = $("bell-n");
  b.textContent = n > 99 ? "99+" : n; b.hidden = !n;
  updateTitle();
}

/* ---------- agent list ---------- */
function pendingCount(id) { return S.pending.filter(p => p.agent_id === id).length; }
function renderList() {
  const box = $("agents");
  if (!S.agents.length) box.innerHTML = '<div class="muted small" style="padding:6px 0 12px">No agents yet.</div>';
  else box.innerHTML = S.agents.map(a => {
    const pc = a.pending_count != null ? a.pending_count : pendingCount(a.id);
    return `<div class="card ${a.id === sel ? "sel" : ""}" data-id="${esc(a.id)}">
      <div class="top"><span class="name ellip grow">${esc(a.name)}</span>
        ${pc ? `<span class="badge red" title="Pending approvals">${pc}</span>` : ""}
        <span class="badge">${esc(backendName(a.backend))}</span></div>
      <div class="top" style="margin-top:5px">${pill(a.status)}</div>
      <div class="line ellip" title="${esc(a.status_line)}">${esc(a.status_line || "")}</div>
      ${a.task ? `<div class="task ellip" title="${esc(a.task)}">${esc(a.task)}</div>` : ""}</div>`;
  }).join("");
  updateTitle();
}
$("agents").addEventListener("click", (e) => {
  const c = e.target.closest(".card"); if (c) select(c.dataset.id);
});
$("list-toggle").addEventListener("click", () => {
  const l = $("agents"); l.classList.toggle("collapsed");
  $("list-toggle").textContent = l.classList.contains("collapsed") ? "Show" : "Hide";
});

/* ---------- channel list ---------- */
function renderChannelList() {
  const box = $("channels");
  box.innerHTML = S.channels.length ? S.channels.map(c => {
    const u = c.unread || 0;
    return `<div class="chrow ${c.name === selCh ? "sel" : ""} ${u ? "unread" : ""}" data-ch="${esc(c.name)}" title="${esc(c.topic)}">
      <span class="grow ellip">#${esc(c.name)}</span>${u ? `<span class="badge red">${u > 99 ? "99+" : u}</span>` : ""}</div>`;
  }).join("") : '<div class="muted small">No channels.</div>';
}
$("channels").addEventListener("click", (e) => {
  const c = e.target.closest("[data-ch]"); if (c) selectChannel(c.dataset.ch);
});
async function pullChannels() {
  try {
    const s = await MCPHost.api("api/state");
    S.channels = s.channels || S.channels;
    if (s.notifications_unread != null) S.notifications_unread = s.notifications_unread;
    if (s.creator) S.creator = s.creator;
    renderChannelList(); renderBell();
    if (selCh) { if (!selChan()) selectDefault(); else { renderChanHead(); renderMembers(); } } else { renderAgentChans(); }
  } catch (e) {}
}
let pullT = null;
function pullChannelsSoon() { clearTimeout(pullT); pullT = setTimeout(pullChannels, 150); }

/* ---------- selection ---------- */
function setHash(h) { try { if (location.hash !== "#" + h) location.hash = h; } catch (e) {} }
function parseHash() {
  const h = (location.hash || "").slice(1);
  let m;
  try {
    if ((m = /^channel\/(.+)$/.exec(h))) return { ch: decodeURIComponent(m[1]) };
    if ((m = /^agent\/(.+)$/.exec(h))) return { agent: decodeURIComponent(m[1]) };
    if (h) return { agent: decodeURIComponent(h) };   // old bare #<id>
  } catch (e) {}
  return {};
}
function selectDefault() { select(S.agents[0] ? S.agents[0].id : null); }
function applyHash() {
  const t = parseHash();
  if (t.ch && S.channels.some(c => c.name === t.ch)) return selectChannel(t.ch);
  if (t.agent && S.agents.some(a => a.id === t.agent)) return select(t.agent);
  selectDefault();
}
window.addEventListener("hashchange", () => {
  const t = parseHash();
  if (t.ch && t.ch !== selCh && S.channels.some(c => c.name === t.ch)) selectChannel(t.ch);
  else if (t.agent && t.agent !== sel && S.agents.some(a => a.id === t.agent)) select(t.agent);
});

async function select(id) {
  sel = id; selCh = null; cur = null; items = []; apprSig = ""; headHtml = ""; acSig = "";
  hidePop(); closeNotifs();
  setHash(id ? "agent/" + enc(id) : "");
  renderAll();
  if (!id) return;
  try {
    const a = await api(`api/agents/${enc(id)}?transcript=200`);
    if (sel !== id) return;
    cur = a; items = (a.transcript || []).slice();
    renderTranscript(true);
    syncAccess(true);
  } catch (e) {}
}
async function selectChannel(name) {
  sel = null; cur = null; selCh = name; chMsgs = []; replyTo = null; mSig = ""; hidePop(); closeNotifs();
  setHash("channel/" + enc(name));
  renderAll(); renderMsgs(true); renderReply();
  try {
    const r = await api(`api/channels/${enc(name)}/messages?limit=200`);
    if (selCh !== name) return;
    chMsgs = r.messages || []; chMsgs.forEach(m => seenMsgs.add(name + ":" + m.id));
    renderMsgs(true); markRead();
  } catch (e) {}
}

/* ---------- agent transcript ---------- */
function itemHtml(it) {
  const id = esc(it.id);
  switch (it.type) {
    case "user": return `<div class="msg user" data-id="${id}">${esc(it.text)}</div>`;
    case "agent": return `<div class="msg agent" data-id="${id}">${md(it.text)}</div>`;
    case "thought": {
      const open = expanded.has(it.id);
      return `<div class="thought" data-id="${id}" data-tg="1">${open ? "\u25BE" : "\u25B8"} Thinking${open ? `<div class="body">${esc(it.text)}</div>` : ""}</div>`;
    }
    case "tool": {
      const t = it.tool || {}, open = expanded.has(it.id);
      const locs = (t.locations || []).map(l => typeof l === "string" ? l : (l.path || "")).filter(Boolean);
      return `<div class="tool" data-id="${id}"><div class="hd" data-tg="1">
        <span class="ic">${esc(KIND_ICON[t.kind] || KIND_ICON.other)}</span><span class="ti ellip" title="${esc(t.title)}">${esc(t.title || t.kind || "tool")}</span>
        <span class="chip ${esc(t.status)}">${esc(statusLabel(t.status))}</span></div>
        ${locs.length ? `<div class="loc ellip">${esc(locs.join(", "))}</div>` : ""}
        ${open ? `<pre>${esc(typeof t.input === "string" ? t.input : JSON.stringify(t.input == null ? {} : t.input, null, 2))}</pre>` : ""}</div>`;
    }
    case "plan":
      return `<div class="plan" data-id="${id}"><b>Plan</b>` + (it.entries || []).map(e =>
        `<div class="e ${esc(e.status)}">${e.status === "completed" ? "\u2611" : e.status === "in_progress" ? "\u25B6" : "\u2610"} ${esc(e.content || e.text || e.title)}</div>`).join("") + "</div>";
    default: return `<div class="sys" data-id="${id}">${esc(it.text)}</div>`;
  }
}
function elFor(it) {
  const d = document.createElement("div"); d.innerHTML = itemHtml(it); return d.firstElementChild;
}
function renderTranscript(scroll) {
  const tr = $("tr");
  tr.innerHTML = items.length ? items.map(itemHtml).join("") : (sel ? '<div class="sys">No messages yet.</div>' : "");
  if (scroll) tr.scrollTop = tr.scrollHeight;
}
function upsertItem(it) {
  const tr = $("tr");
  const atBottom = tr.scrollHeight - tr.scrollTop - tr.clientHeight < 50;
  const i = items.findIndex(x => x.id === it.id);
  if (i >= 0) {
    items[i] = it;
    const old = [...tr.children].find(c => c.dataset.id === String(it.id));
    if (old) old.replaceWith(elFor(it)); else tr.appendChild(elFor(it));
  } else {
    items.push(it);
    const ph = tr.querySelector(":scope > .sys:not([data-id])"); if (ph) ph.remove();
    tr.appendChild(elFor(it));
  }
  if (atBottom) tr.scrollTop = tr.scrollHeight;
}
$("tr").addEventListener("click", (e) => {
  const tg = e.target.closest("[data-tg]"); if (!tg) return;
  const row = tg.closest("[data-id]"); const id = row.dataset.id;
  expanded.has(id) ? expanded.delete(id) : expanded.add(id);
  const it = items.find(x => String(x.id) === id);
  if (it) row.replaceWith(elFor(it));
});

/* ---------- agent header, status bar, composer ---------- */
let headHtml = "";
function renderHead() {
  const a = selAgent(), h = $("chat-head");
  if (!a) { headHtml = ""; h.innerHTML = '<span class="muted">Select or create an agent.</span>'; return; }
  const run = isRunning(a);
  const cfg = run ? (a.config_options || []).map(o => `<select class="cfg" data-cfg="${esc(o.id)}" title="${esc(o.name + (o.description ? ": " + o.description : ""))}">` +
    o.options.map(v => `<option value="${esc(v.value)}" ${String(v.value) === String(o.currentValue) ? "selected" : ""}>${esc(v.name)}</option>`).join("") + "</select>").join("") : "";
  let html = `<span class="title">${esc(a.name)}</span><span class="badge">${esc(backendName(a.backend))}</span>${pill(a.status)}${cfg}
    <span class="muted ellip grow" title="${esc(a.title)}">${esc(a.title || "")}</span>
    ${a.status === "working" || a.status === "waiting_approval" ? '<button class="sm warn" data-act="cancel">Cancel turn</button>' : ""}
    ${run ? '<button class="sm" data-act="stop">Stop</button>' : '<button class="sm primary" data-act="start">Start</button>'}
    <button class="sm bad" data-act="delete">Delete</button>`;
  if (a.error) html += `<div class="small" style="flex-basis:100%;color:var(--red)">${esc(a.error)}</div>`;
  if (html === headHtml) return;   // keep an open dropdown open
  headHtml = html; h.innerHTML = html;
}
$("chat-head").addEventListener("change", async (e) => {
  const t = e.target, a = selAgent(); if (!t.dataset.cfg || !a) return;
  try { await api(`api/agents/${enc(a.id)}/config`, { configId: t.dataset.cfg, value: t.value }); MCPHost.toast("Option applied"); }
  catch (err) { headHtml = ""; renderHead(); }
});
$("chat-head").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-act]"); const a = selAgent(); if (!b || !a) return;
  const act = b.dataset.act, base = `api/agents/${enc(a.id)}/`;
  if (act === "delete") {
    if (!confirm(`Delete agent "${a.name}"? Its transcript is lost.`)) return;
    await api(base + "delete", {});
    S.agents = S.agents.filter(x => x.id !== a.id); selectDefault(); return;
  }
  await api(base + act, {});
});
function renderStatus() {
  const a = selAgent(), bar = $("statusbar");
  if (!a) { bar.innerHTML = ""; return; }
  const busy = a.status === "working" || a.status === "starting";
  bar.innerHTML = `${busy ? '<span class="spin"></span>' : ""}<span class="ellip">${esc(a.status_line || statusLabel(a.status))}</span>`;
}
function renderComposer() {
  const a = selAgent(), ta = $("msg");
  const ok = !!a && (isRunning(a));
  ta.disabled = !ok;
  $("hint").textContent = !a ? "" : !ok ? "Agent is not running. Start it to chat." :
    a.status === "working" || a.status === "waiting_approval" ? "Agent is busy: your message will be queued and sent when the turn ends." : "";
  $("queued").innerHTML = a && a.queue ? a.queue.map(q => `<span class="chip" title="${esc(q)}"><span class="ellip" style="display:inline-block;max-width:240px;vertical-align:bottom">${esc(q)}</span> (queued)</span>`).join("") : "";
}
$("msg").addEventListener("keydown", async (e) => {
  if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
  e.preventDefault();
  const a = selAgent(), text = $("msg").value.trim(); if (!a || !text) return;
  $("msg").value = "";
  try { await api(`api/agents/${enc(a.id)}/message`, { text }); }
  catch (err) { $("msg").value = text; }
});

/* ---------- approvals ---------- */
let apprSig = "";
function renderApprovals(force) {
  const list = S.pending.filter(p => p.agent_id === sel);
  const sig = sel + "|" + list.map(p => p.id).join(",");
  if (!force && sig === apprSig) return;
  apprSig = sig;
  $("approvals").innerHTML = list.map(r => `
    <div class="appr" data-id="${esc(r.id)}">
      <div class="row"><span class="tn">${esc(r.tool_name)}</span><span class="grow ellip" title="${esc(r.title)}">${esc(r.title)}</span></div>
      <pre>${esc(r.subject || JSON.stringify(r.tool_input, null, 2))}</pre>
      ${(r.locations || []).length ? `<div class="small muted">${esc((r.locations || []).map(l => typeof l === "string" ? l : l.path).join(", "))}</div>` : ""}
      <div class="row" style="margin-top:6px">
        <button class="allow sm" data-d="allow" data-r="none">Allow once</button>
        <button class="allow sm" data-d="allow" data-r="agent">Allow for this agent</button>
        <button class="allow sm" data-d="allow" data-r="always">Always allow</button>
        <input class="pat sm" type="text" value="${esc(r.suggested_pattern)}" title="Pattern saved by the 'for this agent' / 'Always' buttons" />
      </div>
      <div class="row" style="margin-top:6px">
        <button class="deny sm" data-d="deny" data-r="none">Deny</button>
        <button class="deny sm" data-d="deny" data-r="none" data-note="1">Deny with note</button>
      </div></div>`).join("");
}
$("approvals").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-d]"); if (!b) return;
  const box = b.closest(".appr");
  const body = { id: box.dataset.id, decision: b.dataset.d, remember: b.dataset.r, pattern: box.querySelector(".pat").value };
  if (b.dataset.note) {
    const note = prompt("Note for the agent (it will re-plan with this):", "");
    if (note === null) return;
    body.note = note;
  }
  await api("api/decide", body);
  S.pending = S.pending.filter(p => p.id !== body.id); renderApprovals(); renderList();
});

/* ---------- access editor (shared by the live panel and the new-agent form) ---------- */
const openGroups = new Set();   // expanded host-tool groups, kept across re-renders
function makeAccess(box, getModel, getCwd, onChange) {
  function render() {
    const m = getModel(); if (!m) { box.innerHTML = '<div class="muted small">Select an agent.</div>'; return; }
    const cwd = getCwd();
    const byPlugin = {};
    (S.host_tools || []).forEach(t => { (byPlugin[t.plugin] = byPlugin[t.plugin] || []).push(t); });
    const has = (n) => m.tools.includes(n);
    const tools = Object.keys(byPlugin).sort().map(p => {
      const all = has(p + ".*"), list = byPlugin[p];
      const n = list.filter(t => has(t.name)).length;
      const count = all || (n === list.length && n > 0) ? "all" : `${n}/${list.length}`;
      return `<details class="grp" data-grp="${esc(p)}" ${openGroups.has(p) ? "open" : ""}>
        <summary><input type="checkbox" data-all="${esc(p)}" title="Grant every tool of ${esc(p)}" onclick="event.stopPropagation()" ${all ? "checked" : ""}><span>${esc(p)}</span><span class="cnt muted small">${count}</span></summary>` +
        list.map(t => `<label class="t" title="${esc(t.description)}"><input type="checkbox" data-tool="${esc(t.name)}" ${all || has(t.name) ? "checked" : ""} ${all ? "disabled" : ""}><span>${esc(t.name.slice(p.length + 1) || t.name)}</span></label>`).join("") + "</details>";
    }).join("") || '<div class="muted small">No host tools available.</div>';
    const dirs = m.dirs.map((d, i) => norm(d.path) === norm(cwd) ? "" :
      `<div class="dir"><code title="${esc(d.path)}">${esc(d.path)}</code>
        <select data-mode="${i}"><option value="read" ${d.mode === "read" ? "selected" : ""}>read</option><option value="rw" ${d.mode === "rw" ? "selected" : ""}>read-write</option></select>
        <button class="sm bad" type="button" data-rm="${i}">\u2715</button></div>`).join("");
    box.innerHTML = `
      <h3>Host tools</h3>
      <div class="grp"><div class="gh"><span title="Always present in the agent's own MCP server">\uD83D\uDD12</span>
        <input type="checkbox" data-builtin ${m.builtin !== false ? "checked" : ""} title="Give the agent the built-in chat and notify tools">
        <span>Built-in: chat, notify</span></div>
        <label class="t" title="Lets the agent call chat_join / chat_leave itself"><input type="checkbox" data-selfjoin ${m.self_join ? "checked" : ""} ${m.builtin === false ? "disabled" : ""}><span>Agent may join/leave channels itself</span></label></div>
      ${tools}
      <h3>Folders</h3>
      <div class="muted small">Working folder (read-write, always granted)</div>
      <div class="dir"><code title="${esc(cwd)}">${esc(cwd || "(enter the working folder above)")}</code><span>\uD83D\uDD12</span></div>
      <div class="muted small hint">Extra folders this agent may use</div>
      ${dirs}
      <div class="row"><input type="text" data-newpath placeholder="Add folder path" class="grow" />
        <select data-newmode><option value="read">read</option><option value="rw">read-write</option></select>
        <button class="sm" type="button" data-add>Add</button></div>
      <h3>Approval mode</h3>
      <select data-approval style="width:100%">${Object.keys(MODE_LABELS).map(k => `<option value="${k}" ${m.approval_mode === k ? "selected" : ""}>${esc(MODE_LABELS[k])}</option>`).join("")}</select>`;
  }
  box.addEventListener("toggle", (e) => {
    const d = e.target; if (!d.dataset || !d.dataset.grp) return;
    d.open ? openGroups.add(d.dataset.grp) : openGroups.delete(d.dataset.grp);
  }, true);
  box.addEventListener("change", (e) => {
    const m = getModel(); if (!m) return; const t = e.target;
    if (t.hasAttribute("data-builtin")) {
      m.builtin = t.checked; render(); onChange("builtin");
    } else if (t.hasAttribute("data-selfjoin")) {
      m.self_join = t.checked; onChange("self_join");
    } else if (t.dataset.all) {
      const p = t.dataset.all, star = p + ".*";
      m.tools = m.tools.filter(x => !x.startsWith(p + "."));
      if (t.checked) m.tools.push(star);
      render(); onChange("tools");
    } else if (t.dataset.tool) {
      m.tools = m.tools.filter(x => x !== t.dataset.tool);
      if (t.checked) m.tools.push(t.dataset.tool);
      const cnt = t.closest("details").querySelector(".cnt"), boxes = [...t.closest("details").querySelectorAll("[data-tool]")];
      const n = boxes.filter(x => x.checked).length; cnt.textContent = n === boxes.length ? "all" : `${n}/${boxes.length}`;
      onChange("tools");
    } else if (t.dataset.mode != null) {
      m.dirs[+t.dataset.mode].mode = t.value; onChange("dirs");
    } else if (t.hasAttribute("data-approval")) {
      m.approval_mode = t.value; onChange("approval_mode");
    }
  });
  function addDir() {
    const m = getModel(), inp = box.querySelector("[data-newpath]"), p = inp.value.trim();
    if (!m || !p) return;
    if (!m.dirs.some(d => norm(d.path) === norm(p))) m.dirs.push({ path: p, mode: box.querySelector("[data-newmode]").value });
    render(); onChange("dirs");
  }
  box.addEventListener("click", (e) => {
    const m = getModel(); if (!m) return;
    const rm = e.target.closest("[data-rm]");
    if (rm) { m.dirs.splice(+rm.dataset.rm, 1); render(); onChange("dirs"); }
    else if (e.target.closest("[data-add]")) addDir();
  });
  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.hasAttribute("data-newpath")) { e.preventDefault(); addDir(); }
  });
  return { render };
}

let accModel = null, accKey = "";
const liveAccess = makeAccess($("access"), () => accModel, () => (selAgent() || {}).cwd || "", async (field) => {
  const a = selAgent(); if (!a || !accModel) return;
  try {
    await api(`api/agents/${enc(a.id)}/access`, { [field]: clone(accModel[field]) });
    MCPHost.toast(isRunning(a) ? "Access applied" : "Access saved");
  } catch (e) {}
});
function syncAccess(force) {
  const a = selAgent();
  const key = a ? a.id + "|" + a.cwd + "|" + JSON.stringify(a.access) + "|" + JSON.stringify((S.host_tools || []).map(t => t.name)) : "";
  if (!force && key === accKey) return;
  accKey = key;
  accModel = a && a.access ? clone(a.access) : null;
  if (accModel) { accModel.tools = accModel.tools || []; accModel.dirs = accModel.dirs || []; accModel.approval_mode = accModel.approval_mode || "ask"; if (accModel.builtin == null) accModel.builtin = true; accModel.self_join = !!accModel.self_join; }
  const who = $("acc-who");
  who.style.display = a ? "" : "none"; who.textContent = a ? a.name : "";
  liveAccess.render();
}

/* ---------- an agent's channels (agent view) ---------- */
let acSig = "";
function renderAgentChans(force) {
  const a = selAgent(), box = $("agent-chans");
  if (!a) { box.innerHTML = ""; acSig = ""; return; }
  const mine = S.channels.map(c => ({ c, m: (c.members || []).find(x => x.agent_id === a.id) })).filter(x => x.m);
  const rest = S.channels.filter(c => !(c.members || []).some(x => x.agent_id === a.id));
  const sig = a.id + "|" + mine.map(x => x.c.name + ":" + x.m.notify).join(",") + "|" + rest.map(c => c.name).join(",");
  if (!force && sig === acSig) return;
  acSig = sig;
  box.innerHTML = `<h3>Channels</h3>` + (mine.length ? mine.map(x => `<div class="ach"><a class="grow ellip" data-goch="${esc(x.c.name)}" style="cursor:pointer">#${esc(x.c.name)}</a>
      ${notifySelect(`data-an="${esc(x.c.name)}" title="Notify mode"`, x.m.notify || "mentions")}
      <button class="sm bad" type="button" data-arm="${esc(x.c.name)}" title="Remove from channel">\u2715</button></div>`).join("")
    : '<div class="muted small">Not in any channel.</div>') +
    (rest.length ? `<div class="ach" style="margin-top:6px"><select data-aadd class="grow">${rest.map(c => `<option value="${esc(c.name)}">#${esc(c.name)}</option>`).join("")}</select>
      ${notifySelect("data-aaddn", "mentions")}<button class="sm" type="button" data-aaddb>Add</button></div>` : "");
}
$("agent-chans").addEventListener("change", async (e) => {
  const a = selAgent(), t = e.target; if (!a || !t.dataset.an) return;
  try { await api(`api/channels/${enc(t.dataset.an)}/members`, { agent_id: a.id, notify: t.value }); pullChannelsSoon(); } catch (err) { acSig = ""; renderAgentChans(); }
});
$("agent-chans").addEventListener("click", async (e) => {
  const a = selAgent(); if (!a) return;
  const go = e.target.closest("[data-goch]"), rm = e.target.closest("[data-arm]"), add = e.target.closest("[data-aaddb]");
  if (go) return selectChannel(go.dataset.goch);
  try {
    if (rm) { await api(`api/channels/${enc(rm.dataset.arm)}/members/remove`, { agent_id: a.id }); pullChannelsSoon(); }
    else if (add) {
      const box = $("agent-chans"), name = box.querySelector("[data-aadd]").value;
      await api(`api/channels/${enc(name)}/members`, { agent_id: a.id, notify: box.querySelector("[data-aaddn]").value }); pullChannelsSoon();
    }
  } catch (err) {}
});

/* ---------- rules ---------- */
function renderRules() {
  const names = {}; S.agents.forEach(a => { names[a.id] = a.name; });
  $("rules").innerHTML = S.rules.length ? `<table class="rules"><tr><th>Tool</th><th>Pattern</th><th></th><th>Scope</th><th></th></tr>` +
    S.rules.map(r => `<tr><td>${esc(r.tool)}</td><td>${esc(r.pattern)}</td><td class="d-${esc(r.decision)}">${esc(r.decision)}</td>
      <td>${r.agent_id ? esc(names[r.agent_id] || r.agent_id) : "always"}</td>
      <td><button class="sm ghost" data-del="${esc(r.id)}" title="Delete rule">\u2715</button></td></tr>`).join("") + "</table>"
    : '<div class="muted small">No rules yet.</div>';
}
$("rules").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-del]"); if (b) await api("api/rules/delete", { id: b.dataset.del });
});
$("r-add").addEventListener("click", async () => {
  const tool = $("r-tool").value.trim(); if (!tool) { MCPHost.toast("Enter a tool name"); return; }
  const body = { tool, pattern: $("r-pattern").value.trim() || "*", decision: $("r-decision").value };
  if ($("r-scope").value === "agent") {
    if (!sel) { MCPHost.toast("Select an agent for an agent-scoped rule"); return; }
    body.agent_id = sel;
  }
  await api("api/rules", body);
  $("r-tool").value = ""; $("r-pattern").value = "";
});

/* ---------- channel view ---------- */
function memberAgent(m) { return m && m.agent_id ? agentById(m.agent_id) : null; }
function senderAgent(m) {
  if (m.agent_id) return agentById(m.agent_id);
  const c = selChan(), mem = c && (c.members || []).find(x => x.handle === m.sender);
  return mem ? memberAgent(mem) : null;
}
function renderChanHead() {
  const c = selChan(), h = $("cn-head"); if (!c) { h.innerHTML = ""; return; }
  const chips = (c.members || []).map(m => {
    const a = memberAgent(m);
    return `<span class="chipm" ${a ? `data-agent="${esc(a.id)}" title="${esc(a.name)}: ${esc(statusLabel(a.status))}"` : ""}>${avatar(m.handle)}${esc(m.handle)}</span>`;
  }).join("");
  h.innerHTML = `<span class="title">#${esc(c.name)}</span>
    <span class="muted ellip grow" title="${esc(c.topic)}">${esc(c.topic || "")}</span>
    ${c.name !== "general" ? '<button class="sm bad" data-delch="1">Delete channel</button>' : ""}
    <div class="row" style="flex-basis:100%;gap:5px">${chips}</div>`;
}
$("cn-head").addEventListener("click", async (e) => {
  const chip = e.target.closest("[data-agent]"); if (chip) return select(chip.dataset.agent);
  if (!e.target.closest("[data-delch]")) return;
  const c = selChan(); if (!c) return;
  if (!confirm(`Delete channel #${c.name} and all its messages?`)) return;
  try {
    await api(`api/channels/${enc(c.name)}/delete`, {});
    S.channels = S.channels.filter(x => x.name !== c.name); selectDefault();
  } catch (err) {}
});
function chMsgHtml(m) {
  const mine = m.sender === creatorName(), ag = senderAgent(m);
  const who = ag ? `<a class="who" data-agent="${esc(ag.id)}" title="Open agent">${esc(m.sender)}</a>` : `<span class="who ${mine ? "me" : ""}">${esc(m.sender)}</span>`;
  let quote = "";
  if (m.reply_to != null && m.reply_to !== "") {
    const q = chMsgs.find(x => x.id === m.reply_to);
    quote = `<div class="quote ellip">\u21AA ${q ? esc(q.sender) + ": " + esc(String(q.text).replace(/\s+/g, " ").slice(0, 100)) : "#" + esc(m.reply_to)}</div>`;
  }
  return `<div class="cm" data-id="${esc(m.id)}"><div class="cm-h">${avatar(m.sender)}${who}<span class="muted">${esc(fmtTime(m.created_at))}</span>
    <a class="act muted" data-reply="${esc(m.id)}">Reply</a></div>${quote}<div class="cm-t">${hlMentions(md(m.text))}</div></div>`;
}
function renderMsgs(scroll) {
  const l = $("cm-list");
  const atBottom = scroll || l.scrollHeight - l.scrollTop - l.clientHeight < 60;
  l.innerHTML = selCh ? (chMsgs.length ? chMsgs.map(chMsgHtml).join("") : '<div class="sys">No messages yet.</div>') : "";
  if (atBottom) l.scrollTop = l.scrollHeight;
}
$("cm-list").addEventListener("click", (e) => {
  const a = e.target.closest("[data-agent]"); if (a) return select(a.dataset.agent);
  const r = e.target.closest("[data-reply]");
  if (r) { replyTo = chMsgs.find(m => String(m.id) === r.dataset.reply) || null; renderReply(); $("cmsg").focus(); }
});
function renderReply() {
  const l = $("reply-lbl");
  if (!replyTo) { l.hidden = true; l.innerHTML = ""; return; }
  l.hidden = false;
  l.innerHTML = `Replying to ${esc(replyTo.sender)}: ${esc(String(replyTo.text).replace(/\s+/g, " ").slice(0, 80))} <a data-noreply style="cursor:pointer">\u2715</a>`;
}
$("reply-lbl").addEventListener("click", (e) => { if (e.target.closest("[data-noreply]")) { replyTo = null; renderReply(); } });

let readT = null;
function markRead() {
  const c = selChan(); if (!c || !chMsgs.length || document.hidden) return;
  const last = chMsgs[chMsgs.length - 1].id;
  if (c.unread) { c.unread = 0; renderChannelList(); }
  clearTimeout(readT);
  readT = setTimeout(() => { MCPHost.api(`api/channels/${enc(c.name)}/read`, { last_id: last }).catch(() => {}); }, 300);
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) markRead(); });

function onChannelMessage(ev) {
  const m = ev.message || ev, name = ev.channel || (m && m.channel);
  if (!name || !m || m.id == null) return;
  const key = name + ":" + m.id, fresh = !seenMsgs.has(key); seenMsgs.add(key);
  const c = S.channels.find(x => x.name === name);
  if (c) c.last_id = Math.max(c.last_id || 0, +m.id || 0);
  if (name === selCh) {
    if (!chMsgs.some(x => x.id === m.id)) { chMsgs.push(m); renderMsgs(false); }
    markRead();
  } else if (c && fresh && m.sender !== creatorName()) c.unread = (c.unread || 0) + 1;
  renderChannelList();
}

/* composer + @ autocomplete */
let popItems = [], popIdx = 0;
function hidePop() { const p = $("mpop"); p.hidden = true; popItems = []; }
function updatePop() {
  const ta = $("cmsg"), m = /(^|\s)@([\w-]*)$/.exec(ta.value.slice(0, ta.selectionStart));
  const c = selChan();
  if (!m || !c) return hidePop();
  const q = m[2].toLowerCase();
  const all = [...new Set((c.members || []).map(x => x.handle).filter(h => h && h !== creatorName()).concat(["all"]))];
  popItems = all.filter(h => h.toLowerCase().startsWith(q));
  if (!popItems.length) return hidePop();
  popIdx = Math.min(popIdx, popItems.length - 1);
  const p = $("mpop"); p.hidden = false;
  p.innerHTML = popItems.map((h, i) => `<div data-i="${i}" class="${i === popIdx ? "on" : ""}">@${esc(h)}</div>`).join("");
}
function pickPop(i) {
  const ta = $("cmsg"), pos = ta.selectionStart, h = popItems[i]; if (h == null) return;
  const before = ta.value.slice(0, pos).replace(/@([\w-]*)$/, "@" + h + " ");
  ta.value = before + ta.value.slice(pos); ta.selectionStart = ta.selectionEnd = before.length;
  hidePop(); ta.focus();
}
$("mpop").addEventListener("mousedown", (e) => { const d = e.target.closest("[data-i]"); if (d) { e.preventDefault(); pickPop(+d.dataset.i); } });
$("cmsg").addEventListener("input", () => { popIdx = 0; updatePop(); });
$("cmsg").addEventListener("blur", () => setTimeout(hidePop, 120));
$("cmsg").addEventListener("keydown", async (e) => {
  if (!$("mpop").hidden && popItems.length) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault(); popIdx = (popIdx + (e.key === "ArrowDown" ? 1 : popItems.length - 1)) % popItems.length; updatePop(); return;
    }
    if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); pickPop(popIdx); return; }
    if (e.key === "Escape") { e.preventDefault(); hidePop(); return; }
  }
  if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
  e.preventDefault();
  const c = selChan(), text = $("cmsg").value.trim(); if (!c || !text) return;
  const body = { text }; if (replyTo) body.reply_to = replyTo.id;
  $("cmsg").value = ""; const rt = replyTo; replyTo = null; renderReply();
  try {
    const r = await api(`api/channels/${enc(c.name)}/post`, body);
    const m = r && (r.message || (r.id != null ? r : null));
    if (m) onChannelMessage({ channel: c.name, message: m });
  } catch (err) { $("cmsg").value = text; replyTo = rt; renderReply(); }
});

/* members panel (channel view) */
let mSig = "";
function renderMembers(force) {
  const c = selChan(), box = $("members");
  if (!c) { box.innerHTML = ""; mSig = ""; return; }
  const inIds = new Set((c.members || []).map(m => m.agent_id).filter(Boolean));
  const rest = S.agents.filter(a => !inIds.has(a.id));
  const sig = JSON.stringify([c.name, c.members, (c.members || []).map(m => { const a = memberAgent(m); return a ? a.status : ""; }), rest.map(a => a.id)]);
  if (!force && sig === mSig) return;
  mSig = sig;
  box.innerHTML = ((c.members || []).map(m => {
    const a = memberAgent(m);
    if (!a) return `<div class="mrow"><div class="top">${avatar(m.handle)}<span class="grow ellip">${esc(m.handle)}</span><span class="muted small">${m.agent_id ? "missing agent" : "external"}</span></div></div>`;
    return `<div class="mrow"><div class="top">${avatar(m.handle)}<a class="grow ellip" data-agent="${esc(a.id)}" style="cursor:pointer;font-weight:600">${esc(m.handle)}</a>${pill(a.status)}
      <button class="sm bad" type="button" data-mrm="${esc(a.id)}" title="Remove from channel">\u2715</button></div>
      <div class="row small" style="margin-top:5px"><span class="muted">notify</span>${notifySelect(`data-mn="${esc(a.id)}"`, m.notify || "mentions")}</div></div>`;
  }).join("") || '<div class="muted small">No members.</div>') +
    '<h3>Add agent</h3>' + (rest.length ? `<div class="ach"><select data-madd class="grow">${rest.map(a => `<option value="${esc(a.id)}">${esc(a.name)}</option>`).join("")}</select>
      ${notifySelect("data-maddn", "mentions")}<button class="sm" type="button" data-maddb>Add</button></div>` : '<div class="muted small">All agents are already members.</div>');
}
$("members").addEventListener("change", async (e) => {
  const c = selChan(), t = e.target; if (!c || !t.dataset.mn) return;
  try { await api(`api/channels/${enc(c.name)}/members`, { agent_id: t.dataset.mn, notify: t.value }); pullChannelsSoon(); } catch (err) { mSig = ""; renderMembers(); }
});
$("members").addEventListener("click", async (e) => {
  const c = selChan(); if (!c) return;
  const ag = e.target.closest("[data-agent]"), rm = e.target.closest("[data-mrm]"), add = e.target.closest("[data-maddb]");
  if (ag) return select(ag.dataset.agent);
  try {
    if (rm) { await api(`api/channels/${enc(c.name)}/members/remove`, { agent_id: rm.dataset.mrm }); pullChannelsSoon(); }
    else if (add) {
      const box = $("members"), id = box.querySelector("[data-madd]").value;
      await api(`api/channels/${enc(c.name)}/members`, { agent_id: id, notify: box.querySelector("[data-maddn]").value }); pullChannelsSoon();
    }
  } catch (err) {}
});

/* new channel dialog */
function closeChDialog() { $("chwrap").classList.remove("open"); }
$("ch-add").addEventListener("click", () => { $("ch-err").textContent = ""; $("chwrap").classList.add("open"); $("ch-name").focus(); });
$("ch-close").addEventListener("click", closeChDialog);
$("chwrap").addEventListener("mousedown", (e) => { if (e.target === $("chwrap")) closeChDialog(); });
$("chform").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = $("ch-name").value.trim().replace(/^#/, ""); if (!name) { $("ch-err").textContent = "Name is required."; return; }
  try {
    const r = await api("api/channels", { name, topic: $("ch-topic").value.trim() });
    closeChDialog(); $("ch-name").value = ""; $("ch-topic").value = "";
    await pullChannels();
    selectChannel((r && r.name) || name.toLowerCase());
  } catch (err) { $("ch-err").textContent = err.message; }
});

/* ---------- notifications ---------- */
const DESK_KEY = "agents-desktop-alerts";
const lsGet = (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} };
const deskOn = () => lsGet(DESK_KEY) === "1" && "Notification" in window && Notification.permission === "granted";
function deskNotify(title, body, agentId, tag) {
  if (!deskOn() || !document.hidden) return;
  try {
    const n = new Notification(title, { body: String(body || "").slice(0, 240), tag: tag || undefined });
    n.onclick = () => { window.focus(); if (agentId && agentById(agentId)) select(agentId); n.close(); };
  } catch (e) {}
}
$("desk").checked = deskOn();
$("desk").addEventListener("change", async (e) => {
  if (!e.target.checked) { lsSet(DESK_KEY, "0"); return; }
  if (!("Notification" in window)) { MCPHost.toast("Desktop notifications are not supported here"); e.target.checked = false; return; }
  let p = Notification.permission;
  if (p !== "granted") { try { p = await Notification.requestPermission(); } catch (err) {} }
  if (p === "granted") lsSet(DESK_KEY, "1");
  else { e.target.checked = false; lsSet(DESK_KEY, "0"); MCPHost.toast("Desktop notifications were not allowed"); }
});
function sortNotifs() { notifs.sort((a, b) => (tsMs(b.created_at) - tsMs(a.created_at)) || (String(b.id) < String(a.id) ? -1 : 1)); }
async function loadNotifs() {
  try {
    const r = await MCPHost.api("api/notifications?unread_only=0&limit=100");
    const list = Array.isArray(r) ? r : (r.notifications || []);
    const byId = new Map(list.map(n => [n.id, n]));
    notifs.forEach(n => { if (!byId.has(n.id)) byId.set(n.id, n); });
    notifs = [...byId.values()]; sortNotifs();
    S.notifications_unread = Math.max(S.notifications_unread || 0, notifs.filter(n => !n.read).length);
    renderBell(); if (!$("np").hidden) renderNotifs();
  } catch (e) {}
}
function renderNotifs() {
  $("np-list").innerHTML = notifs.length ? notifs.map(n => {
    const u = ["info", "question", "blocker"].includes(n.urgency) ? n.urgency : "info";
    return `<div class="nt ${u} ${n.read ? "read" : ""}" data-nid="${esc(n.id)}">
      <div class="row small"><span class="nm">${esc(n.agent_name || "agent")}</span><span class="u-${u}">${esc(u)}</span><span class="grow"></span><span class="muted">${esc(fmtTime(n.created_at))}</span></div>
      <div class="tx">${esc(n.text)}</div></div>`;
  }).join("") : '<div class="muted small" style="padding:14px">No notifications.</div>';
}
function openNotifs() { $("np").hidden = false; renderNotifs(); loadNotifs(); }
function closeNotifs() { $("np").hidden = true; }
$("bell").addEventListener("click", (e) => { e.stopPropagation(); $("np").hidden ? openNotifs() : closeNotifs(); });
document.addEventListener("mousedown", (e) => { if (!$("np").hidden && !$("np").contains(e.target) && !$("bell").contains(e.target)) closeNotifs(); });
async function markNotifs(ids) {
  try { await MCPHost.api("api/notifications/read", { ids }); } catch (e) { MCPHost.toast(e.message); return; }
  if (!ids.length) { notifs.forEach(n => { n.read = true; }); S.notifications_unread = 0; }
  else ids.forEach(id => { const n = notifs.find(x => x.id === id); if (n && !n.read) { n.read = true; S.notifications_unread = Math.max(0, (S.notifications_unread || 0) - 1); } });
  renderBell(); renderNotifs();
}
$("np-all").addEventListener("click", () => markNotifs([]));
$("np-list").addEventListener("click", (e) => {
  const row = e.target.closest("[data-nid]"); if (!row) return;
  const n = notifs.find(x => String(x.id) === row.dataset.nid); if (!n) return;
  if (!n.read) markNotifs([n.id]);
  if (n.agent_id && agentById(n.agent_id)) select(n.agent_id);
});
function onNotification(ev) {
  const n = ev.notification || ev; if (!n || n.id == null) return;
  if (!notifs.some(x => x.id === n.id)) {
    notifs.unshift(n); sortNotifs();
    if (!n.read) S.notifications_unread = (S.notifications_unread || 0) + 1;
    if (n.urgency === "question" || n.urgency === "blocker") deskNotify(`${n.agent_name || "Agent"} (${n.urgency})`, n.text, n.agent_id, "n" + n.id);
  }
  renderBell(); if (!$("np").hidden) renderNotifs();
}

/* ---------- new agent form ---------- */
function newConfig() {   // options the user changed from the agent's default
  const c = {};
  $("n-opts").querySelectorAll("select[data-opt]").forEach(s => { if (s.value !== s.dataset.cur) c[s.dataset.opt] = s.value; });
  return c;
}
let newModel = { tools: [], dirs: [], approval_mode: "ask", builtin: true, self_join: false };
async function loadNewOptions(refresh) {
  const b = $("n-backend").value, box = $("n-opts");
  if (!b) { box.innerHTML = ""; return; }
  box.innerHTML = '<div class="muted small">loading models\u2026</div>';
  let r;
  try { r = refresh ? await MCPHost.api(`api/backends/${enc(b)}/options/refresh`, {}) : await MCPHost.api(`api/backends/${enc(b)}/options`); }
  catch (e) { r = { config_options: [], error: e.message }; }
  if ($("n-backend").value !== b) return;   // the user switched backend meanwhile
  const opts = r.config_options || [];
  const link = '<a class="refresh small" data-refresh title="Ask the agent again which models it offers">\u21BB refresh</a>';
  if (!opts.length) {
    box.innerHTML = `<label class="f">Model (optional)${link}</label><input id="n-model" type="text" placeholder="default" />` +
      (r.error ? `<div class="muted small">Could not list models: ${esc(r.error).slice(0, 200)}</div>` : "");
    return;
  }
  box.innerHTML = opts.map(o => `<label class="f">${esc(o.name)}${o.id === opts[0].id ? link : ""}</label>
    <select data-opt="${esc(o.id)}" data-cur="${esc(o.currentValue)}">${o.options.map(v => `<option value="${esc(v.value)}" title="${esc(v.description)}" ${String(v.value) === String(o.currentValue) ? "selected" : ""}>${esc(v.name)}</option>`).join("")}</select>
    <div class="muted small optdesc" data-desc="${esc(o.id)}"></div>`).join("") + (r.error ? `<div class="muted small">Using the cached list (refresh failed: ${esc(r.error).slice(0, 160)})</div>` : "");
  const show = (sel) => {
    const o = opts.find(x => x.id === sel.dataset.opt), v = o && o.options.find(x => String(x.value) === sel.value);
    box.querySelector(`[data-desc="${CSS.escape(sel.dataset.opt)}"]`).textContent = (v && v.description) || (o && o.description) || "";
  };
  box.querySelectorAll("select[data-opt]").forEach(show);
}
$("n-opts").addEventListener("change", (e) => {
  const t = e.target; if (!t.dataset.opt) return;
  const d = $("n-opts").querySelector(`[data-desc="${CSS.escape(t.dataset.opt)}"]`);
  const opt = t.options[t.selectedIndex]; d.textContent = opt ? (opt.title || "") : "";
});
$("n-opts").addEventListener("click", (e) => { if (e.target.closest("[data-refresh]")) loadNewOptions(true); });
$("n-backend").addEventListener("change", () => loadNewOptions(false));
const newAccess = makeAccess($("n-access"), () => newModel, () => $("n-cwd").value.trim(), () => {});
function openNew() {
  const sb = $("n-backend");
  sb.innerHTML = (S.backends || []).map(b => `<option value="${esc(b.id)}" ${b.available ? "" : "disabled"} title="${esc(b.detail)}">${esc(b.name || backendName(b.id))}${b.available ? "" : " (unavailable)"}</option>`).join("");
  const first = (S.backends || []).find(b => b.available); if (first) sb.value = first.id;
  newModel = { tools: [], dirs: [], approval_mode: "ask", builtin: true, self_join: false };
  $("n-err").textContent = "";
  newAccess.render();
  $("n-chans").innerHTML = S.channels.length ? "<h3>Channels (notify on mentions)</h3>" + S.channels.map(c =>
    `<label class="t"><input type="checkbox" data-nch="${esc(c.name)}"><span>#${esc(c.name)}</span></label>`).join("") : "";
  $("newwrap").classList.add("open");
  loadNewOptions(false);
}
$("new-btn").addEventListener("click", openNew);
$("new-close").addEventListener("click", () => $("newwrap").classList.remove("open"));
$("newwrap").addEventListener("mousedown", (e) => { if (e.target === $("newwrap")) $("newwrap").classList.remove("open"); });
$("n-cwd").addEventListener("input", () => newAccess.render());
$("newform").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = {
    backend: $("n-backend").value, name: $("n-name").value.trim(), cwd: $("n-cwd").value.trim(),
    model: $("n-model") ? $("n-model").value.trim() : "", config: newConfig(), prompt: $("n-prompt").value.trim(),
    tools: newModel.tools, dirs: newModel.dirs.filter(d => norm(d.path) !== norm($("n-cwd").value)), approval_mode: newModel.approval_mode,
    access: { builtin: newModel.builtin !== false, self_join: !!newModel.self_join },
    channels: [...$("n-chans").querySelectorAll("[data-nch]:checked")].map(x => ({ name: x.dataset.nch, notify: "mentions" })),
  };
  if (!body.backend) { $("n-err").textContent = "No backend available."; return; }
  if (!body.cwd) { $("n-err").textContent = "Working folder is required."; return; }
  $("n-go").disabled = true;
  try {
    const a = await api("api/agents", body);
    $("newwrap").classList.remove("open");
    $("n-name").value = ""; $("n-prompt").value = "";
    if (a && a.id) {
      if (!S.agents.some(x => x.id === a.id)) S.agents.push(a);
      select(a.id); pullChannelsSoon();
    }
  } catch (err) { $("n-err").textContent = err.message; }
  $("n-go").disabled = false;
});

/* ---------- render orchestration ---------- */
function renderAll() {
  const ch = !!selCh;
  $("chat").hidden = ch; $("chan").hidden = !ch; $("r-agent").hidden = ch; $("r-chan").hidden = !ch;
  renderList(); renderChannelList(); renderBell();
  if (ch) { renderChanHead(); renderMembers(); }
  else { renderHead(); renderStatus(); renderComposer(); renderApprovals(); renderRules(); renderAgentChans(); syncAccess(false); if (!sel) renderTranscript(false); }
}
function applyAgent(a) {
  const i = S.agents.findIndex(x => x.id === a.id);
  if (i >= 0) S.agents[i] = Object.assign(S.agents[i], a); else S.agents.push(a);
  renderList();
  if (a.id === sel) { renderHead(); renderStatus(); renderComposer(); syncAccess(false); }
  else if (selCh) { renderMembers(); }
}

/* ---------- live feed (SSE) + state long-poll ---------- */
function setConn(ok) {
  const c = $("conn"); c.textContent = ok ? "live" : "offline, retrying\u2026"; c.className = "live" + (ok ? "" : " off");
}
let es = null, esT = null;
function handleEvent(ev) {
  switch (ev.type) {
    case "transcript": if (ev.agent_id === sel) upsertItem(ev.item); break;
    case "agent": applyAgent(ev.agent); break;
    case "agent_deleted": {
      const id = ev.agent_id || ev.id;
      S.agents = S.agents.filter(a => a.id !== id);
      if (sel === id) selectDefault(); else renderAll();
      break;
    }
    case "approval":
      if (!S.pending.some(p => p.id === ev.approval.id)) S.pending.push(ev.approval);
      renderApprovals(); renderList(); break;
    case "approval_resolved":
      S.pending = S.pending.filter(p => p.id !== ev.id); renderApprovals(); renderList(); break;
    case "channel_message": onChannelMessage(ev); break;
    case "channel_members": {
      const c = S.channels.find(x => x.name === ev.channel);
      if (c && Array.isArray(ev.members)) { c.members = ev.members; if (c.name === selCh) { renderChanHead(); renderMembers(); } else renderAgentChans(); }
      else pullChannelsSoon();
      break;
    }
    case "notification": onNotification(ev); break;
    case "turn_finished": {
      const a = agentById(ev.agent_id);
      deskNotify(`${a ? a.name : "Agent"} finished`, ev.text || "Turn finished", ev.agent_id, "t" + ev.agent_id);
      break;
    }
  }
}
function startEvents() {
  if (es) es.close();
  clearTimeout(esT);
  // first connect: no `since`, so we start at "now" and don't replay history; reconnects replay what was missed
  es = new EventSource(lastSeq ? `api/events?since=${lastSeq}` : "api/events");
  es.onmessage = (m) => {
    if (m.lastEventId && +m.lastEventId > lastSeq) lastSeq = +m.lastEventId;
    let ev; try { ev = JSON.parse(m.data); } catch (e) { return; }
    handleEvent(ev);
  };
  es.onerror = () => { es.close(); esT = setTimeout(startEvents, 2000); };   // reopen with the fresh `since`
}
let inited = false;
async function loop() {
  while (true) {
    try {
      const s = await MCPHost.api(`api/state?since=${version}&wait=25`);
      version = s.version;
      S = Object.assign(S, { agents: s.agents || [], pending: s.pending || [], rules: s.rules || [], backends: s.backends || [], host_tools: s.host_tools || [],
        channels: s.channels || S.channels, notifications_unread: s.notifications_unread != null ? s.notifications_unread : S.notifications_unread, creator: s.creator || S.creator });
      setConn(true);
      if (!inited) { inited = true; applyHash(); }
      else if (selCh && !selChan()) selectDefault();
      else if (sel && !selAgent()) selectDefault();
      else renderAll();
    } catch (e) {
      setConn(false);
      await new Promise(r => setTimeout(r, 2000));
    }
  }
}
renderAll();
startEvents();
loadNotifs();
loop();
"""


def render_agents_page() -> str:
    return render_page("Agents", _BODY, style=_STYLE, script=_SCRIPT, plugin="agents")
