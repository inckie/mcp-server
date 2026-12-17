(function () {
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  async function api(path, body) {
    var opts = { cache: "no-store" };
    if (body !== undefined) {
      opts.method = "POST";
      opts.headers = { "Content-Type": "application/json" };
      opts.body = JSON.stringify(body);
    }
    var r = await fetch(path, opts);
    var data = null;
    try { data = await r.json(); } catch (e) {}
    if (!r.ok) throw new Error((data && data.error) || r.statusText || "request failed");
    return data;
  }
  function toast(msg) {
    var el = document.createElement("div");
    el.className = "host-toast";
    el.textContent = msg;
    document.body.appendChild(el);
    setTimeout(function () { el.remove(); }, 3000);
  }
  window.MCPHost = { esc: esc, api: api, toast: toast };

  var KEY = "mcp-host-theme";
  var MODES = ["system", "light", "dark"];
  var LABELS = { system: "\u25D0 Auto", light: "\u2600 Light", dark: "\u263E Dark" };
  var mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: light)") : null;
  function getMode() {
    var m = null;
    try { m = localStorage.getItem(KEY); } catch (e) {}
    return MODES.indexOf(m) >= 0 ? m : "system";
  }
  function applyTheme() {
    var m = getMode();
    var light = m === "light" || (m === "system" && mq && mq.matches);
    document.documentElement.dataset.theme = light ? "light" : "dark";
    var b = document.getElementById("host-theme");
    if (b) {
      var next = MODES[(MODES.indexOf(m) + 1) % MODES.length];
      b.textContent = LABELS[m];
      b.title = "Theme: " + LABELS[m].slice(2) + " (click for " + LABELS[next].slice(2) + ")";
    }
  }
  var tbtn = document.getElementById("host-theme");
  if (tbtn) {
    tbtn.addEventListener("click", function () {
      var next = MODES[(MODES.indexOf(getMode()) + 1) % MODES.length];
      try { localStorage.setItem(KEY, next); } catch (e) {}
      applyTheme();
    });
  }
  if (mq) {
    var onChange = function () { if (getMode() === "system") applyTheme(); };
    if (mq.addEventListener) mq.addEventListener("change", onChange); else if (mq.addListener) mq.addListener(onChange);
  }
  window.addEventListener("storage", function (e) { if (e.key === KEY) applyTheme(); });
  applyTheme();

  var box = document.getElementById("host-nav-links");
  if (box) {
    api("/api/web-uis").then(function (d) {
      box.innerHTML = d.uis.map(function (u) {
        var cur = location.pathname.indexOf(u.url_path) === 0 ? " current" : "";
        return '<a class="' + cur.trim() + '" href="' + esc(u.url_path) + '">' + esc(u.title) + "</a>";
      }).join("");
    }).catch(function () {});
  }
})();
