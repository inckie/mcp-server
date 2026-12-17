import json

from mcp_host import skills as skill_lib
from mcp_host.host import MCPHost
from mcp_host.mcp_client import retry_connect_server
from mcp_host.plugin_api import Plugin
from mcp_host.plugins.host_control import get_plugin
from mcp_host.stdio_server import StdioMCPServer


class SkillPlugin(Plugin):
    name = "demo"
    description = "Demo plugin"
    skill = "Call `demo.ping` first."
    skill_summary = "Ping things."

    def register(self, host: MCPHost) -> None:
        host.register_capability(self.name, "ping", lambda: "pong")


class PlainPlugin(Plugin):
    name = "plain"
    description = "No skill here"

    def register(self, host: MCPHost) -> None:
        host.register_capability(self.name, "x", lambda: 1)


def _server(*plugins: Plugin) -> tuple[MCPHost, StdioMCPServer]:
    host = MCPHost(version="1", settings_path=None)
    host.register_plugin(get_plugin())
    for p in plugins:
        host.register_plugin(p)
    return host, StdioMCPServer(host)


def _rpc(server: StdioMCPServer, method: str, params: dict | None = None) -> dict:
    return server.process_message({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def test_host_skill_api_lists_enabled_plugins_only() -> None:
    host, _ = _server(SkillPlugin(), PlainPlugin())
    assert host.get_plugin_skill("demo") == "Call `demo.ping` first."
    assert host.get_plugin_skill("plain") == ""
    skills = {s["plugin"]: s for s in host.list_plugin_skills()}
    assert skills["demo"]["summary"] == "Ping things." and "plain" not in skills
    assert skills["host_control"]["skill"]
    host.disable_plugin("demo")
    assert "demo" not in {s["plugin"] for s in host.list_plugin_skills()}


def test_summary_defaults_to_description() -> None:
    class NoSummary(SkillPlugin):
        name = "ns"
        skill_summary = ""

    host, _ = _server(NoSummary())
    assert {s["plugin"]: s for s in host.list_plugin_skills()}["ns"]["summary"] == "Demo plugin"


def test_initialize_instructions_and_capabilities() -> None:
    _, server = _server(SkillPlugin(), PlainPlugin())
    result = _rpc(server, "initialize")["result"]
    text = result["instructions"]
    assert text.startswith("Tool names are <plugin>.<capability>")
    assert "## demo\nCall `demo.ping` first." in text and "## host_control" in text and "## plain" not in text
    assert result["capabilities"]["prompts"] == {} and result["capabilities"]["resources"] == {}
    assert result["capabilities"]["tools"] == {"listChanged": True}


def test_instructions_overflow_lists_remaining_skills() -> None:
    class Big(SkillPlugin):
        name = "big"
        skill = "x" * 13000

    _, server = _server(Big(), SkillPlugin())
    text = _rpc(server, "initialize")["result"]["instructions"]
    assert len(text) < 12500 and "## host_control" in text
    assert "call host_control.get_skill('big')" in text and "## big" not in text


def test_prompts_and_resources() -> None:
    _, server = _server(SkillPlugin())
    prompts = _rpc(server, "prompts/list")["result"]["prompts"]
    assert {p["name"] for p in prompts} == {"skill_demo", "skill_host_control"}
    got = _rpc(server, "prompts/get", {"name": "skill_demo"})["result"]
    assert got["messages"] == [{"role": "user", "content": {"type": "text", "text": "Call `demo.ping` first."}}]
    assert _rpc(server, "prompts/get", {"name": "skill_zzz"})["error"]["code"] == -32602
    resources = _rpc(server, "resources/list")["result"]["resources"]
    assert {"uri": "skill://demo", "name": "demo skill", "description": "Ping things.", "mimeType": "text/markdown"} in resources
    contents = _rpc(server, "resources/read", {"uri": "skill://demo"})["result"]["contents"]
    assert contents == [{"uri": "skill://demo", "mimeType": "text/markdown", "text": "Call `demo.ping` first."}]
    assert "error" in _rpc(server, "resources/read", {"uri": "skill://zzz"})


def test_no_skills_means_no_instructions() -> None:
    host = MCPHost(version="1", settings_path=None)
    host.register_plugin(PlainPlugin())
    result = _rpc(StdioMCPServer(host), "initialize")["result"]
    assert "instructions" not in result
    assert skill_lib.build_instructions("h", [], "x") == ""


def test_host_control_get_skill() -> None:
    host, _ = _server(SkillPlugin(), PlainPlugin())
    assert host.invoke("host_control", "get_skill", plugin="demo") == "Call `demo.ping` first."
    index = host.invoke("host_control", "get_skill")
    assert {"plugin": "demo", "summary": "Ping things."} in index and all("skill" not in i for i in index)
    for bad in ("plain", "nope"):
        try:
            host.invoke("host_control", "get_skill", plugin=bad)
        except ValueError:
            continue
        raise AssertionError("expected ValueError")
    assert json.dumps(index)


def test_external_server_instructions_become_its_skill() -> None:
    import mcp_host.mcp_client as mc

    class FakeClient:
        def __init__(self, *a, **k) -> None:
            pass

        def start(self) -> None:
            pass

        def call(self, method, params=None):
            if method == "initialize":
                return {"protocolVersion": "2024-11-05", "instructions": "  Use ext_tool for X.  "}
            return {"tools": [{"name": "ext_tool", "description": "d", "inputSchema": {"type": "object"}}]}

        def send_notification(self, *a, **k) -> None:
            pass

        def close(self) -> None:
            pass

    original = mc.McpHttpClient
    mc.McpHttpClient = FakeClient
    try:
        host = MCPHost(version="1", settings_path=None)
        assert retry_connect_server(host, "ext", {"url": "http://localhost:1"})
    finally:
        mc.McpHttpClient = original
    assert host.get_plugin_skill("ext") == "Use ext_tool for X."
    assert [s["plugin"] for s in host.list_plugin_skills()] == ["ext"]
