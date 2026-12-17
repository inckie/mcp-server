"""Approval web UI for claude_code: a handler the host mounts at /plugins/claude_code/.

Serves the PreToolUse hook endpoint (/hook/pre_tool_use/<task_id>, token-authenticated and exempt
from the host's same-origin check) plus the approval UI and its API.
"""
from __future__ import annotations

from http import HTTPStatus
from typing import Any, Callable

from mcp_host.plugins.claude_code.approvals import ALLOW, MODES, ApprovalBroker
from mcp_host.web import WebRequest, render_page

_STYLE = r"""
  header.cc-head { display:flex; align-items:center; gap:16px; padding:12px 20px; border-bottom:1px solid var(--border); }
  header.cc-head h1 { font-size:16px; margin:0; }
  header .spacer { flex:1; }
  button.allow { background:rgba(61,220,132,.15); border-color:var(--green); color:var(--green); }
  button.deny { background:rgba(255,107,107,.12); border-color:var(--red); color:var(--red); }
  main { display:grid; grid-template-columns: 1.4fr 1fr; gap:16px; padding:16px 20px; }
  section h2 { margin:0 0 10px; font-size:13px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); }
  .req { border:1px solid var(--amber); border-radius:8px; padding:12px; margin-bottom:12px; }
  .req .tool { font-weight:700; color:var(--amber); }
  pre { white-space:pre-wrap; word-break:break-all; margin:8px 0; max-height:240px; font-size:12px; }
  .row { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
  .muted { font-size:12px; }
  table { font-size:12px; }
  td, th { padding:4px 6px; vertical-align:top; }
  .d-allow { color:var(--green); } .d-deny { color:var(--red); }
  .empty { text-align:left; padding:8px 0; }
  .stack > section { margin-bottom:16px; }
"""

_BODY = r"""
<header class="cc-head">
  <span id="conn" class="muted">connecting…</span>
  <span class="spacer"></span>
  <label class="muted">Mode
    <select id="mode">
      <option value="ask">Ask for everything without a rule</option>
      <option value="allow_reads">Auto-approve read-only tools</option>
      <option value="allow_all">Auto-approve all (deny rules still apply)</option>
      <option value="deny_all">Deny all (allow rules ignored)</option>
    </select>
  </label>
</header>
<main>
  <div class="stack">
    <section><h2>Waiting for you</h2><div id="pending"></div></section>
    <section><h2>Recent decisions</h2><div id="history"></div></section>
  </div>
  <div class="stack">
    <section>
      <h2>Saved rules</h2>
      <div id="rules"></div>
      <div class="row" style="margin-top:10px">
        <input id="r-tool" placeholder="Tool (Bash, Edit, mcp__x__*)" size="16" />
        <input id="r-pattern" placeholder="Pattern (git status*)" size="16" />
        <select id="r-decision"><option value="allow">allow</option><option value="deny">deny</option></select>
        <button id="r-add">Add rule</button>
      </div>
      <p class="muted">Patterns are globs over the command (Bash), file path (Read/Edit/Write), URL (WebFetch), or the JSON input for other tools. Deny rules win.</p>
    </section>
    <section><h2>Claude tasks</h2><div id="tasks"></div></section>
  </div>
</main>
"""

_SCRIPT = r"""
let version = 0;
const $ = (id) => document.getElementById(id);
const esc = MCPHost.esc;
async function api(path, body) {
  try { return await MCPHost.api(path, body); }
  catch (e) { MCPHost.toast(e.message); throw e; }
}
function render(s) {
  $("mode").value = s.mode;
  const p = s.pending;
  document.title = p.length ? `(${p.length}) Claude approvals` : "Claude approvals";
  $("pending").innerHTML = p.length ? p.map(r => `
    <div class="req" data-id="${esc(r.id)}">
      <div class="row"><span class="tool">${esc(r.tool_name)}</span>
        <span class="muted">task ${esc(r.task_id)} · ${esc(r.cwd)}</span></div>
      <pre>${esc(r.tool_name === "Bash" || r.tool_name === "PowerShell" ? r.subject : JSON.stringify(r.tool_input, null, 2))}</pre>
      <div class="row">
        <button class="allow" data-act="allow" data-rem="none">Allow once</button>
        <button class="allow" data-act="allow" data-rem="task">Allow for this task</button>
        <button class="allow" data-act="allow" data-rem="always">Always allow</button>
        <input class="pat" value="${esc(r.suggested_pattern)}" size="22" title="Pattern saved by 'for this task' / 'always'" />
        <button class="deny" data-act="deny" data-rem="none">Deny</button>
        <button class="deny" data-act="deny" data-rem="always">Always deny</button>
      </div>
    </div>`).join("") : `<div class="empty">Nothing waiting.</div>`;
  $("rules").innerHTML = s.rules.length ? `<table><tr><th>Tool</th><th>Pattern</th><th>Decision</th><th>Scope</th><th></th></tr>` +
    s.rules.map(r => `<tr><td>${esc(r.tool)}</td><td>${esc(r.pattern)}</td><td class="d-${esc(r.decision)}">${esc(r.decision)}</td>
      <td>${r.task_id ? "task " + esc(r.task_id) : "always"}</td><td><button data-del="${esc(r.id)}">✕</button></td></tr>`).join("") + `</table>`
    : `<div class="empty">No rules yet.</div>`;
  $("history").innerHTML = s.history.length ? `<table>` + s.history.map(h => `<tr>
      <td class="d-${esc(h.decision)}">${esc(h.decision)}${h.auto ? " (auto)" : ""}</td><td>${esc(h.tool_name)}</td>
      <td>${esc(h.subject).slice(0, 160)}</td><td class="muted">${esc(h.reason)}</td></tr>`).join("") + `</table>`
    : `<div class="empty">No decisions yet.</div>`;
  $("tasks").innerHTML = s.tasks.length ? `<table>` + s.tasks.map(t => `<tr>
      <td>${esc(t.task_id)}</td><td>${esc(t.status)}</td><td>${esc(t.prompt).slice(0, 120)}</td>
      <td>${t.status === "running" || t.status === "starting" ? `<button data-cancel="${esc(t.task_id)}">Cancel</button>` : ""}</td></tr>`).join("") + `</table>`
    : `<div class="empty">No tasks yet.</div>`;
}
document.addEventListener("click", async (e) => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.dataset.act) {
    const box = b.closest(".req");
    await api("api/decide", {id: box.dataset.id, decision: b.dataset.act, remember: b.dataset.rem,
                               pattern: box.querySelector(".pat").value});
  } else if (b.dataset.del) { await api("api/rules/delete", {id: b.dataset.del});
  } else if (b.dataset.cancel) { await api("api/tasks/cancel", {task_id: b.dataset.cancel});
  } else if (b.id === "r-add") {
    await api("api/rules", {tool: $("r-tool").value.trim(), pattern: $("r-pattern").value.trim() || "*", decision: $("r-decision").value});
    $("r-tool").value = ""; $("r-pattern").value = "";
  }
});
$("mode").addEventListener("change", () => api("api/mode", {mode: $("mode").value}));
async function loop() {
  while (true) {
    try {
      const s = await api(`api/state?since=${version}&wait=25`);
      version = s.version; $("conn").textContent = "live"; render(s);
    } catch (e) { $("conn").textContent = "offline, retrying…"; await new Promise(r => setTimeout(r, 2000)); }
  }
}
loop();
"""

