from __future__ import annotations

import json
from typing import cast

import pytest

from mcp_host.host import MCPHost
from mcp_host.plugins.weather import OpenMeteoService, WeatherPlugin
from mcp_host.stdio_server import StdioMCPServer


class _FakeResponse:
    def __init__(self, body: str) -> None:
        self._body = body.encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class _FakeService(OpenMeteoService):
    def get_current_weather(
        self,
        latitude: float,
        longitude: float,
        timezone: str = "auto",
    ) -> dict[str, object]:
        return {
            "latitude": latitude,
            "longitude": longitude,
            "timezone": timezone,
            "current": {"temperature_2m": 29.5},
        }

    def get_hourly_forecast(
        self,
        latitude: float,
        longitude: float,
        hours: int = 24,
        timezone: str = "auto",
    ) -> dict[str, object]:
        return {
            "latitude": latitude,
            "longitude": longitude,
            "timezone": timezone,
            "requestedHours": hours,
            "hourly": [{"time": "2026-04-18T12:00", "temperature_2m": 29.5}],
        }


def test_open_meteo_service_current(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_host.plugins import weather

    def fake_urlopen(request, timeout: int):
        assert "current=" in request.full_url
        return _FakeResponse(
            json.dumps(
                {
                    "latitude": 25.7743,
                    "longitude": -80.1937,
                    "timezone": "America/New_York",
                    "timezone_abbreviation": "EDT",
                    "current": {"temperature_2m": 28.1},
                }
            )
        )

    monkeypatch.setattr(weather, "urlopen", fake_urlopen)

    result = OpenMeteoService().get_current_weather(25.7743, -80.1937)

    current = cast(dict[str, object], result["current"])
    assert current["temperature_2m"] == 28.1
    assert result["timezone"] == "America/New_York"


def test_open_meteo_service_hourly(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_host.plugins import weather

    def fake_urlopen(request, timeout: int):
        assert "hourly=" in request.full_url
        return _FakeResponse(
            json.dumps(
                {
                    "latitude": 25.7743,
                    "longitude": -80.1937,
                    "timezone": "America/New_York",
                    "timezone_abbreviation": "EDT",
                    "hourly": {
                        "time": ["2026-04-18T10:00", "2026-04-18T11:00"],
                        "temperature_2m": [28.0, 29.0],
                        "rain": [0.0, 0.0],
                        "showers": [0.0, 0.0],
                        "snowfall": [0.0, 0.0],
                        "precipitation_probability": [2, 4],
                        "apparent_temperature": [30.0, 31.0],
                        "relative_humidity_2m": [70, 68],
                        "wind_speed_10m": [12.5, 14.2],
                    },
                }
            )
        )

    monkeypatch.setattr(weather, "urlopen", fake_urlopen)

    result = OpenMeteoService().get_hourly_forecast(25.7743, -80.1937, hours=1)

    assert result["requestedHours"] == 1
    hourly = cast(list[dict[str, object]], result["hourly"])
    assert len(hourly) == 1
    assert hourly[0]["temperature_2m"] == 28.0


def test_weather_plugin_capabilities() -> None:
    host = MCPHost(version="0.1.0")
    host.register_plugin(WeatherPlugin(service=_FakeService()))

    current = host.invoke(
        "weather",
        "get_current_weather",
        latitude=25.7743,
        longitude=-80.1937,
    )
    forecast = host.invoke(
        "weather",
        "get_hourly_forecast",
        latitude=25.7743,
        longitude=-80.1937,
        hours=1,
    )

    assert current["current"]["temperature_2m"] == 29.5
    assert forecast["requestedHours"] == 1


def test_weather_plugin_validates_inputs() -> None:
    host = MCPHost(version="0.1.0")
    host.register_plugin(WeatherPlugin(service=_FakeService()))

    with pytest.raises(ValueError, match="latitude"):
        host.invoke("weather", "get_current_weather", latitude=95.0, longitude=0.0)

    with pytest.raises(ValueError, match="hours"):
        host.invoke(
            "weather",
            "get_hourly_forecast",
            latitude=25.0,
            longitude=-80.0,
            hours=0,
        )


def test_weather_tools_schema_exposed() -> None:
    host = MCPHost(version="0.1.0")
    host.register_plugin(WeatherPlugin(service=_FakeService()))
    server = StdioMCPServer(host)

    response = server.process_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    )
    assert response is not None
    tools = {tool["name"]: tool for tool in response["result"]["tools"]}

    current_schema = tools["weather.get_current_weather"]["inputSchema"]
    assert set(current_schema.get("required", [])) == {"latitude", "longitude"}
    assert "timezone" in current_schema["properties"]

    hourly_schema = tools["weather.get_hourly_forecast"]["inputSchema"]
    assert set(hourly_schema.get("required", [])) == {"latitude", "longitude"}
    assert hourly_schema["properties"]["hours"]["default"] == 24

