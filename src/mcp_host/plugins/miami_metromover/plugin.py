from __future__ import annotations

import math

from mcp_host.host import MCPHost
from mcp_host.plugin_api import Plugin
from mcp_host.plugins.miami_metromover.service import MiamiMetroMoverService

_STATIONS = {
    "OMN": "Adrienne Arsht Center",
    "BYP": "Bayfront Park",
    "BLK": "Brickell",
    "EIS": "Brickell City Centre (Eighth Street)",
    "CNT": "College North",
    "CBY": "College/Bayside",
    "ELS": "Eleventh Street",
    "FFS": "Fifth Street",
    "FIN": "Financial District",
    "FSS": "First Street",
    "FRT": "Freedom Tower",
    "GVT": "Government Center",
    "KNC": "Knight Center",
    "MAV": "Miami Avenue",
    "BCP": "Museum Park",
    "PKW": "Park West",
    "RVW": "Riverwalk",
    "SCB": "School Board",
    "TSP": "Tenth Street/Promenade",
    "THS": "Third Street",
    "ASP": "Wilkie D. Ferguson, Jr.",
}


class MiamiMetroMoverPlugin(Plugin):
    name = "miami_metromover"
    description = "Miami-Dade MetroMover trains and station arrivals."

    def __init__(self, service: MiamiMetroMoverService | None = None) -> None:
        self._service = service or MiamiMetroMoverService()

    def register(self, host: MCPHost) -> None:
        host.register_capability(self.name, "list_stations", self.list_stations)
        host.register_capability(self.name, "list_loops", self.list_loops)
        host.register_capability(self.name, "get_trains", self.get_trains)
        host.register_capability(
            self.name,
            "get_station_arrivals",
            self.get_station_arrivals,
        )
        host.register_capability(self.name, "get_loop_svg", self.get_loop_svg)
        host.register_capability(
            self.name,
            "find_nearest_station",
            self.find_nearest_station,
        )

    def list_stations(self) -> list[dict[str, str]]:
        return [
            {"id": station_id, "title": title}
            for station_id, title in sorted(_STATIONS.items())
        ]

    def get_trains(self, train_id: str | None = None) -> list[dict[str, object]]:
        return self._service.get_trains(train_id=train_id)

    def list_loops(self) -> list[str]:
        return self._service.get_loops()

    def get_station_arrivals(self, station_id: str) -> dict[str, object]:
        normalized = station_id.strip().upper()
        if normalized not in _STATIONS:
            raise ValueError(f"Unknown station_id '{station_id}'.")

        return {
            "stationId": normalized,
            "stationTitle": _STATIONS[normalized],
            "arrivals": self._service.get_station_arrivals(normalized),
        }

    def get_loop_svg(
        self,
        loop_id: str,
        width: int = 800,
        height: int = 800,
        padding: int = 12,
    ) -> dict[str, object]:
        normalized = loop_id.strip().upper()
        if not normalized:
            raise ValueError("loop_id is required.")
        if width <= 0 or height <= 0:
            raise ValueError("width and height must be greater than 0.")
        if padding < 0:
            raise ValueError("padding must be 0 or greater.")

        loops = self._service.get_loops()
        if normalized not in loops:
            raise ValueError(f"Unknown loop_id '{loop_id}'.")

        shape_points = self._service.get_loop_shape(normalized)
        if len(shape_points) < 2:
            raise ValueError(f"Loop '{normalized}' shape has too few points.")

        svg = _shape_to_svg(shape_points, normalized, width, height, padding)
        return {
            "loopId": normalized,
            "pointCount": len(shape_points),
            "svg": svg,
        }

    def find_nearest_station(
        self,
        latitude: float,
        longitude: float,
        max_distance_km: float | None = None,
    ) -> dict[str, object]:
        if max_distance_km is not None and max_distance_km <= 0:
            raise ValueError("max_distance_km must be greater than 0.")

        stations = self._service.get_stations()
        if not stations:
            raise ValueError("No MetroMover stations available.")

        nearest: dict[str, object] | None = None
        nearest_distance = float("inf")

        for station in stations:
            station_lat = station.get("latitude")
            station_lon = station.get("longitude")
            if not isinstance(station_lat, float) or not isinstance(station_lon, float):
                continue

            distance_km = _haversine_km(latitude, longitude, station_lat, station_lon)
            if distance_km < nearest_distance:
                nearest = station
                nearest_distance = distance_km

        if nearest is None:
            raise ValueError("No station with coordinates available.")

        if max_distance_km is not None and nearest_distance > max_distance_km:
            raise ValueError(
                "No station found within "
                f"{max_distance_km:.3f} km (nearest is {nearest_distance:.3f} km)."
            )

        return {
            "station": nearest,
            "distanceKm": round(nearest_distance, 3),
        }


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    earth_radius_km = 6371.0
    lat1_rad = math.radians(lat1)
    lon1_rad = math.radians(lon1)
    lat2_rad = math.radians(lat2)
    lon2_rad = math.radians(lon2)

    d_lat = lat2_rad - lat1_rad
    d_lon = lon2_rad - lon1_rad

    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(d_lon / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return earth_radius_km * c


def _shape_to_svg(
    points: list[dict[str, object]],
    loop_id: str,
    width: int,
    height: int,
    padding: int,
) -> str:
    coords = [
        (float(point["longitude"]), float(point["latitude"]))
        for point in points
        if isinstance(point.get("longitude"), float)
        and isinstance(point.get("latitude"), float)
    ]
    if len(coords) < 2:
        raise ValueError(f"Loop '{loop_id}' has no drawable coordinates.")

    min_lon = min(item[0] for item in coords)
    max_lon = max(item[0] for item in coords)
    min_lat = min(item[1] for item in coords)
    max_lat = max(item[1] for item in coords)

    lon_span = max(max_lon - min_lon, 1e-9)
    lat_span = max(max_lat - min_lat, 1e-9)

    drawable_width = max(width - 2 * padding, 1)
    drawable_height = max(height - 2 * padding, 1)
    scale = min(drawable_width / lon_span, drawable_height / lat_span)

    x_offset = (width - (lon_span * scale)) / 2
    y_offset = (height - (lat_span * scale)) / 2

    def project(lon: float, lat: float) -> tuple[float, float]:
        x = x_offset + (lon - min_lon) * scale
        # SVG y-axis grows downward, so latitude is inverted.
        y = y_offset + (max_lat - lat) * scale
        return x, y

    polyline = " ".join(
        f"{x:.2f},{y:.2f}" for (x, y) in (project(lon, lat) for (lon, lat) in coords)
    )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="MetroMover loop {loop_id}">'
        "<rect width=\"100%\" height=\"100%\" fill=\"white\"/>"
        f'<polyline fill="none" stroke="#006600" stroke-width="2" points="{polyline}"/>'
        "</svg>"
    )


def get_plugin() -> Plugin:
    return MiamiMetroMoverPlugin()

