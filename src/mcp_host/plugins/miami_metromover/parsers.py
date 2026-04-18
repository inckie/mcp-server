from __future__ import annotations

from xml.etree import ElementTree as ET

_PREFIXES = ["first", "second", "third", "forth", "fifth"]


def _text(node: ET.Element | None) -> str | None:
    if node is None or node.text is None:
        return None
    text = node.text.strip()
    return text if text else None


def _to_float(value: str | None) -> float:
    if value is None:
        return 0.0
    return float(value)


def parse_trains_xml(xml_text: str) -> list[dict[str, object]]:
    root = ET.fromstring(xml_text)
    trains: list[dict[str, object]] = []
    for train_node in root.findall("./Train"):
        data = {child.tag: _text(child) for child in list(train_node)}
        train_id = data.get("TrainID")
        if train_id is None:
            continue

        trains.append(
            {
                "id": int(train_id),
                "latitude": _to_float(data.get("Latitude")),
                "longitude": _to_float(data.get("Longitude")),
                "loopId": data.get("LoopID"),
                "loopName": data.get("LoopName"),
                "direction": data.get("vehDirection"),
            }
        )
    return trains


def parse_arrivals_xml(xml_text: str) -> list[dict[str, object]]:
    root = ET.fromstring(xml_text)
    info = root.find(".//Info")
    if info is None:
        return []

    properties = {child.tag: _text(child) for child in list(info)}
    arrivals: list[dict[str, object]] = []

    for prefix in _PREFIXES:
        loop_id = properties.get(f"{prefix}LoopID")
        if not loop_id:
            break

        loop_name = properties.get(f"{prefix}LoopName")
        if not loop_name or loop_name == "*****":
            break

        times = [
            time
            for time in [
                properties.get(f"{prefix}Time1"),
                properties.get(f"{prefix}Time2"),
            ]
            if time
        ]

        if times:
            arrivals.append(
                {
                    "loopId": loop_id,
                    "loopName": loop_name,
                    "arrivals": times,
                }
            )

    return arrivals


def parse_stations_xml(xml_text: str) -> list[dict[str, object]]:
    root = ET.fromstring(xml_text)
    stations: list[dict[str, object]] = []

    for record in root.findall("./Record"):
        data = {child.tag: _text(child) for child in list(record)}
        station_id = data.get("StationID")
        title = data.get("Station")
        latitude_raw = data.get("Latitude")
        longitude_raw = data.get("Longitude")

        if not station_id or not title or not latitude_raw or not longitude_raw:
            continue

        stations.append(
            {
                "id": station_id,
                "title": title,
                "latitude": float(latitude_raw),
                "longitude": float(longitude_raw),
                "address": data.get("Address"),
                "city": data.get("City"),
                "state": data.get("State"),
                "zip": data.get("Zip"),
                "stationIdShow": data.get("StationIDshow"),
                "connectingOther": data.get("ConnectingOther"),
                "placesOfInterest": data.get("PlacesOfInterest"),
                "other": data.get("Other"),
            }
        )

    return stations


def parse_shape_loops_xml(xml_text: str) -> list[str]:
    root = ET.fromstring(xml_text)
    loops: list[str] = []

    for record in root.findall("./Record"):
        loop_id = _text(record.find("LoopID"))
        if loop_id:
            loops.append(loop_id)

    return loops


def parse_loop_shape_xml(xml_text: str) -> list[dict[str, object]]:
    root = ET.fromstring(xml_text)
    points: list[dict[str, object]] = []

    for record in root.findall("./Record"):
        loop_id = _text(record.find("LoopID"))
        order_raw = _text(record.find("OrderNum"))
        lat_raw = _text(record.find("Latitude"))
        lon_raw = _text(record.find("Longitude"))

        if not loop_id or not order_raw or not lat_raw or not lon_raw:
            continue

        points.append(
            {
                "loopId": loop_id,
                "order": int(order_raw),
                "latitude": float(lat_raw),
                "longitude": float(lon_raw),
            }
        )

    points.sort(key=lambda item: int(item["order"]))
    return points


