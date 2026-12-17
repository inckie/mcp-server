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
