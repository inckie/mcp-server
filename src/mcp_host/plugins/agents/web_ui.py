"""Browser UI for the agents plugin: a control room for coding agents.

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
  .queued { display:flex; gap:6px; flex-wrap:wrap; margin-bottom:6px; }
  .queued .chip { color:var(--amber); border-color:var(--amber); max-width:260px; }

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

  /* new-agent overlay */
  #newwrap { position:fixed; inset:0; background:rgba(0,0,0,.5); z-index:40; display:none; align-items:flex-start; justify-content:center; padding-top:calc(var(--host-nav-h) + 20px); overflow:auto; }
  #newwrap.open { display:flex; }
  #newform { width:min(560px,94vw); background:var(--panel); border:1px solid var(--border); border-radius:10px; padding:16px; box-shadow:var(--shadow); margin-bottom:30px; }
  #newform label.f { display:block; margin:8px 0 2px; font-size:12px; color:var(--muted); }
  #newform input[type=text], #newform select, #newform textarea { width:100%; }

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
    <h2 class="ag-h">Agents <span class="sp"></span><span id="conn" class="live off">connecting…</span>
      <button id="list-toggle" class="sm ghost" type="button">Hide</button></h2>
    <div id="agents"></div>
    <button id="new-btn" class="primary" type="button" style="width:100%">+ New agent</button>
  </div>
  <div class="ag-col center" id="chat">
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
  <div class="ag-col" id="right">
    <h2 class="ag-h">Access <span class="sp"></span><span id="acc-who" class="live" style="display:none"></span></h2>
    <div id="access" class="acc"></div>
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

let S = { agents: [], pending: [], rules: [], backends: [], host_tools: [] };
let version = 0;
let sel = null;          // selected agent id
let cur = null;          // full agent (with transcript) for sel
let items = [];          // transcript items for sel
const expanded = new Set();

async function api(path, body) {
  try { return await MCPHost.api(path, body); }
  catch (e) { MCPHost.toast(e.message); throw e; }
}
const selAgent = () => S.agents.find(a => a.id === sel) || null;
const isRunning = (a) => !!a && RUNNING.includes(a.status);
const norm = (p) => String(p || "").replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
const clone = (o) => JSON.parse(JSON.stringify(o));
const statusLabel = (s) => String(s || "").replace(/_/g, " ");
const pill = (s) => `<span class="st ${esc(s)}">${esc(statusLabel(s))}</span>`;
const backendName = (b) => BACKEND_LABELS[b] || b;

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

/* ---------- agent list ---------- */
function pendingCount(id) { return S.pending.filter(p => p.agent_id === id).length; }
function renderList() {
  const box = $("agents");
  if (!S.agents.length) { box.innerHTML = '<div class="muted small" style="padding:6px 0 12px">No agents yet.</div>'; return; }
  box.innerHTML = S.agents.map(a => {
    const pc = a.pending_count != null ? a.pending_count : pendingCount(a.id);
    return `<div class="card ${a.id === sel ? "sel" : ""}" data-id="${esc(a.id)}">
      <div class="top"><span class="name ellip grow">${esc(a.name)}</span>
        ${pc ? `<span class="badge red" title="Pending approvals">${pc}</span>` : ""}
        <span class="badge">${esc(backendName(a.backend))}</span></div>
      <div class="top" style="margin-top:5px">${pill(a.status)}</div>
      <div class="line ellip" title="${esc(a.status_line)}">${esc(a.status_line || "")}</div>
      ${a.task ? `<div class="task ellip" title="${esc(a.task)}">${esc(a.task)}</div>` : ""}</div>`;
  }).join("");
  const total = S.pending.length;
  document.title = total ? `(${total}) Agents` : "Agents";
}
$("agents").addEventListener("click", (e) => {
  const c = e.target.closest(".card"); if (c) select(c.dataset.id);
});
$("list-toggle").addEventListener("click", () => {
  const l = $("agents"); l.classList.toggle("collapsed");
  $("list-toggle").textContent = l.classList.contains("collapsed") ? "Show" : "Hide";
});

/* ---------- selection / transcript ---------- */
async function select(id) {
  sel = id; cur = null; items = []; apprSig = ""; headHtml = "";
  try { location.hash = id || ""; } catch (e) {}
  renderAll();
  if (!id) return;
  try {
    const a = await api(`api/agents/${encodeURIComponent(id)}?transcript=200`);
    if (sel !== id) return;
    cur = a; items = (a.transcript || []).slice();
    renderTranscript(true);
    syncAccess(true);
  } catch (e) {}
}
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

/* ---------- header, status bar, composer ---------- */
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
  try { await api(`api/agents/${encodeURIComponent(a.id)}/config`, { configId: t.dataset.cfg, value: t.value }); MCPHost.toast("Option applied"); }
  catch (err) { headHtml = ""; renderHead(); }
});
$("chat-head").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-act]"); const a = selAgent(); if (!b || !a) return;
  const act = b.dataset.act, base = `api/agents/${encodeURIComponent(a.id)}/`;
  if (act === "delete") {
    if (!confirm(`Delete agent "${a.name}"? Its transcript is lost.`)) return;
    await api(base + "delete", {});
    S.agents = S.agents.filter(x => x.id !== a.id); select(S.agents[0] ? S.agents[0].id : null); return;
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
  try { await api(`api/agents/${encodeURIComponent(a.id)}/message`, { text }); }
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
      <h3>Host tools</h3>${tools}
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
    if (t.dataset.all) {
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
    await api(`api/agents/${encodeURIComponent(a.id)}/access`, { [field]: clone(accModel[field]) });
    MCPHost.toast(isRunning(a) ? "Access applied" : "Access saved");
  } catch (e) {}
});
function syncAccess(force) {
  const a = selAgent();
  const key = a ? a.id + "|" + a.cwd + "|" + JSON.stringify(a.access) + "|" + JSON.stringify((S.host_tools || []).map(t => t.name)) : "";
  if (!force && key === accKey) return;
  accKey = key;
  accModel = a && a.access ? clone(a.access) : null;
  if (accModel) { accModel.tools = accModel.tools || []; accModel.dirs = accModel.dirs || []; accModel.approval_mode = accModel.approval_mode || "ask"; }
  const who = $("acc-who");
  who.style.display = a ? "" : "none"; who.textContent = a ? a.name : "";
  liveAccess.render();
}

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

/* ---------- new agent form ---------- */
function newConfig() {   // options the user changed from the agent's default
  const c = {};
  $("n-opts").querySelectorAll("select[data-opt]").forEach(s => { if (s.value !== s.dataset.cur) c[s.dataset.opt] = s.value; });
  return c;
}
let newModel = { tools: [], dirs: [], approval_mode: "ask" };
async function loadNewOptions(refresh) {
  const b = $("n-backend").value, box = $("n-opts");
  if (!b) { box.innerHTML = ""; return; }
  box.innerHTML = '<div class="muted small">loading models\u2026</div>';
  let r;
  try { r = refresh ? await MCPHost.api(`api/backends/${encodeURIComponent(b)}/options/refresh`, {}) : await MCPHost.api(`api/backends/${encodeURIComponent(b)}/options`); }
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
  newModel = { tools: [], dirs: [], approval_mode: "ask" };
  $("n-err").textContent = "";
  newAccess.render();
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
      select(a.id);
    }
  } catch (err) { $("n-err").textContent = err.message; }
  $("n-go").disabled = false;
});

/* ---------- render orchestration ---------- */
function renderAll() {
  renderList(); renderHead(); renderStatus(); renderComposer(); renderApprovals(); renderRules(); syncAccess(false);
  if (!sel) renderTranscript(false);
}
function applyAgent(a) {
  const i = S.agents.findIndex(x => x.id === a.id);
  if (i >= 0) S.agents[i] = Object.assign(S.agents[i], a); else S.agents.push(a);
  renderList();
  if (a.id === sel) { renderHead(); renderStatus(); renderComposer(); syncAccess(false); }
}

/* ---------- live feed (SSE) + state long-poll ---------- */
function setConn(ok) {
  const c = $("conn"); c.textContent = ok ? "live" : "offline, retrying\u2026"; c.className = "live" + (ok ? "" : " off");
}
let es = null;
function startEvents() {
  if (es) es.close();
  es = new EventSource("api/events");
  es.onmessage = (m) => {
    let ev; try { ev = JSON.parse(m.data); } catch (e) { return; }
    if (ev.type === "transcript") { if (ev.agent_id === sel) upsertItem(ev.item); }
    else if (ev.type === "agent") applyAgent(ev.agent);
    else if (ev.type === "approval") {
      if (!S.pending.some(p => p.id === ev.approval.id)) S.pending.push(ev.approval);
      renderApprovals(); renderList();
    } else if (ev.type === "approval_resolved") {
      S.pending = S.pending.filter(p => p.id !== ev.id); renderApprovals(); renderList();
    }
  };
  es.onerror = () => { /* EventSource retries on its own; state loop drives the indicator */ };
}
async function loop() {
  while (true) {
    try {
      const s = await MCPHost.api(`api/state?since=${version}&wait=25`);
      version = s.version;
      S = Object.assign(S, { agents: s.agents || [], pending: s.pending || [], rules: s.rules || [], backends: s.backends || [], host_tools: s.host_tools || [] });
      setConn(true);
      if (sel && !selAgent()) { select(S.agents[0] ? S.agents[0].id : null); }
      else if (!sel && S.agents.length) { const h = (location.hash || "").slice(1); select(S.agents.some(a => a.id === h) ? h : S.agents[0].id); }
      else renderAll();
    } catch (e) {
      setConn(false);
      await new Promise(r => setTimeout(r, 2000));
    }
  }
}
renderAll();
startEvents();
loop();
"""


def render_agents_page() -> str:
    return render_page("Agents", _BODY, style=_STYLE, script=_SCRIPT, plugin="agents")
