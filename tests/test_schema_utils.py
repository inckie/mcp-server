from __future__ import annotations

from mcp_host.schema_utils import schema_from_handler


def _no_params() -> None:
    pass


def _required_params(from_date: str, to_date: str) -> None:
    pass


def _optional_params(latitude: float, longitude: float, max_distance_km: float | None = None) -> None:
    pass


def _default_value(width: int = 800, padding: int = 12) -> None:
    pass


def _list_param(items: list[str]) -> None:
    pass


def test_no_params() -> None:
    schema = schema_from_handler(_no_params)

    assert schema["type"] == "object"
    assert schema["properties"] == {}
    assert "required" not in schema


def test_required_string_params() -> None:
    schema = schema_from_handler(_required_params)

    assert schema["properties"]["from_date"] == {"type": "string"}
    assert schema["properties"]["to_date"] == {"type": "string"}
    assert set(schema["required"]) == {"from_date", "to_date"}


def test_optional_float_param() -> None:
    schema = schema_from_handler(_optional_params)

    assert schema["properties"]["latitude"] == {"type": "number"}
    assert schema["properties"]["longitude"] == {"type": "number"}
    # Optional[float] with default=None -> number, with default, and NOT required
    assert schema["properties"]["max_distance_km"] == {"type": "number", "default": None}
    assert "max_distance_km" not in schema.get("required", [])
    assert "latitude" in schema["required"]
    assert "longitude" in schema["required"]


def test_default_values_included() -> None:
    schema = schema_from_handler(_default_value)

    assert schema["properties"]["width"]["default"] == 800
    assert schema["properties"]["padding"]["default"] == 12
    assert "required" not in schema


def test_list_param() -> None:
    schema = schema_from_handler(_list_param)

    assert schema["properties"]["items"]["type"] == "array"
    assert schema["properties"]["items"]["items"] == {"type": "string"}


def test_datetime_diff_schema_has_correct_param_names() -> None:
    from mcp_host.plugins.datetime_plugin import DateTimePlugin
    host_plugin = DateTimePlugin()

    schema = schema_from_handler(host_plugin.diff)

    assert "from_date" in schema["properties"]
    assert "to_date" in schema["properties"]
    assert set(schema["required"]) == {"from_date", "to_date"}
    assert "start_date" not in schema["properties"]
    assert "end_date" not in schema["properties"]


def test_tools_list_contains_param_names(monkeypatch) -> None:
    from mcp_host.host import MCPHost
    from mcp_host.plugins.datetime_plugin import get_plugin
    from mcp_host.stdio_server import StdioMCPServer

    host = MCPHost(version="0.1.0")
    host.register_plugin(get_plugin())
    server = StdioMCPServer(host)

    response = server.process_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    )
    assert response is not None
    tools = {tool["name"]: tool for tool in response["result"]["tools"]}

    diff_schema = tools["datetime.diff"]["inputSchema"]
    assert "from_date" in diff_schema["properties"]
    assert "to_date" in diff_schema["properties"]

    now_schema = tools["datetime.now"]["inputSchema"]
    assert "timezone_offset_hours" in now_schema["properties"]
    assert now_schema["properties"]["timezone_offset_hours"]["default"] == 0.0