class ApprovalWeb:
    """Serves /hook/pre_tool_use/<task_id> for Claude Code and the approval UI for you."""

    def __init__(
        self,
        broker: ApprovalBroker,
        state_extras: Callable[[], dict[str, Any]],
        authorize_hook: Callable[[str, str], bool],
        cancel_task: Callable[[str], Any],
        plugin: str = "claude_code",
    ) -> None:
        self._broker = broker
        self._state_extras = state_extras
        self._authorize_hook = authorize_hook
        self._cancel_task = cancel_task
        self._plugin = plugin

    def page(self) -> str:
        return render_page("Claude approvals", _BODY, style=_STYLE, script=_SCRIPT, plugin=self._plugin)

    def state(self) -> dict[str, Any]:
        b = self._broker
        return {
            "version": b.version,
            "mode": b.mode,
            "modes": list(MODES),
            "pending": b.list_pending(),
            "rules": b.list_rules(),
            "history": b.history(),
            **self._state_extras(),
        }

    def handle(self, req: WebRequest) -> None:
        path = req.path
        if req.method in ("GET", "HEAD"):
            if path in ("/", "/index.html"):
                req.send_html(self.page())
                return
            if path == "/api/state":
                since = int(req.arg("since", "0") or 0)
                wait = min(float(req.arg("wait", "0") or 0), 30.0)
                if since and wait > 0:
                    self._broker.wait_for_change(since, wait)
                req.send_json(HTTPStatus.OK, self.state())
                return
            req.not_found()
            return
        if req.method != "POST":
            req.not_found()
            return
        try:
            body = req.json()
        except ValueError as exc:
            req.send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        if path.startswith("/hook/pre_tool_use/"):
            self._hook(req, path.rsplit("/", 1)[-1], body)
            return
        b = self._broker
        try:
            if path == "/api/decide":
                res = b.decide(
                    str(body.get("id", "")),
                    str(body.get("decision", "")),
                    remember=str(body.get("remember", "none")),
                    pattern=body.get("pattern") or None,
                )
            elif path == "/api/rules":
                res = b.add_rule(
                    tool=str(body.get("tool", "")),
                    pattern=str(body.get("pattern", "*")),
                    decision=str(body.get("decision", ALLOW)),
                )
            elif path == "/api/rules/delete":
                res = {"deleted": b.delete_rule(str(body.get("id", "")))}
            elif path == "/api/mode":
                b.set_mode(str(body.get("mode", "")))
                res = {"mode": b.mode}
            elif path == "/api/tasks/cancel":
                self._cancel_task(str(body.get("task_id", "")))
                res = {"cancelled": True}
            else:
                req.not_found()
                return
        except KeyError as exc:
            req.send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            return
        except ValueError as exc:
            req.send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        req.send_json(HTTPStatus.OK, res)

    def _hook(self, req: WebRequest, task_id: str, body: dict[str, Any]) -> None:
        token = req.headers.get("X-Approval-Token", "")
        if not self._authorize_hook(task_id, token):
            req.send_json(HTTPStatus.FORBIDDEN, {"error": "unknown task or bad token"})
            return
        tool_name = str(body.get("tool_name", ""))
        tool_input = body.get("tool_input") or {}
        if not isinstance(tool_input, dict):
            tool_input = {"value": tool_input}
        decision, reason = self._broker.request(tool_name, tool_input, task_id=task_id, cwd=str(body.get("cwd", "")))
        req.send_json(
            HTTPStatus.OK,
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": decision,
                    "permissionDecisionReason": reason,
                }
            },
        )
