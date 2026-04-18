import pytest

from mcp_host.host import MCPHost
from mcp_host.plugins.miami_metromover.parsers import (
    parse_arrivals_xml,
    parse_loop_shape_xml,
    parse_shape_loops_xml,
    parse_stations_xml,
    parse_trains_xml,
)
from mcp_host.plugins.miami_metromover.plugin import MiamiMetroMoverPlugin
from mcp_host.plugins.miami_metromover.service import MiamiMetroMoverService

_TRAINS_XML = """<?xml version=\"1.0\" encoding=\"utf-8\"?>
<TR>
  <Train>
    <TrainID>943</TrainID>
    <Latitude>25.773137</Latitude>
    <Longitude>-80.18738</Longitude>
    <vehDirection>S</vehDirection>
    <LoopID>INN</LoopID>
    <LoopName>Inner</LoopName>
  </Train>
</TR>
"""

_ARRIVALS_XML = """<?xml version=\"1.0\" encoding=\"utf-8\"?>
<Root>
  <Info>
    <firstLoopID>INN</firstLoopID>
    <firstLoopName>Inner</firstLoopName>
    <firstTime1>ARR</firstTime1>
    <firstTime2>2 min</firstTime2>
    <secondLoopID>OUT</secondLoopID>
    <secondLoopName>Outer</secondLoopName>
    <secondTime1>5 min</secondTime1>
    <secondTime2>8 min</secondTime2>
  </Info>
</Root>
"""

_STATIONS_XML = """<?xml version=\"1.0\" encoding=\"utf-8\"?>
<RecordSet>
  <Record>
    <StationID>GVT</StationID>
    <StationIDshow>GVT</StationIDshow>
    <Station>Government Center</Station>
    <Address>101 NW First Street</Address>
    <City>Miami</City>
    <State>FL</State>
    <Zip>33128</Zip>
    <ConnectingOther>Brightline, Metrorail, Tri-Rail</ConnectingOther>
    <PlacesOfInterest>HistoryMiami</PlacesOfInterest>
    <Other/>
    <Latitude>25.775899</Latitude>
    <Longitude>-80.196109</Longitude>
  </Record>
  <Record>
    <StationID>BYP</StationID>
    <StationIDshow>BYP</StationIDshow>
    <Station>Bayfront Park</Station>
    <Latitude>25.773091</Latitude>
    <Longitude>-80.187334</Longitude>
  </Record>
</RecordSet>
"""

_LOOPS_XML = """<?xml version=\"1.0\" encoding=\"utf-8\"?>
<RecordSet>
  <Record><LoopID>BKL</LoopID></Record>
  <Record><LoopID>OMN</LoopID></Record>
  <Record><LoopID>INN</LoopID></Record>
</RecordSet>
"""

_LOOP_SHAPE_XML = """<?xml version=\"1.0\" encoding=\"utf-8\"?>
<RecordSet>
  <Record>
    <LoopID>INN</LoopID>
    <OrderNum>2</OrderNum>
    <Latitude>25.771888</Latitude>
    <Longitude>-80.190582</Longitude>
  </Record>
  <Record>
    <LoopID>INN</LoopID>
    <OrderNum>1</OrderNum>
    <Latitude>25.771922</Latitude>
    <Longitude>-80.19095</Longitude>
  </Record>
  <Record>
    <LoopID>INN</LoopID>
    <OrderNum>3</OrderNum>
    <Latitude>25.771769</Latitude>
    <Longitude>-80.190279</Longitude>
  </Record>
</RecordSet>
"""


class _FakeService(MiamiMetroMoverService):
    def get_trains(self, train_id: str | None = None) -> list[dict[str, object]]:
        return [{"id": 1, "loopId": "INN", "trainIdFilter": train_id}]

    def get_station_arrivals(self, station_id: str) -> list[dict[str, object]]:
        return [{"loopId": "INN", "arrivals": ["ARR"], "station": station_id}]

    def get_stations(self) -> list[dict[str, object]]:
        return [
            {
                "id": "GVT",
                "title": "Government Center",
                "latitude": 25.775899,
                "longitude": -80.196109,
            },
            {
                "id": "BYP",
                "title": "Bayfront Park",
                "latitude": 25.773091,
                "longitude": -80.187334,
            },
        ]

    def get_loops(self) -> list[str]:
        return ["BKL", "OMN", "INN"]

    def get_loop_shape(self, loop_id: str) -> list[dict[str, object]]:
        if loop_id == "INN":
            return [
                {
                    "loopId": "INN",
                    "order": 1,
                    "latitude": 25.771922,
                    "longitude": -80.19095,
                },
                {
                    "loopId": "INN",
                    "order": 2,
                    "latitude": 25.771888,
                    "longitude": -80.190582,
                },
                {
                    "loopId": "INN",
                    "order": 3,
                    "latitude": 25.771769,
                    "longitude": -80.190279,
                },
            ]
        return []


