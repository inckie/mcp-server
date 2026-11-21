from pathlib import Path
import pytest
from mcp_host.host import MCPHost


@pytest.fixture(autouse=True)
def isolate_host_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Prevent tests from reading or mutating the repo's .settings/ui_state.json."""
    settings_file = str(tmp_path / "ui_state.json")
    monkeypatch.setattr(MCPHost, "_get_settings_path", lambda self: settings_file)
