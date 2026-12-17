import json
import urllib.error
import urllib.request

from mcp_host.host import MCPHost
from mcp_host.plugin_api import Plugin


class Demo(Plugin):
    name = "demo"
    description = "Demo plugin"

    def register(self, host: MCPHost) -> None:
        def ping(text: str) -> str:
            """Echo text."""
            return text

        host.register_capability(self.name, "ping", ping)
        host.register_web_ui(self.name, self.handle, title="Demo UI", origin_exempt=("/hook/",))

    def handle(self, req) -> None:
        if req.path == "/":
            req.send_html("<p>demo</p>")
        elif req.path == "/api/echo" and req.method == "POST":
            req.send_json(200, req.json())
        elif req.path == "/hook/x" and req.method == "POST":
            req.send_json(200, {"hook": True})
        elif req.path == "/boom":
            raise RuntimeError("boom")
        else:
            req.not_found()


def make_host() -> MCPHost:
    host = MCPHost(version="9.9", settings_path=None)
    host.register_plugin(Demo())
    return host


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def fetch(url, data=None, headers=None, redirect=True):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers or {}, method="POST" if body is not None else "GET")
    opener = urllib.request.build_opener() if redirect else urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(req) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def test_dashboard_and_static(web_host) -> None:
    host = make_host()
    with web_host(host) as base:
        status, body, _ = fetch(base + "/")
        assert status == 200 and b"host-nav" in body and b"/static/host.js" in body
        status, body, headers = fetch(base + "/static/host.css")
        assert status == 200 and b"--bg:#111318" in body and "css" in headers["Content-Type"]
        assert fetch(base + "/static/dashboard.js")[0] == 200
        assert fetch(base + "/static/nope.js")[0] == 404
        assert host.web_base_url == base
    assert host.web_base_url is None


def test_state_and_uis(web_host) -> None:
    host = make_host()
    with web_host(host) as base:
        state = json.loads(fetch(base + "/api/state")[1])
        assert state["version"] == "9.9" and state["web_base_url"] == base
        plugin = next(p for p in state["plugins"] if p["name"] == "demo")
        assert plugin["status"] == "enabled"
        assert plugin["ui"] == {"title": "Demo UI", "url_path": "/plugins/demo/"}
        assert plugin["tools"] == [{"name": "ping", "enabled": True, "calls": 0}]
        uis = json.loads(fetch(base + "/api/web-uis")[1])["uis"]
        assert uis == [{"plugin": "demo", "title": "Demo UI", "url_path": "/plugins/demo/"}]
        info = json.loads(fetch(base + "/api/plugins/demo/tools/ping")[1])
        assert info["tool"] == "ping" and "text" in json.dumps(info["schema"])


def test_toggle_tool_and_plugin(web_host) -> None:
    host = make_host()
    with web_host(host) as base:
        status, _, _ = fetch(base + "/api/plugins/demo/tools/ping/enabled", {"enabled": False})
        assert status == 200 and not host.is_capability_enabled("demo", "ping")
        fetch(base + "/api/plugins/demo/tools/ping/enabled", {"enabled": True})
        assert host.is_capability_enabled("demo", "ping")
        fetch(base + "/api/plugins/demo/enabled", {"enabled": False})
        assert not host.is_plugin_enabled("demo")
        assert fetch(base + "/api/plugins/demo/enabled", {"enabled": "x"})[0] == 400
        assert fetch(base + "/api/plugins/nope/enabled", {"enabled": True})[0] == 404


def test_cross_origin_post_refused(web_host) -> None:
    host = make_host()
    with web_host(host) as base:
        evil = {"Origin": "http://evil.example"}
        status, body, _ = fetch(base + "/api/plugins/demo/enabled", {"enabled": False}, evil)
        assert status == 403 and json.loads(body)["error"] == "cross-origin request refused"
        assert host.is_plugin_enabled("demo")
        assert fetch(base + "/plugins/demo/api/echo", {"a": 1}, evil)[0] == 403
        assert fetch(base + "/plugins/demo/hook/x", {}, evil)[0] == 200


def test_plugin_routes(web_host) -> None:
    host = make_host()
    with web_host(host) as base:
        status, _, headers = fetch(base + "/plugins/demo", redirect=False)
        assert status == 302 and headers["Location"] == "/plugins/demo/"
        assert fetch(base + "/plugins/demo/")[1] == b"<p>demo</p>"
        assert json.loads(fetch(base + "/plugins/demo/api/echo", {"a": 1})[1]) == {"a": 1}
        assert fetch(base + "/plugins/demo/missing")[0] == 404
        assert fetch(base + "/plugins/unknown/")[0] == 404
        assert fetch(base + "/plugins/demo/boom")[0] == 500
        assert host.get_web_url("demo") == base + "/plugins/demo/"
        host.remove_plugin("demo")
        assert host.get_web_url("demo") is None
        assert fetch(base + "/plugins/demo/")[0] == 404


def test_mcp_still_works_on_same_port(web_host) -> None:
    host = make_host()
    with web_host(host, mcp=True) as base:
        status, body, _ = fetch(base + "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert status == 200
        names = [t["name"] for t in json.loads(body)["result"]["tools"]]
        assert any("ping" in n for n in names)
        assert fetch(base + "/health")[1] == b"ok"
        assert fetch(base + "/")[0] == 200


def test_theme_toggle_and_light_palette():
    from importlib import resources

    from mcp_host.web import render_page

    html = render_page("T", "<p>x</p>")
    assert 'id="host-theme"' in html
    assert "mcp-host-theme" in html.split("</head>")[0]
    assert "dataset.theme" in html.split("</head>")[0]
    css = (resources.files("mcp_host.web") / "static" / "host.css").read_text()
    assert ':root[data-theme="light"]' in css
