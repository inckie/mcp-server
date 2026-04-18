from __future__ import annotations

from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

from mcp_host.plugins.miami_metromover.parsers import (
    parse_arrivals_xml,
    parse_loop_shape_xml,
    parse_shape_loops_xml,
    parse_stations_xml,
    parse_trains_xml,
)

_API_ROOT = "https://www.miamidade.gov/transit/mobile/xml"
_STATIONS_URL = "http://www.miamidade.gov/transit/WebServices/MoverStations/"
_LOOPS_URL = "http://www.miamidade.gov/transit/WebServices/MoverMapShapeLoops/"
_LOOP_SHAPE_URL = "http://www.miamidade.gov/transit/WebServices/MoverMapShape/"
_DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/xml,text/xml;q=0.9,*/*;q=0.8",
}


class MiamiMetroMoverService:
    def get_trains(self, train_id: str | None = None) -> list[dict[str, object]]:
        query = urlencode({"TrainID": train_id}) if train_id else ""
        url = f"{_API_ROOT}/MoverTrains/"
        if query:
            url = f"{url}?{query}"
        xml_text = self._fetch_xml(url)
        return parse_trains_xml(xml_text)

    def get_station_arrivals(self, station_id: str) -> list[dict[str, object]]:
        query = urlencode({"StationID": station_id})
        url = f"{_API_ROOT}/MoverTracker/?{query}"
        xml_text = self._fetch_xml(url)
        return parse_arrivals_xml(xml_text)

    def get_stations(self) -> list[dict[str, object]]:
        xml_text = self._fetch_xml(_STATIONS_URL)
        return parse_stations_xml(xml_text)

    def get_loops(self) -> list[str]:
        xml_text = self._fetch_xml(_LOOPS_URL)
        return parse_shape_loops_xml(xml_text)

    def get_loop_shape(self, loop_id: str) -> list[dict[str, object]]:
        query = urlencode({"LoopID": loop_id})
        xml_text = self._fetch_xml(f"{_LOOP_SHAPE_URL}?{query}")
        return parse_loop_shape_xml(xml_text)

    def _fetch_xml(self, url: str) -> str:
        try:
            return self._fetch_once(url)
        except HTTPError as error:
            fallback_url = _swap_scheme(url)
            if error.code == 403 and fallback_url != url:
                try:
                    return self._fetch_once(fallback_url)
                except Exception as fallback_error:
                    raise RuntimeError(
                        "Failed to fetch MetroMover XML from "
                        f"'{url}' (HTTP 403). Fallback '{fallback_url}' failed: "
                        f"{fallback_error}"
                    ) from fallback_error

            raise RuntimeError(
                f"Failed to fetch MetroMover XML from '{url}': HTTP {error.code}"
            ) from error
        except URLError as error:
            raise RuntimeError(f"Failed to fetch MetroMover XML from '{url}': {error}") from error

    def _fetch_once(self, url: str) -> str:
        request = Request(url, headers=_DEFAULT_HEADERS)
        with urlopen(request, timeout=20) as response:
            return response.read().decode("utf-8", errors="replace")


def _swap_scheme(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme == "http":
        return urlunsplit(("https", parts.netloc, parts.path, parts.query, parts.fragment))
    if parts.scheme == "https":
        return urlunsplit(("http", parts.netloc, parts.path, parts.query, parts.fragment))
    return url


