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
  .divider { display:flex; align-items:center; gap:8px; color:var(--muted); font-size:11px; margin:10px 0; }
  .divider::before, .divider::after { content:""; flex:1; border-top:1px solid var(--border, #444); opacity:.6; }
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
  .acc .dir { display:flex; gap:6px; align-items:center; margin-bottom:5px; min-width:0; }
  .acc .dir code { flex:1 1 0; min-width:0; font-size:12px; font-family:ui-monospace,Consolas,monospace; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; direction:ltr; }
  .acc .dir select, .acc .frow select, #newform .acc .dir select, #newform .acc .frow select { flex:none; width:110px; }
  .acc .dir button, .acc .frow button { flex:none; }
  .acc .dir .lock { flex:none; width:110px; text-align:center; }
  .acc .frow { display:flex; gap:6px; align-items:center; min-width:0; margin-top:4px; }
  .acc .frow input[type=text], #newform .acc .frow input[type=text] { flex:1 1 0; min-width:0; width:auto; }
  .acc select, .acc input[type=text] { padding:2px 6px; font-size:12px; }
  .acc input[type=checkbox] { padding:0; }
  .acc .grp.bi { display:block; }
  .acc .grp.bi .gh .cnt { margin-left:auto; }
  .acc details.grp > summary .ctl { margin-left:auto; display:flex; align-items:center; gap:6px; flex:none; }
  .acc details.grp > summary .nm { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .acc details.grp > summary .cnt { margin-left:0; }
  .acc select.mode, #newform .acc select.mode { width:auto; }
  .acc .trow { display:flex; align-items:center; gap:6px; font-size:12px; padding:2px 0 2px 4px; min-width:0; }
  .acc .trow label { flex:1 1 0; min-width:0; display:flex; align-items:center; gap:6px; }
  .acc .trow label span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .acc .trow select, #newform .acc .trow select { flex:none; width:auto; max-width:150px; }
  .acc .trow select.custom { border-color:var(--amber); color:var(--amber); }
  .acc .trow a.rl { cursor:pointer; font-size:11px; flex:none; }
  .acc .trow.off > label span { color:var(--muted); }
  .acc .trow.off select { visibility:hidden; }
  .sw { position:relative; display:inline-block; width:28px; height:16px; flex:none; }
  .sw input { opacity:0; width:0; height:0; position:absolute; }
  .sw i { position:absolute; inset:0; border-radius:999px; background:var(--border); cursor:pointer; transition:background .15s; }
  .sw i::after { content:""; position:absolute; left:2px; top:2px; width:12px; height:12px; border-radius:50%; background:#fff; transition:left .15s; }
  .sw input:checked + i { background:var(--accent); }
  .sw input:checked + i::after { left:14px; }
  .sw input.part + i { background:var(--accent); opacity:.55; }
  .sw input:disabled + i { opacity:.4; cursor:default; }
  .appr .grpbtn { display:inline-flex; gap:0; align-items:stretch; }
  .appr .grpbtn button { border-top-right-radius:0; border-bottom-right-radius:0; }
  .appr .grpbtn select { border-top-left-radius:0; border-bottom-left-radius:0; border-left:0; font-size:12px; padding:2px 4px; }
  .rfilter { display:inline-flex; gap:6px; align-items:center; margin:4px 0; }
  table.rules { font-size:12px; }
  table.rules td, table.rules th { padding:3px 4px; }
  .d-allow { color:var(--green); } .d-deny { color:var(--red); }
  details.rules { margin-top:14px; border-top:1px solid var(--border); padding-top:8px; }
  details.rules summary { cursor:pointer; font-weight:600; color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.05em; }

  /* pods: header, tabs, thread panel, blackboard */
  .pod-goal { padding:10px 14px 12px; border-bottom:1px solid var(--border); font-size:13px; color:var(--text); }
  .pod-goal .gtxt { overflow-wrap:anywhere; max-height:7.5em; overflow:auto; }
  .pod-goal textarea { width:100%; min-height:70px; resize:vertical; }
  .pod-goal a.ed { cursor:pointer; font-size:12px; margin-left:8px; }
  .pod-tabs { display:flex; gap:2px; padding:0 10px; border-bottom:1px solid var(--border); }
  button.tab { border:none; border-bottom:2px solid transparent; border-radius:0; background:none; color:var(--muted); padding:8px 12px; font-weight:600; }
  button.tab:hover { color:var(--text); background:none; }
  button.tab.on { color:var(--text); border-bottom-color:var(--accent); }
  button.tab .badge { margin-left:5px; }
  .badge.cnt { background:var(--hover-strong); color:var(--muted); border-color:transparent; }
  .chrow .badge.cnt { font-size:10px; }
  .ag-h.sub { margin-top:18px; }
  .cm .replies { margin:3px 0 0 29px; font-size:12px; }
  .cm .replies a { cursor:pointer; font-weight:600; }
  #thread-panel { display:flex; flex-direction:column; min-height:0; margin-bottom:14px; }
  #th-list { max-height:52vh; overflow:auto; border:1px solid var(--border); border-radius:10px; padding:8px 10px; background:var(--panel); }
  #th-list .cm .cm-t { margin-left:29px; }
  #thread-panel textarea { width:100%; margin-top:8px; resize:vertical; min-height:44px; }
  #pod-members { padding:14px; overflow:auto; flex:1; min-height:0; max-width:560px; }
  #board { display:flex; flex-direction:column; flex:1; min-height:0; }
  .bd-bar { display:flex; gap:8px; flex-wrap:wrap; align-items:center; padding:10px 14px; border-bottom:1px solid var(--border); }
  .bd-bar select, .bd-bar input { padding:3px 8px; font-size:12px; }
  .bd-bar input[type=search] { min-width:150px; flex:1; max-width:280px; }
  #bd-list { flex:1; min-height:0; overflow:auto; padding:14px; }
  #bd-list .bd-in { max-width:820px; margin:0 auto; display:flex; flex-direction:column; gap:10px; }
  .bi { border:1px solid var(--border); border-radius:12px; background:var(--panel); padding:12px 14px; }
  .bi:hover { box-shadow:var(--shadow); }
  .bi.archived { opacity:.6; }
  .bi .bh { display:flex; align-items:center; gap:8px; }
  .bi .ki { width:26px; height:26px; border-radius:8px; background:var(--hover-strong); display:inline-flex; align-items:center; justify-content:center; color:var(--muted); flex:none; }
  .bi .bt { font-weight:700; font-size:14px; overflow-wrap:anywhere; }
  .bi .bn { margin:8px 0 0; overflow-wrap:anywhere; font-size:13px; }
  .bi .bn pre { margin:6px 0; }
  .bi .bm { margin-top:8px; display:flex; gap:6px; flex-wrap:wrap; align-items:center; font-size:12px; color:var(--muted); }
  .bi .uri { font-family:ui-monospace,Consolas,monospace; font-size:11px; background:var(--pre-bg); border-radius:6px; padding:1px 6px; overflow-wrap:anywhere; }
  .bi .ba { margin-top:10px; display:flex; gap:6px; flex-wrap:wrap; }
  .bi .pv { margin-top:10px; border:1px solid var(--border); border-radius:8px; overflow:hidden; }
  .bi .pv pre { margin:0; max-height:300px; overflow:auto; white-space:pre-wrap; word-break:break-all; padding:8px; }
  .bi .pv img { display:block; max-width:100%; max-height:360px; margin:0 auto; }
  .st.open { color:var(--accent); border-color:var(--accent); }
  .st.claimed { color:var(--amber); border-color:var(--amber); background:var(--amber-soft); }
  .st.done { color:var(--green); border-color:var(--green); background:var(--green-soft); }
  .st.archived { color:var(--muted); }
  a.btn { display:inline-block; padding:2px 8px; font-size:12px; border:1px solid var(--border); border-radius:6px; color:var(--text); }
  a.btn:hover { border-color:var(--accent); text-decoration:none; }
  .chk { display:inline-flex; align-items:center; gap:5px; margin:2px 10px 2px 0; font-size:12px; }

  /* overlays */
  #podwrap, #bpwrap { position:fixed; inset:0; background:rgba(0,0,0,.5); z-index:40; display:none; align-items:flex-start; justify-content:center; padding-top:calc(var(--host-nav-h) + 20px); overflow:auto; }
  #podwrap.open, #bpwrap.open { display:flex; }
  #podform, #bpform { width:min(560px,94vw); background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:16px; box-shadow:var(--shadow); margin-bottom:30px; }
  #podform label.f, #bpform label.f { display:block; margin:8px 0 2px; font-size:12px; color:var(--muted); }
  #podform input[type=text], #podform textarea, #bpform input[type=text], #bpform input[type=url], #bpform textarea, #bpform select { width:100%; }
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
    <h2 class="ag-h" style="margin-top:18px">Pods <span class="sp"></span><button id="pod-add" class="sm" type="button" title="New pod">+</button></h2>
    <div id="pods"></div>
    <h2 class="ag-h sub">Channels <span class="sp"></span><button id="ch-add" class="sm" type="button" title="New channel">+</button></h2>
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
      <div class="pod-goal" id="pod-goal" hidden></div>
      <div class="pod-tabs" id="pod-tabs" hidden></div>
      <div class="view" id="v-chat">
        <div id="cm-list"></div>
        <div class="composer rel">
          <div id="mpop" hidden></div>
          <textarea id="cmsg" rows="2" placeholder="Message the channel as you (Enter sends, Shift+Enter for a new line, @ to mention)"></textarea>
        </div>
      </div>
      <div class="view" id="board" hidden>
        <div class="bd-bar">
          <select id="bf-kind"><option value="">All kinds</option><option value="note">Notes</option><option value="data">Data</option></select>
          <select id="bf-status"><option value="">Active</option><option value="open">Open</option><option value="claimed">Claimed</option><option value="done">Done</option><option value="archived">Archived</option><option value="all">All statuses</option></select>
          <select id="bf-tag"><option value="">All tags</option></select>
          <input id="bf-q" type="search" placeholder="Search the board" />
          <span class="grow"></span>
          <button id="bd-post" class="primary sm" type="button">+ Post</button>
        </div>
        <div id="bd-list"></div>
      </div>
      <div class="view" id="pod-members" hidden></div>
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
      <div id="thread-panel" hidden>
        <h2 class="ag-h"><span id="th-title">Thread</span><span class="sp"></span><button id="th-close" class="sm ghost" type="button">Close</button></h2>
        <div id="th-list"></div>
        <textarea id="tmsg" rows="2" placeholder="Reply in thread (Enter sends)"></textarea>
      </div>
      <div id="r-empty" class="muted small" hidden>Open a thread from the chat to read and reply here.</div>
      <div id="members-wrap"><h2 class="ag-h">Members</h2>
      <div id="members"></div></div>
    </div>
  </div>
</div>

<div id="np" hidden>
  <div class="np-h"><b>Notifications</b><span class="sp grow"></span><button id="np-all" class="sm" type="button">Mark all read</button></div>
  <div id="np-list"></div>
  <label class="np-f small muted"><input type="checkbox" id="desk" /> Enable desktop alerts</label>
</div>

<div id="podwrap">
  <form id="podform" autocomplete="off">
    <h2 class="ag-h">New pod <span class="sp"></span><button type="button" class="sm ghost" id="pod-close">Close</button></h2>
    <label class="f">Name</label><input id="pod-name" type="text" placeholder="e.g. api-redesign" />
    <label class="f">Goal (what this pod is for)</label><textarea id="pod-goal-in" rows="4"></textarea>
    <label class="f">Initial members</label>
    <div id="pod-mem"></div>
    <div class="row" style="margin-top:14px"><button class="primary" type="submit" id="pod-go">Create pod</button>
      <span class="muted small" id="pod-err"></span></div>
  </form>
</div>

<div id="bpwrap">
  <form id="bpform" autocomplete="off">
    <h2 class="ag-h">Post to the blackboard <span class="sp"></span><button type="button" class="sm ghost" id="bp-close">Close</button></h2>
    <div class="row"><label class="chk"><input type="radio" name="bp-kind" value="note" checked> Note</label>
      <label class="chk"><input type="radio" name="bp-kind" value="data"> Data</label></div>
    <label class="f">Title</label><input id="bp-title" type="text" />
    <label class="f" id="bp-note-l">Note</label><textarea id="bp-note" rows="3"></textarea>
    <div id="bp-data" hidden>
      <label class="f">Source</label>
      <select id="bp-src"><option value="text">Text content</option><option value="file">File upload</option><option value="uri">URI reference</option></select>
      <textarea id="bp-text" rows="5" style="margin-top:6px"></textarea>
      <input id="bp-file" type="file" style="margin-top:6px" hidden />
      <input id="bp-uri" type="text" placeholder="pod://, file:///, https://..." style="margin-top:6px" hidden />
    </div>
    <label class="f">Tags (comma separated)</label><input id="bp-tags" type="text" />
    <label class="f">For (notify these members)</label>
    <div id="bp-for"></div>
    <div class="row" style="margin-top:14px"><button class="primary" type="submit" id="bp-go">Post</button>
      <span class="muted small" id="bp-err"></span></div>
  </form>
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
let podTab = "chat";     // chat | board | members (pods only)
let thRoot = null;       // root message id of the open thread (side panel)
let thMsgs = [];         // messages of the open thread
let board = [];          // blackboard items of the selected pod
let goalEdit = false;    // the pod goal is being edited inline
const previews = {};     // board item id -> {state, kind, text}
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
const isPod = (c) => !!c && c.kind === "pod";
function renderChannelList() {
  const row = (c) => {
    const u = c.unread || 0, pod = isPod(c);
    return `<div class="chrow ${c.name === selCh ? "sel" : ""} ${u ? "unread" : ""}" data-ch="${esc(c.name)}" title="${esc(pod ? c.goal : c.topic)}">
      <span class="grow ellip">${pod ? "" : "#"}${esc(c.name)}</span>${pod && c.open_items ? `<span class="badge cnt" title="Open board items">${c.open_items}</span>` : ""}${u ? `<span class="badge red">${u > 99 ? "99+" : u}</span>` : ""}</div>`;
  };
  const pods = S.channels.filter(isPod), chans = S.channels.filter(c => !isPod(c));
  $("pods").innerHTML = pods.length ? pods.map(row).join("") : '<div class="muted small">No pods yet.</div>';
  $("channels").innerHTML = chans.length ? chans.map(row).join("") : '<div class="muted small">No channels.</div>';
}
for (const id of ["channels", "pods"]) $(id).addEventListener("click", (e) => {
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
  sel = id; selCh = null; cur = null; items = []; apprSig = ""; headHtml = ""; acSig = ""; thRoot = null;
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
  sel = null; cur = null; selCh = name; chMsgs = []; mSig = ""; hidePop(); closeNotifs();
  thRoot = null; thMsgs = []; podTab = "chat"; goalEdit = false; board = []; tabsHtml = "";
  setHash("channel/" + enc(name));
  renderAll(); renderMsgs(true);
  if (isPod(selChan())) loadBoard(name);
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
    case "divider": return `<div class="divider" data-id="${id}">${esc(it.text)}</div>`;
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
function shareSel() { return '<select class="share sm" title="Who the saved rule applies to"><option value="agent">this agent</option><option value="all">all agents</option></select>'; }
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
        <button class="allow sm" data-d="allow" data-s="call">Allow once</button>
        <span class="grpbtn"><button class="allow sm" data-d="allow" data-s="tool" title="Allow ${esc(r.tool_name)} with any arguments">Allow this tool (any arguments)</button>${shareSel()}</span>
        ${r.toolbox ? `<span class="grpbtn"><button class="allow sm" data-d="allow" data-s="toolbox" title="Allow every tool of ${esc(r.toolbox.label)}">Allow whole toolbox: ${esc(r.toolbox.label)}</button>${shareSel()}</span>` : ""}
      </div>
      <div class="row" style="margin-top:6px">
        <span class="grpbtn"><button class="allow sm" data-d="allow" data-s="pattern" title="Allow only calls matching this pattern">Allow matching pattern</button>${shareSel()}</span>
        <input class="pat sm" type="text" value="${esc(r.suggested_pattern)}" title="Pattern saved by 'Allow matching pattern'" />
      </div>
      <div class="row" style="margin-top:6px">
        <button class="deny sm" data-d="deny" data-r="none">Deny</button>
        <button class="deny sm" data-d="deny" data-r="none" data-note="1">Deny with note</button>
      </div></div>`).join("");
}
$("approvals").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-d]"); if (!b) return;
  const box = b.closest(".appr");
  const body = { id: box.dataset.id, decision: b.dataset.d, scope: b.dataset.s || "call" };
  const share = b.closest(".grpbtn") && b.closest(".grpbtn").querySelector(".share");
  if (share) body.share = share.value;
  if (body.scope === "pattern") body.pattern = box.querySelector(".pat").value;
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
const perToolGroups = new Set(); // toolboxes the user switched to "Per tool"
let rulesFilter = "";            // tool id ("plugin.capability") the rules list is filtered to
function makeAccess(box, getModel, getCwd, onChange, getCustom) {
  const customOf = () => (getCustom && getCustom()) || {};
  const modeOf = (m, p, name) => (m.tool_modes || {})[name] || (m.tool_modes || {})[p + ".*"] || (m.tool_modes || {})["*"] || "allow";
  const granted = (m, p, name) => m.tools.includes(p + ".*") || m.tools.includes(name) || m.tools.includes("*");
  function render() {
    const m = getModel(); if (!m) { box.innerHTML = '<div class="muted small">Select an agent.</div>'; return; }
    m.tool_modes = m.tool_modes || {};
    const cwd = getCwd(), custom = customOf();
    const byPlugin = {};
    (S.host_tools || []).forEach(t => { (byPlugin[t.plugin] = byPlugin[t.plugin] || []).push(t); });
    const tools = Object.keys(byPlugin).sort().map(p => {
      const list = byPlugin[p], on = list.filter(t => granted(m, p, t.name));
      const n = on.length, all = n === list.length && n > 0;
      const modes = new Set(on.map(t => modeOf(m, p, t.name)));
      const mixed = modes.size > 1 || on.some(t => custom[t.name]);
      const sel = perToolGroups.has(p) || mixed ? "per" : (modes.has("ask") ? "ask" : "allow");
      const rows = list.map(t => {
        const g = granted(m, p, t.name), c = custom[t.name], md = modeOf(m, p, t.name);
        const tip = c ? "Custom approval rules:\n" + c.join("\n") + "\n(base mode: " + (md === "ask" ? "ask before running" : "always allow") + ")" : "";
        return `<div class="trow ${g ? "" : "off"}"><label title="${esc(t.description)}"><input type="checkbox" data-tool="${esc(t.name)}" ${g ? "checked" : ""}><span>${esc(t.name.slice(p.length + 1) || t.name)}</span></label>
          ${c ? `<a class="rl muted" data-rules="${esc(t.name)}" title="Show these rules in the Rules list">rules</a>` : ""}
          <select data-tmode="${esc(t.name)}" class="${c ? "custom" : ""}" ${c ? `title="${esc(tip)}"` : ""}>
            ${c ? `<option value="custom" selected>Custom rule</option>` : ""}
            <option value="ask" ${!c && md === "ask" ? "selected" : ""}>Ask before running</option>
            <option value="allow" ${!c && md === "allow" ? "selected" : ""}>Always allow</option></select></div>`;
      }).join("");
      return `<details class="grp" data-grp="${esc(p)}" ${openGroups.has(p) ? "open" : ""}>
        <summary><label class="sw" onclick="event.stopPropagation()" title="${all ? "Revoke" : "Grant"} every tool of ${esc(p)}"><input type="checkbox" data-all="${esc(p)}" class="${n && !all ? "part" : ""}" ${n ? "checked" : ""}><i></i></label>
          <span class="nm">${esc(p)}</span><span class="cnt muted small">${n}/${list.length}</span>
          <span class="ctl"><select class="mode" data-gmode="${esc(p)}" ${n ? "" : "disabled"} title="How calls to this toolbox are approved">
            <option value="allow" ${sel === "allow" ? "selected" : ""}>Allow all</option>
            <option value="ask" ${sel === "ask" ? "selected" : ""}>Ask all</option>
            <option value="per" ${sel === "per" ? "selected" : ""}>Per tool</option></select></span></summary>` + rows + "</details>";
    }).join("") || '<div class="muted small">No host tools available.</div>';
    const dirs = m.dirs.map((d, i) => norm(d.path) === norm(cwd) ? "" :
      `<div class="dir"><code title="${esc(d.path)}">${esc(d.path)}</code>
        <select data-mode="${i}"><option value="read" ${d.mode === "read" ? "selected" : ""}>read</option><option value="rw" ${d.mode === "rw" ? "selected" : ""}>read-write</option></select>
        <button class="sm bad" type="button" data-rm="${i}" title="Remove folder">\u2715</button></div>`).join("");
    box.innerHTML = `
      <h3>Tools</h3>
      <div class="grp bi"><div class="gh"><label class="sw" title="Give the agent its built-in chat, board and notify tools"><input type="checkbox" data-builtin ${m.builtin !== false ? "checked" : ""}><i></i></label>
        <span>Agent built-ins</span><span class="cnt muted small" title="chat_*, board_*, notify_creator">chat, board, notify</span></div>
        <label class="t" title="Lets the agent call chat_join / chat_leave itself"><input type="checkbox" data-selfjoin ${m.self_join ? "checked" : ""} ${m.builtin === false ? "disabled" : ""}><span>Agent may join/leave channels itself</span></label>
        <label class="t" title="Gives the agent agent_spawn: new agents ask before every tool call and get at most its host tools"><input type="checkbox" data-spawn ${m.spawn ? "checked" : ""} ${m.builtin === false ? "disabled" : ""}><span>Agent may start new agents</span></label></div>
      ${tools}
      <h3>Folders</h3>
      <div class="muted small">Working folder (read-write, always granted)</div>
      <div class="dir"><code title="${esc(cwd)}">${esc(cwd || "(enter the working folder above)")}</code><span class="lock" title="Always granted">\uD83D\uDD12 read-write</span></div>
      <div class="muted small hint">Extra folders this agent may use</div>
      ${dirs}
      <div class="frow"><input type="text" data-newpath placeholder="Add folder path" />
        <select data-newmode><option value="read">read</option><option value="rw">read-write</option></select>
        <button class="sm" type="button" data-add>Add</button></div>
      <h3>Approval mode</h3>
      <select data-approval style="width:100%">${Object.keys(MODE_LABELS).map(k => `<option value="${k}" ${m.approval_mode === k ? "selected" : ""}>${esc(MODE_LABELS[k])}</option>`).join("")}</select>`;
  }
  box.addEventListener("toggle", (e) => {
    const d = e.target; if (!d.dataset || !d.dataset.grp) return;
    d.open ? openGroups.add(d.dataset.grp) : openGroups.delete(d.dataset.grp);
  }, true);
  // a click on the mode select inside a <summary> must not fold the toolbox
  box.addEventListener("click", (e) => { if (e.target.closest("summary .ctl")) e.preventDefault(); });
  const toolsOf = (p) => (S.host_tools || []).filter(t => t.plugin === p);
  function setMode(m, p, name, val) {   // one tool's mode; the toolbox default is p.*
    const star = m.tool_modes[p + ".*"] || "allow";
    if (val === star) delete m.tool_modes[name]; else m.tool_modes[name] = val;
  }
  function setToolbox(m, p, val) {      // every tool of a toolbox to one mode
    Object.keys(m.tool_modes).forEach(k => { if (k.startsWith(p + ".")) delete m.tool_modes[k]; });
    if (val === "ask") m.tool_modes[p + ".*"] = "ask";
  }
  box.addEventListener("change", (e) => {
    const m = getModel(); if (!m) return; const t = e.target;
    m.tool_modes = m.tool_modes || {};
    if (t.hasAttribute("data-builtin")) {
      m.builtin = t.checked; render(); onChange("builtin");
    } else if (t.hasAttribute("data-selfjoin")) {
      m.self_join = t.checked; onChange("self_join");
    } else if (t.hasAttribute("data-spawn")) {
      m.spawn = t.checked; onChange("spawn");
    } else if (t.dataset.all) {
      const p = t.dataset.all, on = toolsOf(p).filter(x => granted(m, p, x.name)).length;
      const grantAll = !(on === toolsOf(p).length && on > 0);
      m.tools = m.tools.filter(x => !x.startsWith(p + "."));
      if (grantAll) m.tools.push(p + ".*");
      render(); onChange("tools");
    } else if (t.dataset.tool) {
      const name = t.dataset.tool, p = name.split(".")[0], list = toolsOf(p);
      let names = list.filter(x => granted(m, p, x.name)).map(x => x.name);   // explicit grants of this toolbox
      names = names.filter(x => x !== name);
      if (t.checked) names.push(name);
      m.tools = m.tools.filter(x => !x.startsWith(p + "."));
      if (names.length === list.length && list.length) m.tools.push(p + ".*"); else names.forEach(x => m.tools.push(x));
      render(); onChange("tools");
    } else if (t.dataset.gmode) {
      const p = t.dataset.gmode;
      if (t.value === "per") perToolGroups.add(p); else { perToolGroups.delete(p); setToolbox(m, p, t.value); }
      openGroups.add(p);
      render(); if (t.value !== "per") onChange("tool_modes");
    } else if (t.dataset.tmode) {
      if (t.value === "custom") return;
      const name = t.dataset.tmode, p = name.split(".")[0];
      setMode(m, p, name, t.value);
      render(); onChange("tool_modes");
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
    const rm = e.target.closest("[data-rm]"), rl = e.target.closest("[data-rules]");
    if (rm) { m.dirs.splice(+rm.dataset.rm, 1); render(); onChange("dirs"); }
    else if (rl) { showRules(rl.dataset.rules); }
    else if (e.target.closest("[data-add]")) addDir();
  });
  box.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.hasAttribute("data-newpath")) { e.preventDefault(); addDir(); }
  });
  return { render };
}
function showRules(toolId) {   // filter the Rules list to one host tool and scroll to it
  rulesFilter = toolId; renderRules();
  const d = document.querySelector("details.rules"); if (d) { d.open = true; d.scrollIntoView({ behavior: "smooth", block: "nearest" }); }
}

let accModel = null, accKey = "";
const liveAccess = makeAccess($("access"), () => accModel, () => (selAgent() || {}).cwd || "", async (field) => {
  const a = selAgent(); if (!a || !accModel) return;
  try {
    await api(`api/agents/${enc(a.id)}/access`, { [field]: clone(accModel[field]) });
    MCPHost.toast(isRunning(a) ? "Access applied" : "Access saved");
  } catch (e) {}
}, () => (selAgent() || {}).custom_rules || {});
function syncAccess(force) {
  const a = selAgent();
  const key = a ? a.id + "|" + a.cwd + "|" + JSON.stringify(a.access) + "|" + JSON.stringify(a.custom_rules || {}) + "|" + JSON.stringify((S.host_tools || []).map(t => t.name)) : "";
  if (!force && key === accKey) return;
  accKey = key;
  accModel = a && a.access ? clone(a.access) : null;
  if (accModel) { accModel.tools = accModel.tools || []; accModel.tool_modes = accModel.tool_modes || {}; accModel.dirs = accModel.dirs || []; accModel.approval_mode = accModel.approval_mode || "ask"; if (accModel.builtin == null) accModel.builtin = true; accModel.self_join = !!accModel.self_join; accModel.spawn = !!accModel.spawn; }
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
function globRe(g) { return new RegExp("^" + g.split("*").map(x => x.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join(".*") + "$"); }
function ruleCovers(r, toolId) {   // does a rule's tool glob cover this host tool under any backend's naming
  const t = (S.host_tools || []).find(x => x.name === toolId); if (!t || !t.mcp_name) return false;
  const re = globRe(r.tool);
  return ["mcp__host__", "mcp_host_"].some(pre => re.test(pre + t.mcp_name));
}
function renderRules() {
  const names = {}; S.agents.forEach(a => { names[a.id] = a.name; });
  const rules = rulesFilter ? S.rules.filter(r => ruleCovers(r, rulesFilter) && (!r.agent_id || r.agent_id === sel)) : S.rules;
  const flt = rulesFilter ? `<div class="rfilter small"><span class="chip">${esc(rulesFilter)}</span><a data-clrf class="muted" style="cursor:pointer">show all \u2715</a></div>` : "";
  $("rules").innerHTML = flt + (rules.length ? `<table class="rules"><tr><th>Tool</th><th>Pattern</th><th></th><th>Scope</th><th></th></tr>` +
    rules.map(r => `<tr><td>${esc(r.tool)}</td><td>${esc(r.pattern)}</td><td class="d-${esc(r.decision)}">${esc(r.decision)}</td>
      <td>${r.agent_id ? esc(names[r.agent_id] || r.agent_id) : "always"}</td>
      <td><button class="sm ghost" data-del="${esc(r.id)}" title="Delete rule">\u2715</button></td></tr>`).join("") + "</table>"
    : '<div class="muted small">No rules yet.</div>');
}
$("rules").addEventListener("click", async (e) => {
  if (e.target.closest("[data-clrf]")) { rulesFilter = ""; renderRules(); return; }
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
  const pod = isPod(c);
  h.innerHTML = `<span class="title">${pod ? "" : "#"}${esc(c.name)}</span>${pod ? '<span class="badge">pod</span>' : ""}
    <span class="muted ellip grow" title="${esc(c.topic)}">${esc(pod ? "" : c.topic || "")}</span>
    ${c.name !== "general" ? `<button class="sm bad" data-delch="1">Delete ${pod ? "pod" : "channel"}</button>` : ""}
    ${pod ? "" : `<div class="row" style="flex-basis:100%;gap:5px">${chips}</div>`}`;
  renderPodGoal(); renderPodTabs(); applyChanView();
}
$("cn-head").addEventListener("click", async (e) => {
  const chip = e.target.closest("[data-agent]"); if (chip) return select(chip.dataset.agent);
  if (!e.target.closest("[data-delch]")) return;
  const c = selChan(); if (!c) return;
  if (!confirm(isPod(c) ? `Delete pod ${c.name}, its messages and its blackboard (stored objects too)?` : `Delete channel #${c.name} and all its messages?`)) return;
  try {
    await api(`api/channels/${enc(c.name)}/delete`, {});
    S.channels = S.channels.filter(x => x.name !== c.name); selectDefault();
  } catch (err) {}
});
function chMsgHtml(m, inThread) {
  const mine = m.sender === creatorName(), ag = senderAgent(m);
  const who = ag ? `<a class="who" data-agent="${esc(ag.id)}" title="Open agent">${esc(m.sender)}</a>` : `<span class="who ${mine ? "me" : ""}">${esc(m.sender)}</span>`;
  const n = m.reply_count || 0;
  const act = inThread ? "" : `<a class="act muted" data-thread="${esc(m.id)}">Reply</a>`;
  const reps = !inThread && n ? `<div class="replies"><a data-thread="${esc(m.id)}">${n} ${n === 1 ? "reply" : "replies"}</a>${m.last_reply_at ? ` <span class="muted">last ${esc(fmtTime(m.last_reply_at))}</span>` : ""}</div>` : "";
  return `<div class="cm" data-id="${esc(m.id)}"><div class="cm-h">${avatar(m.sender)}${who}<span class="muted">${esc(fmtTime(m.created_at))}</span>
    ${act}</div><div class="cm-t">${hlMentions(md(m.text))}</div>${reps}</div>`;
}
const isReply = (m) => m.thread_id != null && m.thread_id !== m.id;
function renderMsgs(scroll) {
  const l = $("cm-list"), roots = chMsgs.filter(m => !isReply(m));
  const atBottom = scroll || l.scrollHeight - l.scrollTop - l.clientHeight < 60;
  l.innerHTML = selCh ? (roots.length ? roots.map(m => chMsgHtml(m, false)).join("") : '<div class="sys">No messages yet.</div>') : "";
  if (atBottom) l.scrollTop = l.scrollHeight;
}
$("cm-list").addEventListener("click", (e) => {
  const a = e.target.closest("[data-agent]"); if (a) return select(a.dataset.agent);
  const r = e.target.closest("[data-thread]");
  if (r) openThread(+r.dataset.thread);
});

/* ---------- threads (side panel) ---------- */
async function openThread(id) {
  const name = selCh; if (!name || id == null) return;
  thRoot = id; thMsgs = []; renderThread(true); applyChanView();
  try {
    const r = await api(`api/channels/${enc(name)}/messages?thread_id=${id}&limit=200`);
    if (selCh !== name || thRoot !== id) return;
    thMsgs = r.messages || []; thMsgs.forEach(m => seenMsgs.add(name + ":" + m.id));
    renderThread(true); $("tmsg").focus();
  } catch (e) {}
}
function closeThread() { thRoot = null; thMsgs = []; applyChanView(); }
function renderThread(scroll) {
  const l = $("th-list"); if (thRoot == null) { l.innerHTML = ""; return; }
  const atBottom = scroll || l.scrollHeight - l.scrollTop - l.clientHeight < 60;
  const root = thMsgs.find(m => m.id === thRoot);
  $("th-title").textContent = root ? "Thread: " + root.sender : "Thread";
  l.innerHTML = thMsgs.length ? thMsgs.map(m => chMsgHtml(m, true)).join("") : '<div class="sys">Loading\u2026</div>';
  if (atBottom) l.scrollTop = l.scrollHeight;
}
$("th-close").addEventListener("click", closeThread);
$("th-list").addEventListener("click", (e) => { const a = e.target.closest("[data-agent]"); if (a) select(a.dataset.agent); });
$("tmsg").addEventListener("keydown", async (e) => {
  if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
  e.preventDefault();
  const c = selChan(), text = $("tmsg").value.trim(); if (!c || !text || thRoot == null) return;
  $("tmsg").value = "";
  try {
    const r = await api(`api/channels/${enc(c.name)}/post`, { text, reply_to: thRoot });
    const m = r && (r.message || (r.id != null ? r : null));
    if (m) onChannelMessage({ channel: c.name, message: m });
  } catch (err) { $("tmsg").value = text; }
});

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
    if (!chMsgs.some(x => x.id === m.id)) {
      chMsgs.push(m);
      const root = isReply(m) ? chMsgs.find(x => x.id === m.thread_id) : null;
      if (root && fresh) { root.reply_count = (root.reply_count || 0) + 1; root.last_reply_at = m.created_at; }
      renderMsgs(false);
    }
    if (isReply(m) && thRoot === m.thread_id && !thMsgs.some(x => x.id === m.id)) { thMsgs.push(m); renderThread(false); }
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
  const body = { text };
  $("cmsg").value = "";
  try {
    const r = await api(`api/channels/${enc(c.name)}/post`, body);
    const m = r && (r.message || (r.id != null ? r : null));
    if (m) onChannelMessage({ channel: c.name, message: m });
  } catch (err) { $("cmsg").value = text; }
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
      <button class="sm bad" type="button" data-mrm="${esc(a.id)}" title="Remove from ${isPod(c) ? "pod" : "channel"}">\u2715</button></div>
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

/* ---------- pods: goal, tabs, view layout ---------- */
let tabsHtml = "";
$("pod-members").classList.add("acc");
function applyChanView() {
  const c = selChan(), pod = isPod(c);
  if (!pod) podTab = "chat";
  $("pod-goal").hidden = !pod; $("pod-tabs").hidden = !pod;
  $("v-chat").hidden = podTab !== "chat"; $("board").hidden = podTab !== "board"; $("pod-members").hidden = podTab !== "members";
  const wrap = $("members-wrap"), want = pod && podTab === "members" ? $("pod-members") : $("r-chan");
  if (wrap.parentNode !== want) { want.appendChild(wrap); mSig = ""; renderMembers(true); }
  wrap.hidden = pod && podTab !== "members";
  $("thread-panel").hidden = thRoot == null;
  $("r-empty").hidden = !(pod && thRoot == null && podTab !== "members");
}
function renderPodTabs() {
  const c = selChan(); if (!isPod(c)) return;
  const html = [["chat", "Chat"], ["board", "Blackboard"], ["members", "Members"]].map(([k, l]) =>
    `<button type="button" class="tab ${podTab === k ? "on" : ""}" data-tab="${k}">${l}${k === "board" && c.open_items ? `<span class="badge cnt">${c.open_items}</span>` : ""}${k === "members" ? `<span class="badge cnt">${(c.members || []).length}</span>` : ""}</button>`).join("");
  if (html !== tabsHtml) { tabsHtml = html; $("pod-tabs").innerHTML = html; }
}
$("pod-tabs").addEventListener("click", (e) => {
  const b = e.target.closest("[data-tab]"); if (!b) return;
  podTab = b.dataset.tab; renderPodTabs(); applyChanView();
  if (podTab === "board") renderBoard(); else if (podTab === "chat") renderMsgs(true);
});
function renderPodGoal() {
  const c = selChan(); if (!isPod(c) || goalEdit) return;
  $("pod-goal").innerHTML = `<div class="row"><b class="small muted">GOAL</b><a class="ed" data-goaled>Edit</a></div><div class="gtxt">${c.goal ? hlMentions(md(c.goal)) : '<span class="muted">No goal yet. Edit to describe what this pod is for.</span>'}</div>`;
}
$("pod-goal").addEventListener("click", async (e) => {
  const c = selChan(); if (!isPod(c)) return;
  if (e.target.closest("[data-goaled]")) {
    goalEdit = true;
    $("pod-goal").innerHTML = `<textarea id="goal-ta" rows="4"></textarea><div class="row" style="margin-top:6px"><button class="sm primary" type="button" data-goalsave>Save</button><button class="sm" type="button" data-goalcancel>Cancel</button></div>`;
    $("goal-ta").value = c.goal || ""; $("goal-ta").focus();
  } else if (e.target.closest("[data-goalcancel]")) { goalEdit = false; renderPodGoal(); }
  else if (e.target.closest("[data-goalsave]")) {
    const goal = $("goal-ta").value;
    try { await api("api/channels", { name: c.name, kind: "pod", goal }); c.goal = goal.trim(); goalEdit = false; renderPodGoal(); pullChannelsSoon(); } catch (err) {}
  }
});

/* new pod dialog */
function closePodDialog() { $("podwrap").classList.remove("open"); }
$("pod-add").addEventListener("click", () => {
  $("pod-err").textContent = "";
  $("pod-mem").innerHTML = S.agents.length ? S.agents.map(a => `<div class="ach"><label class="chk grow"><input type="checkbox" data-pm="${esc(a.id)}"><span>${esc(a.name)}</span></label>${notifySelect(`data-pmn="${esc(a.id)}"`, "mentions")}</div>`).join("") : '<div class="muted small">No agents yet; add them later from the Members tab.</div>';
  $("podwrap").classList.add("open"); $("pod-name").focus();
});
$("pod-close").addEventListener("click", closePodDialog);
$("podwrap").addEventListener("mousedown", (e) => { if (e.target === $("podwrap")) closePodDialog(); });
$("podform").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = $("pod-name").value.trim().replace(/^#/, ""); if (!name) { $("pod-err").textContent = "Name is required."; return; }
  $("pod-go").disabled = true;
  try {
    const r = await api("api/channels", { name, kind: "pod", goal: $("pod-goal-in").value.trim() });
    const pod = (r && r.name) || name.toLowerCase();
    for (const cb of $("pod-mem").querySelectorAll("[data-pm]:checked")) {
      const id = cb.dataset.pm, n = $("pod-mem").querySelector(`[data-pmn="${CSS.escape(id)}"]`);
      try { await MCPHost.api(`api/channels/${enc(pod)}/members`, { agent_id: id, notify: n ? n.value : "mentions" }); } catch (err) { MCPHost.toast(err.message); }
    }
    closePodDialog(); $("pod-name").value = ""; $("pod-goal-in").value = "";
    await pullChannels(); selectChannel(pod);
  } catch (err) { $("pod-err").textContent = err.message; }
  $("pod-go").disabled = false;
});

/* ---------- blackboard ---------- */
async function loadBoard(name) {
  try {
    const r = await api(`api/channels/${enc(name)}/board?limit=200`);
    if (selCh !== name) return;
    board = r.items || [];
  } catch (e) {}
  renderBoard();
}
function applyItem(it) {
  const i = board.findIndex(x => x.id === it.id);
  if (i >= 0) board[i] = it; else board.push(it);
  renderBoard();
}
function onBoardEvent(ev) {
  const it = ev.item;
  if (it && ev.pod === selCh) {
    if (ev.type === "board_item_deleted") { board = board.filter(x => x.id !== it.id); delete previews[it.id]; renderBoard(); }
    else applyItem(it);
  }
  pullChannelsSoon();
}
const fmtSize = (n) => n == null || n === "" ? "" : n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB";
const objUrl = (uri) => "api/objects?uri=" + enc(uri);
function itemName(it) { return it.title || String(it.uri || "").split("/").pop() || "item-" + it.id; }
function filteredBoard() {
  const kind = $("bf-kind").value, st = $("bf-status").value, tag = $("bf-tag").value, q = $("bf-q").value.trim().toLowerCase();
  return board.filter(it => {
    if (kind && it.kind !== kind) return false;
    if (st === "" ? it.status === "archived" : st !== "all" && it.status !== st) return false;
    if (tag && !(it.tags || []).includes(tag)) return false;
    if (q && ![it.title, it.note, it.author, it.uri, it.mime, (it.tags || []).join(" ")].join("\n").toLowerCase().includes(q)) return false;
    return true;
  }).sort((a, b) => b.id - a.id);
}
function previewHtml(it) {
  const p = previews[it.id]; if (!p) return "";
  if (p.state === "loading") return '<div class="pv"><pre class="muted">loading\u2026</pre></div>';
  if (p.state === "error") return `<div class="pv"><pre class="muted">${esc(p.text)}</pre></div>`;
  if (p.kind === "image") return `<div class="pv"><img src="${esc(objUrl(it.uri))}" alt="${esc(itemName(it))}"></div>`;
  if (p.kind === "text") return `<div class="pv"><pre>${esc(p.text)}</pre></div>`;
  return '<div class="pv"><pre class="muted">No inline preview for this type. Use Download.</pre></div>';
}
function itemHtml2(it) {
  const data = it.kind === "data", uri = it.uri || "", st = it.status || "open";
  const resolvable = uri.startsWith("pod://") || uri.startsWith("file://");
  const act = [];
  if (st === "open") act.push(["claim", "Claim"]);
  if (st === "claimed") act.push(["release", "Release"]);
  if (st === "open" || st === "claimed") act.push(["done", "Mark done"]);
  if (st === "done" || st === "archived") act.push(["reopen", "Reopen"]);
  if (st !== "archived") act.push(["archive", "Archive"]);
  act.push(["comment", it.thread_id ? "Open thread" : "Comment"]);
  if (data && resolvable) act.push(["preview", previews[it.id] ? "Hide preview" : "Preview"]);
  const dl = data && uri.startsWith("pod://") ? `<a class="btn" href="${esc(objUrl(uri))}" download="${esc(itemName(it))}">Download</a>` : "";
  const open = data && /^https?:\/\//.test(uri) ? `<a class="btn" href="${esc(uri)}" target="_blank" rel="noopener noreferrer">Open</a>` : "";
  return `<div class="bi ${esc(st)}" data-bid="${esc(it.id)}">
    <div class="bh"><span class="ki" title="${esc(it.kind)}">${data ? "\u25A3" : "\u25A4"}</span>
      <span class="bt grow">${esc(it.title || (data ? "(untitled data)" : "Note"))}</span>
      <span class="st ${esc(st)}">${esc(st)}</span>${it.claimed_by ? `<span class="chipm" title="Claimed by">${avatar(it.claimed_by)}${esc(it.claimed_by)}</span>` : ""}</div>
    ${it.note ? `<div class="bn">${hlMentions(md(it.note))}</div>` : ""}
    <div class="bm"><span>${esc(it.author)}</span><span>${esc(fmtTime(it.created_at))}</span>
      ${it.mime ? `<span class="chip">${esc(it.mime)}</span>` : ""}${it.size != null ? `<span>${esc(fmtSize(it.size))}</span>` : ""}
      ${(it.tags || []).map(t => `<span class="chip">#${esc(t)}</span>`).join("")}
      ${(it.for || []).length ? `<span>for ${(it.for || []).map(h => "@" + esc(h)).join(" ")}</span>` : ""}</div>
    ${uri ? `<div class="bm"><span class="uri">${esc(uri)}</span><button class="sm ghost" type="button" data-bact="copy">Copy</button></div>` : ""}
    <div class="ba">${act.map(([k, l]) => `<button class="sm" type="button" data-bact="${k}">${l}</button>`).join("")}${dl}${open}
      <button class="sm bad" type="button" data-bact="delete">Delete</button></div>
    ${previewHtml(it)}</div>`;
}
function renderBoard() {
  if (!isPod(selChan())) return;
  const tags = [...new Set(board.flatMap(it => it.tags || []))].sort(), tsel = $("bf-tag"), cur = tsel.value;
  const topts = '<option value="">All tags</option>' + tags.map(t => `<option value="${esc(t)}" ${t === cur ? "selected" : ""}>#${esc(t)}</option>`).join("");
  if (tsel.innerHTML !== topts) { tsel.innerHTML = topts; tsel.value = tags.includes(cur) ? cur : ""; }
  const list = filteredBoard(), l = $("bd-list"), top = l.scrollTop;
  l.innerHTML = '<div class="bd-in">' + (list.length ? list.map(itemHtml2).join("") :
    `<div class="sys">${board.length ? "No items match the filters." : "The blackboard is empty. Post a note or some data for the members."}</div>`) + "</div>";
  l.scrollTop = top;
}
for (const id of ["bf-kind", "bf-status", "bf-tag"]) $(id).addEventListener("change", renderBoard);
$("bf-q").addEventListener("input", renderBoard);

async function togglePreview(it) {
  if (previews[it.id]) { delete previews[it.id]; renderBoard(); return; }
  previews[it.id] = { state: "loading" }; renderBoard();
  try {
    const r = await fetch(objUrl(it.uri), { credentials: "same-origin" });
    if (!r.ok) { let m = "HTTP " + r.status; try { m = (await r.json()).error || m; } catch (e) {} throw new Error(m); }
    const ct = (r.headers.get("Content-Type") || it.mime || "").toLowerCase();
    if (ct.startsWith("image/")) previews[it.id] = { state: "ok", kind: "image" };
    else if (/^text\/|json|xml|yaml|csv|javascript|markdown|x-sh/.test(ct)) {
      let t = await r.text(); if (t.length > 20000) t = t.slice(0, 20000) + "\n\u2026 (truncated, download for the rest)";
      previews[it.id] = { state: "ok", kind: "text", text: t };
    } else previews[it.id] = { state: "ok", kind: "other" };
  } catch (e) { previews[it.id] = { state: "error", text: "Cannot preview: " + e.message }; }
  if (board.some(x => x.id === it.id)) renderBoard();
}
async function commentItem(it) {
  if (it.thread_id) { podTab = "chat"; renderPodTabs(); applyChanView(); renderMsgs(true); return openThread(it.thread_id); }
  const text = prompt(`Comment on "${itemName(it)}" (opens a thread in the pod chat):`, "");
  if (!text || !text.trim()) return;
  const r = await api(`api/board/${it.id}/comment`, { text: text.trim() });
  if (r && r.item) applyItem(r.item);
  const tid = r && r.item && r.item.thread_id;
  if (tid) { podTab = "chat"; renderPodTabs(); applyChanView(); renderMsgs(true); openThread(tid); }
}
$("bd-list").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-bact]"), card = e.target.closest("[data-bid]"); if (!b || !card) return;
  const it = board.find(x => String(x.id) === card.dataset.bid); if (!it) return;
  const act = b.dataset.bact, STATUS = { claim: "claimed", release: "open", done: "done", reopen: "open", archive: "archived" };
  try {
    if (STATUS[act]) { const r = await api(`api/board/${it.id}/update`, { status: STATUS[act] }); if (r && r.item) applyItem(r.item); }
    else if (act === "delete") {
      if (!confirm(`Delete "${itemName(it)}"${(it.uri || "").startsWith("pod://") ? " and its stored object" : ""}? This cannot be undone.`)) return;
      await api(`api/board/${it.id}/delete`, {});
      board = board.filter(x => x.id !== it.id); delete previews[it.id]; renderBoard(); pullChannelsSoon();
    }
    else if (act === "comment") await commentItem(it);
    else if (act === "preview") await togglePreview(it);
    else if (act === "copy") {
      try { await navigator.clipboard.writeText(it.uri); MCPHost.toast("URI copied"); }
      catch (err) { const ta = document.createElement("textarea"); ta.value = it.uri; document.body.appendChild(ta); ta.select(); try { document.execCommand("copy"); MCPHost.toast("URI copied"); } catch (e2) { MCPHost.toast(it.uri); } ta.remove(); }
    }
  } catch (err) {}
});

