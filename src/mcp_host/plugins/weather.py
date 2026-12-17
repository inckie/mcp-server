from __future__ import annotations

import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from mcp_host.host import MCPHost
from mcp_host.plugin_api import Plugin

_BASE_URL = "https://api.open-meteo.com/v1/forecast"
_DEFAULT_HEADERS = {
    "User-Agent": "mcp-host-weather-plugin/1.0",
    "Accept": "application/json",
}
_HOURLY_FIELDS = [
    "temperature_2m",
    "rain",
    "showers",
    "snowfall",
    "precipitation_probability",
    "apparent_temperature",
    "relative_humidity_2m",
    "wind_speed_10m",
]
_CURRENT_FIELDS = [
    "temperature_2m",
    "relative_humidity_2m",
    "apparent_temperature",
    "rain",
    "showers",
    "snowfall",
    "precipitation_probability",
    "wind_speed_10m",
]


class OpenMeteoService:
    def get_current_weather(
        self,
        latitude: float,
        longitude: float,
        timezone: str = "auto",
    ) -> dict[str, object]:
        payload = self._request(
            {
                "latitude": latitude,
                "longitude": longitude,
                "current": ",".join(_CURRENT_FIELDS),
                "timezone": timezone,
            }
        )
        current = payload.get("current")
        if not isinstance(current, dict):
            raise RuntimeError("Open-Meteo response did not contain a current weather block.")

        return {
            "latitude": payload.get("latitude"),
            "longitude": payload.get("longitude"),
            "timezone": payload.get("timezone"),
            "timezoneAbbreviation": payload.get("timezone_abbreviation"),
            "current": current,
        }

    def get_hourly_forecast(
        self,
        latitude: float,
        longitude: float,
        hours: int = 24,
        timezone: str = "auto",
    ) -> dict[str, object]:
        payload = self._request(
            {
                "latitude": latitude,
                "longitude": longitude,
                "hourly": ",".join(_HOURLY_FIELDS),
                "timezone": timezone,
            }
        )
        hourly = payload.get("hourly")
        if not isinstance(hourly, dict):
            raise RuntimeError("Open-Meteo response did not contain an hourly forecast block.")

        times = hourly.get("time")
        if not isinstance(times, list):
            raise RuntimeError("Open-Meteo hourly forecast did not contain a time axis.")

        max_len = min(hours, len(times))
        rows: list[dict[str, object]] = []
        for i in range(max_len):
            row: dict[str, object] = {"time": times[i]}
            for field in _HOURLY_FIELDS:
                values = hourly.get(field)
                if isinstance(values, list) and i < len(values):
                    row[field] = values[i]
                else:
                    row[field] = None
            rows.append(row)

        return {
            "latitude": payload.get("latitude"),
            "longitude": payload.get("longitude"),
            "timezone": payload.get("timezone"),
            "timezoneAbbreviation": payload.get("timezone_abbreviation"),
            "hourly": rows,
            "requestedHours": hours,
            "availableHours": len(times),
        }

    def _request(self, params: dict[str, object]) -> dict[str, object]:
        query = urlencode(params)
        request = Request(f"{_BASE_URL}?{query}", headers=_DEFAULT_HEADERS)
        try:
            with urlopen(request, timeout=20) as response:
                payload = json.loads(response.read().decode("utf-8"))
                if not isinstance(payload, dict):
                    raise RuntimeError("Open-Meteo returned an unexpected payload type.")
                return payload
        except Exception as error:
            raise RuntimeError(f"Failed to fetch weather from Open-Meteo: {error}") from error


class WeatherPlugin(Plugin):
    name = "weather"
    description = "Simple weather forecasts using Open-Meteo."
    skill_summary = "Current weather and hourly forecasts for coordinates."
    skill = """\
- The tools take coordinates, not place names: look up latitude/longitude yourself first (latitude -90..90, longitude -180..180).
- `get_current_weather` for right now; `get_hourly_forecast` for the next `hours` hours (1..240, default 24).
- `timezone` defaults to "auto" (the location's own zone); times in the result are in that zone."""

    def __init__(self, service: OpenMeteoService | None = None) -> None:
        self._service = service or OpenMeteoService()

    def register(self, host: MCPHost) -> None:
        host.register_capability(self.name, "get_current_weather", self.get_current_weather)
        host.register_capability(self.name, "get_hourly_forecast", self.get_hourly_forecast)

    def get_current_weather(
        self,
        latitude: float,
        longitude: float,
        timezone: str = "auto",
    ) -> dict[str, object]:
        self._validate_coordinates(latitude, longitude)
        return self._service.get_current_weather(latitude, longitude, timezone=timezone)

    def get_hourly_forecast(
        self,
        latitude: float,
        longitude: float,
        hours: int = 24,
        timezone: str = "auto",
    ) -> dict[str, object]:
        self._validate_coordinates(latitude, longitude)
        if hours <= 0:
            raise ValueError("hours must be greater than 0.")
        if hours > 240:
            raise ValueError("hours must be 240 or less.")
        return self._service.get_hourly_forecast(
            latitude,
            longitude,
            hours=hours,
            timezone=timezone,
        )

    def _validate_coordinates(self, latitude: float, longitude: float) -> None:
        if not (-90 <= latitude <= 90):
            raise ValueError("latitude must be between -90 and 90.")
        if not (-180 <= longitude <= 180):
            raise ValueError("longitude must be between -180 and 180.")


def get_plugin() -> Plugin:
    return WeatherPlugin()

