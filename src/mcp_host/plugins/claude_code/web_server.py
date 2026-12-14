"""Local web server: the PreToolUse hook endpoint plus the approval UI."""
from __future__ import annotations

import json
import os
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, cast
from urllib.parse import parse_qs, urlparse

from mcp_host.plugins.claude_code.approvals import ALLOW, MODES, ApprovalBroker

DEFAULT_HOST = os.environ.get("CLAUDE_APPROVAL_HOST", "127.0.0.1") or "127.0.0.1"
DEFAULT_PORT = int(os.environ.get("CLAUDE_APPROVAL_PORT", "8788") or "8788")


_INDEX_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Claude approvals</title>
<style>
  :root { --bg:#111318; --panel:#1b1f27; --border:#2c3240; --text:#e6eaf2; --muted:#939db4;
          --accent:#4c8dff; --green:#3ddc84; --red:#ff6b6b; --amber:#f5b942; }
  * { box-sizing: border-box; }
  body { margin:0; font-family: ui-sans-serif, -apple-system, "Segoe UI", Roboto, sans-serif;
         background:var(--bg); color:var(--text); font-size:14px; }
  header { display:flex; align-items:center; gap:16px; padding:12px 20px; border-bottom:1px solid var(--border); }
  header h1 { font-size:16px; margin:0; }
  header .spacer { flex:1; }
  select, input, button { font:inherit; color:var(--text); background:var(--panel);
         border:1px solid var(--border); border-radius:6px; padding:5px 9px; }
  button { cursor:pointer; }
  button.allow { background:rgba(61,220,132,.15); border-color:var(--green); color:var(--green); }
  button.deny { background:rgba(255,107,107,.12); border-color:var(--red); color:var(--red); }
  main { display:grid; grid-template-columns: 1.4fr 1fr; gap:16px; padding:16px 20px; }
  section { background:var(--panel); border:1px solid var(--border); border-radius:10px; padding:14px; }
  section h2 { margin:0 0 10px; font-size:13px; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); }
  .req { border:1px solid var(--amber); border-radius:8px; padding:12px; margin-bottom:12px; }
  .req .tool { font-weight:700; color:var(--amber); }
  pre { white-space:pre-wrap; word-break:break-all; background:#0c0e12; padding:8px; border-radius:6px;
        margin:8px 0; max-height:240px; overflow:auto; font-size:12px; }
  .row { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
  .muted { color:var(--muted); font-size:12px; }
  table { width:100%; border-collapse:collapse; font-size:12px; }
  td, th { text-align:left; padding:4px 6px; border-bottom:1px solid var(--border); vertical-align:top; }
  .d-allow { color:var(--green); } .d-deny { color:var(--red); }
  .empty { color:var(--muted); padding:8px 0; }
  .stack > section { margin-bottom:16px; }
</style>
</head>
<body>
<header>
  <h1>Claude tool approvals</h1>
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
<script>
let version = 0;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
async function api(path, body) {
  const res = await fetch(path, body ? {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)} : {});
  if (!res.ok) { const t = await res.text(); alert(t); throw new Error(t); }
  return res.json();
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
    await api("/api/decide", {id: box.dataset.id, decision: b.dataset.act, remember: b.dataset.rem,
                               pattern: box.querySelector(".pat").value});
  } else if (b.dataset.del) { await api("/api/rules/delete", {id: b.dataset.del});
  } else if (b.dataset.cancel) { await api("/api/tasks/cancel", {task_id: b.dataset.cancel});
  } else if (b.id === "r-add") {
    await api("/api/rules", {tool: $("r-tool").value.trim(), pattern: $("r-pattern").value.trim() || "*", decision: $("r-decision").value});
    $("r-tool").value = ""; $("r-pattern").value = "";
  }
});
$("mode").addEventListener("change", () => api("/api/mode", {mode: $("mode").value}));
async function loop() {
  while (true) {
    try {
      const s = await api(`/api/state?since=${version}&wait=25`);
      version = s.version; $("conn").textContent = "live"; render(s);
    } catch (e) { $("conn").textContent = "offline, retrying…"; await new Promise(r => setTimeout(r, 2000)); }
  }
}
loop();
</script>
</body>
</html>
"""


class ApprovalWebServer:
    """Serves /hook/pre_tool_use/<task_id> for Claude Code and the approval UI for you."""

    def __init__(
        self,
        broker: ApprovalBroker,
        state_extras: Callable[[], dict[str, Any]],
        authorize_hook: Callable[[str, str], bool],
        cancel_task: Callable[[str], Any],
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
    ) -> None:
        self._broker = broker
        self._state_extras = state_extras
        self._authorize_hook = authorize_hook
        self._cancel_task = cancel_task
        self._host = host
        self._port = port
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        port = self._httpd.server_address[1] if self._httpd is not None else self._port
        return f"http://{self._host}:{port}"

    def hook_url(self, task_id: str) -> str:
        return f"{self.url}/hook/pre_tool_use/{task_id}"

    def start(self) -> str:
        if self._httpd is not None:
            return self.url

        class _Server(ThreadingHTTPServer):
            # On Windows SO_REUSEADDR lets two servers share a port, so keep it off there.
            allow_reuse_address = os.name != "nt"
            daemon_threads = True

        self._httpd = _Server((self._host, self._port), cast(Any, self._handler()))
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="claude-approval-web", daemon=True)
        self._thread.start()
        return self.url

    def stop(self) -> None:
        httpd, self._httpd = self._httpd, None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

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

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _send(self, status: int, data: Any, content_type: str = "application/json; charset=utf-8") -> None:
                body = data.encode("utf-8") if isinstance(data, str) else json.dumps(data).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _body(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length") or 0)
                if not length:
                    return {}
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("JSON body must be an object")
                return data

            def _same_origin(self) -> bool:
                # Browsers send Origin on cross-site POSTs; refuse those so other pages can't approve.
                origin = self.headers.get("Origin")
                if origin is None:
                    return True
                o = urlparse(origin)
                port = server._httpd.server_address[1] if server._httpd is not None else server._port
                return o.hostname in ("127.0.0.1", "localhost", server._host) and o.port == port

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                if parsed.path in ("/", "/index.html"):
                    self._send(HTTPStatus.OK, _INDEX_HTML, "text/html; charset=utf-8")
                    return
                if parsed.path == "/api/state":
                    qs = parse_qs(parsed.query)
                    since = int((qs.get("since") or ["0"])[0] or 0)
                    wait = min(float((qs.get("wait") or ["0"])[0] or 0), 30.0)
                    if since and wait > 0:
                        server._broker.wait_for_change(since, wait)
                    self._send(HTTPStatus.OK, server.state())
                    return
                self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                path = urlparse(self.path).path
                try:
                    body = self._body()
                except ValueError as exc:
                    self._send(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return

                if path.startswith("/hook/pre_tool_use/"):
                    self._hook(path.rsplit("/", 1)[-1], body)
                    return

                if not self._same_origin():
                    self._send(HTTPStatus.FORBIDDEN, {"error": "cross-origin request refused"})
                    return
                b = server._broker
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
                        server._cancel_task(str(body.get("task_id", "")))
                        res = {"cancelled": True}
                    else:
                        self._send(HTTPStatus.NOT_FOUND, {"error": "not found"})
                        return
                except KeyError as exc:
                    self._send(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                    return
                except ValueError as exc:
                    self._send(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send(HTTPStatus.OK, res)

            def _hook(self, task_id: str, body: dict[str, Any]) -> None:
                token = self.headers.get("X-Approval-Token", "")
                if not server._authorize_hook(task_id, token):
                    self._send(HTTPStatus.FORBIDDEN, {"error": "unknown task or bad token"})
                    return
                tool_name = str(body.get("tool_name", ""))
                tool_input = body.get("tool_input") or {}
                if not isinstance(tool_input, dict):
                    tool_input = {"value": tool_input}
                decision, reason = server._broker.request(
                    tool_name, tool_input, task_id=task_id, cwd=str(body.get("cwd", ""))
                )
                self._send(
                    HTTPStatus.OK,
                    {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": decision,
                            "permissionDecisionReason": reason,
                        }
                    },
                )

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

        return Handler