/* post form */
const bpKind = () => document.querySelector('input[name="bp-kind"]:checked').value;
function bpSync() {
  const data = bpKind() === "data", src = $("bp-src").value;
  $("bp-data").hidden = !data; $("bp-note-l").textContent = data ? "Note (what it is, format, how to use it)" : "Note";
  $("bp-text").hidden = src !== "text"; $("bp-file").hidden = src !== "file"; $("bp-uri").hidden = src !== "uri";
}
document.querySelectorAll('input[name="bp-kind"]').forEach(r => r.addEventListener("change", bpSync));
$("bp-src").addEventListener("change", bpSync);
function closeBpDialog() { $("bpwrap").classList.remove("open"); }
$("bd-post").addEventListener("click", () => {
  const c = selChan(); if (!isPod(c)) return;
  $("bp-err").textContent = ""; bpSync();
  const hs = (c.members || []).map(m => m.handle).filter(h => h && h !== creatorName());
  $("bp-for").innerHTML = hs.length ? hs.map(h => `<label class="chk"><input type="checkbox" data-bfor="${esc(h)}">@${esc(h)}</label>`).join("") : '<span class="muted small">No other members yet.</span>';
  $("bpwrap").classList.add("open"); $("bp-title").focus();
});
$("bp-close").addEventListener("click", closeBpDialog);
$("bpwrap").addEventListener("mousedown", (e) => { if (e.target === $("bpwrap")) closeBpDialog(); });
function readB64(file) {
  return new Promise((res, rej) => {
    const fr = new FileReader();
    fr.onload = () => res(String(fr.result).split(",")[1] || "");
    fr.onerror = () => rej(new Error("Could not read the file"));
    fr.readAsDataURL(file);
  });
}
$("bpform").addEventListener("submit", async (e) => {
  e.preventDefault();
  const c = selChan(), err = $("bp-err"); if (!isPod(c)) return;
  const kind = bpKind(), note = $("bp-note").value.trim(), title = $("bp-title").value.trim(), src = $("bp-src").value;
  const body = { kind, title, note, tags: $("bp-tags").value.split(",").map(t => t.trim().replace(/^#/, "")).filter(Boolean),
    for: [...$("bp-for").querySelectorAll("[data-bfor]:checked")].map(x => x.dataset.bfor) };
  err.textContent = "";
  if (!note) { err.textContent = "A note is required."; return; }
  try {
    if (kind === "data") {
      if (src === "text") { if (!$("bp-text").value) { err.textContent = "Enter the content."; return; } body.content = $("bp-text").value; body.mime = "text/plain"; }
      else if (src === "file") {
        const f = $("bp-file").files[0]; if (!f) { err.textContent = "Choose a file."; return; }
        body.content_base64 = await readB64(f); body.filename = f.name; if (f.type) body.mime = f.type;
      } else { body.uri = $("bp-uri").value.trim(); if (!body.uri) { err.textContent = "Enter a URI."; return; } }
      if (!title && src !== "file") { err.textContent = "A title is required for data."; return; }
    }
    $("bp-go").disabled = true;
    const r = await api(`api/channels/${enc(c.name)}/board`, body);
    if (r && r.item) applyItem(r.item);
    closeBpDialog();
    for (const id of ["bp-title", "bp-note", "bp-text", "bp-uri", "bp-tags", "bp-file"]) $(id).value = "";
    pullChannelsSoon();
  } catch (ex) { err.textContent = ex.message; }
  $("bp-go").disabled = false;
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
let newModel = { tools: [], tool_modes: {}, dirs: [], approval_mode: "ask", builtin: true, self_join: false, spawn: false };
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
  newModel = { tools: [], tool_modes: {}, dirs: [], approval_mode: "ask", builtin: true, self_join: false, spawn: false };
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
    tools: newModel.tools, tool_modes: newModel.tool_modes, dirs: newModel.dirs.filter(d => norm(d.path) !== norm($("n-cwd").value)), approval_mode: newModel.approval_mode,
    access: { builtin: newModel.builtin !== false, self_join: !!newModel.self_join, spawn: !!newModel.spawn },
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
    case "board_item": case "board_item_updated": case "board_item_deleted": onBoardEvent(ev); break;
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