def test_parse_trains_xml() -> None:
    trains = parse_trains_xml(_TRAINS_XML)

    assert trains == [
        {
            "id": 943,
            "latitude": 25.773137,
            "longitude": -80.18738,
            "loopId": "INN",
            "loopName": "Inner",
            "direction": "S",
        }
    ]


def test_parse_arrivals_xml() -> None:
    arrivals = parse_arrivals_xml(_ARRIVALS_XML)

    assert arrivals == [
        {"loopId": "INN", "loopName": "Inner", "arrivals": ["ARR", "2 min"]},
        {"loopId": "OUT", "loopName": "Outer", "arrivals": ["5 min", "8 min"]},
    ]


def test_parse_stations_xml() -> None:
    stations = parse_stations_xml(_STATIONS_XML)

    assert stations[0]["id"] == "GVT"
    assert stations[0]["title"] == "Government Center"
    assert stations[0]["latitude"] == 25.775899
    assert stations[0]["longitude"] == -80.196109


def test_parse_shape_loops_xml() -> None:
    loops = parse_shape_loops_xml(_LOOPS_XML)

    assert loops == ["BKL", "OMN", "INN"]


def test_parse_loop_shape_xml() -> None:
    points = parse_loop_shape_xml(_LOOP_SHAPE_XML)

    assert [point["order"] for point in points] == [1, 2, 3]
    assert points[0]["loopId"] == "INN"


def test_plugin_capabilities() -> None:
    host = MCPHost(version="0.1.0")
    host.register_plugin(MiamiMetroMoverPlugin(service=_FakeService()))

    stations = host.invoke("miami_metromover", "list_stations")
    trains = host.invoke("miami_metromover", "get_trains", train_id="943")
    arrivals = host.invoke(
        "miami_metromover",
        "get_station_arrivals",
        station_id="gvt",
    )
    nearest = host.invoke(
        "miami_metromover",
        "find_nearest_station",
        latitude=25.7759,
        longitude=-80.1960,
    )
    loops = host.invoke("miami_metromover", "list_loops")
    loop_svg = host.invoke("miami_metromover", "get_loop_svg", loop_id="inn")

    assert any(item["id"] == "GVT" for item in stations)
    assert trains == [{"id": 1, "loopId": "INN", "trainIdFilter": "943"}]
    assert arrivals["stationId"] == "GVT"
    assert arrivals["arrivals"][0]["station"] == "GVT"
    assert nearest["station"]["id"] == "GVT"
    assert nearest["distanceKm"] < 0.02
    assert loops == ["BKL", "OMN", "INN"]
    assert loop_svg["loopId"] == "INN"
    assert loop_svg["pointCount"] == 3
    assert "<svg" in loop_svg["svg"]


def test_get_loop_svg_unknown_loop_raises() -> None:
    host = MCPHost(version="0.1.0")
    host.register_plugin(MiamiMetroMoverPlugin(service=_FakeService()))

    with pytest.raises(ValueError, match="Unknown loop_id"):
        host.invoke("miami_metromover", "get_loop_svg", loop_id="XYZ")


def test_find_nearest_station_with_max_distance_km() -> None:
    host = MCPHost(version="0.1.0")
    host.register_plugin(MiamiMetroMoverPlugin(service=_FakeService()))

    nearest = host.invoke(
        "miami_metromover",
        "find_nearest_station",
        latitude=25.7759,
        longitude=-80.1960,
        max_distance_km=0.05,
    )

    assert nearest["station"]["id"] == "GVT"


def test_find_nearest_station_outside_max_distance_km_raises() -> None:
    host = MCPHost(version="0.1.0")
    host.register_plugin(MiamiMetroMoverPlugin(service=_FakeService()))

    with pytest.raises(ValueError, match="No station found within"):
        host.invoke(
            "miami_metromover",
            "find_nearest_station",
            latitude=25.7759,
            longitude=-80.1960,
            max_distance_km=0.001,
        )


def test_find_nearest_station_invalid_max_distance_km_raises() -> None:
    host = MCPHost(version="0.1.0")
    host.register_plugin(MiamiMetroMoverPlugin(service=_FakeService()))

    with pytest.raises(ValueError, match="max_distance_km"):
        host.invoke(
            "miami_metromover",
            "find_nearest_station",
            latitude=25.7759,
            longitude=-80.1960,
            max_distance_km=0,
        )


