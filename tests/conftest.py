from pathlib import Path
import pytest
from mcp_host.host import MCPHost


@pytest.fixture(autouse=True)
def isolate_host_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Prevent tests from reading or mutating the repo's .settings/ui_state.json."""
    settings_file = str(tmp_path / "ui_state.json")
    monkeypatch.setattr(MCPHost, "_get_settings_path", lambda self: settings_file)
    monkeypatch.setenv("AGENT_CHAT_DB_PATH", str(tmp_path / "default_agent_chat.db"))  # never the real chat history
    monkeypatch.setenv("AGENTS_POD_DATA_DIR", str(tmp_path / "default_pods"))  # never the real pod store


@pytest.fixture
def web_host():
    """Return a context-manager factory: `with web_host(host) as base_url:` serves the host's web app."""
    from contextlib import contextmanager

    from mcp_host.http_server import HttpMCPServer
    from mcp_host.web import HostWebApp

    @contextmanager
    def _serve(host: MCPHost, mcp: bool = False):
        mcp_server = None
        if mcp:
            from mcp_host.stdio_server import StdioMCPServer

            mcp_server = StdioMCPServer(host)
        server = HttpMCPServer(mcp_server, port=0, web_app=HostWebApp(host))
        url = server.start()
        try:
            yield url
        finally:
            server.stop()

    return _serve
