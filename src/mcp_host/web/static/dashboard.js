(function () {
  var esc = MCPHost.esc, api = MCPHost.api;
  var state = { plugins: [], version: "" };
  var selPlugin = null, selTool = null, toolInfo = null, toolInfoKey = null;
  var $ = function (id) { return document.getElementById(id); };
  var busy = false;

  function enc(s) { return encodeURIComponent(s); }
  function plugin() { return state.plugins.find(function (p) { return p.name === selPlugin; }); }

  function renderPlugins() {
    var el = $("plugins");
    if (!state.plugins.length) { el.innerHTML = '<div class="empty">No plugins.</div>'; return; }
    el.innerHTML = state.plugins.map(function (p) {
      var calls = p.calls == null ? "" : p.calls;
      var h = '<div class="row' + (p.name === selPlugin ? " sel" : "") + '" data-plugin="' + esc(p.name) + '">';
      h += '<span class="dot ' + esc(p.status) + '" title="' + esc(p.status) + '"></span>';
      h += '<span class="name">' + esc(p.name) + "</span>";
      h += '<span class="pill ' + esc(p.status) + '">' + esc(p.status) + "</span>";
      h += '<span class="calls" title="calls">' + esc(calls) + "</span>";
      if (p.ui) h += '<button class="ghost" data-open="' + esc(p.ui.url_path) + '">Open UI</button>';
      if (p.status === "broken") h += '<button class="ghost" data-retry="' + esc(p.name) + '">Retry</button>';
      if (p.status === "enabled" || p.status === "disabled")
        h += '<label class="toggle"><input type="checkbox" data-pen="' + esc(p.name) + '"' + (p.status === "enabled" ? " checked" : "") + "></label>";
      return h + "</div>";
    }).join("");
  }

  function renderTools() {
    var p = plugin(), el = $("tools");
    $("tools-title").textContent = p ? "Tools: " + p.name : "Tools";
    if (!p) { el.innerHTML = '<div class="empty">Select a plugin.</div>'; return; }
    if (!p.tools.length) { el.innerHTML = '<div class="empty">No tools.</div>'; return; }
    el.innerHTML = p.tools.map(function (t) {
      return '<div class="row' + (t.name === selTool ? " sel" : "") + '" data-tool="' + esc(t.name) + '">' +
        '<span class="name">' + esc(t.name) + "</span>" +
        '<span class="calls" title="calls">' + esc(t.calls) + "</span>" +
        '<label class="toggle"><input type="checkbox" data-ten="' + esc(t.name) + '"' + (t.enabled ? " checked" : "") + "></label></div>";
    }).join("");
  }

  function renderDetails() {
    var p = plugin(), el = $("details");
    if (!p) { el.innerHTML = '<div class="empty">Select a plugin or tool.</div>'; return; }
    if (selTool && toolInfo && toolInfoKey === selPlugin + "/" + selTool) {
      el.innerHTML = "<h3>" + esc(p.name) + "." + esc(selTool) + "</h3>" +
        "<p>" + esc(toolInfo.description || "(no description)") + "</p>" +
        '<div class="muted" style="margin-bottom:4px">Input schema</div>' +
        "<pre>" + esc(JSON.stringify(toolInfo.schema, null, 2)) + "</pre>";
      return;
    }
    el.innerHTML = "<h3>" + esc(p.name) + ' <span class="pill ' + esc(p.status) + '">' + esc(p.status) + "</span></h3>" +
      "<p>" + esc(p.description || "(no description)") + "</p>";
  }

  function render() { renderPlugins(); renderTools(); renderDetails(); $("version").textContent = state.version ? "v" + state.version : ""; }

  async function refresh() {
    if (busy) return;
    try {
      state = await api("/api/state");
      if (selPlugin && !plugin()) { selPlugin = null; selTool = null; }
      var p = plugin();
      if (selTool && (!p || !p.tools.some(function (t) { return t.name === selTool; }))) selTool = null;
      render();
    } catch (e) { /* server may be restarting; retry on next poll */ }
  }

  async function loadTool() {
    var key = selPlugin + "/" + selTool;
    try {
      var info = await api("/api/plugins/" + enc(selPlugin) + "/tools/" + enc(selTool));
      if (selPlugin + "/" + selTool === key) { toolInfo = info; toolInfoKey = key; renderDetails(); }
    } catch (e) { MCPHost.toast(e.message); }
  }

  async function act(fn) {
    busy = true;
    try { await fn(); } catch (e) { MCPHost.toast(e.message); }
    busy = false;
    refresh();
  }

  $("plugins").addEventListener("click", function (ev) {
    var t = ev.target;
    var open = t.closest("[data-open]");
    if (open) { location.href = open.getAttribute("data-open"); return; }
    var retry = t.closest("[data-retry]");
    if (retry) { act(function () { return api("/api/plugins/" + enc(retry.getAttribute("data-retry")) + "/retry", {}); }); return; }
    if (t.closest("[data-pen]")) return;
    var row = t.closest("[data-plugin]");
    if (row) { selPlugin = row.getAttribute("data-plugin"); selTool = null; toolInfo = null; render(); }
  });
  $("plugins").addEventListener("change", function (ev) {
    var name = ev.target.getAttribute("data-pen");
    if (name) act(function () { return api("/api/plugins/" + enc(name) + "/enabled", { enabled: ev.target.checked }); });
  });
  $("tools").addEventListener("click", function (ev) {
    if (ev.target.closest("[data-ten]")) return;
    var row = ev.target.closest("[data-tool]");
    if (row) { selTool = row.getAttribute("data-tool"); toolInfo = null; render(); loadTool(); }
  });
  $("tools").addEventListener("change", function (ev) {
    var name = ev.target.getAttribute("data-ten");
    if (name) act(function () { return api("/api/plugins/" + enc(selPlugin) + "/tools/" + enc(name) + "/enabled", { enabled: ev.target.checked }); });
  });
  $("rescan").addEventListener("click", function () {
    act(function () { return api("/api/rescan", {}).then(function () { MCPHost.toast("Rescanning..."); }); });
  });

  refresh();
  setInterval(refresh, 1500);
})();
