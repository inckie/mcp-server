from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Generic, TypeVar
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

_T = TypeVar("_T")
_CACHE_TTL_SECONDS = 3600.0  # 1 hour


@dataclass
class _CacheEntry(Generic[_T]):
    value: _T
    expires_at: float


class _TTLCache(Generic[_T]):
    """Single-value TTL cache."""

    def __init__(self, ttl_seconds: float) -> None:
        self._ttl = ttl_seconds
        self._entry: _CacheEntry[_T] | None = None

    def get(self) -> _T | None:
        if self._entry is None or time.monotonic() > self._entry.expires_at:
            return None
        return self._entry.value

    def set(self, value: _T) -> None:
        self._entry = _CacheEntry(value=value, expires_at=time.monotonic() + self._ttl)

    def invalidate(self) -> None:
        self._entry = None


class _KeyedTTLCache(Generic[_T]):
    """Key-keyed TTL cache (e.g. per loop_id)."""

    def __init__(self, ttl_seconds: float) -> None:
        self._ttl = ttl_seconds
        self._entries: dict[str, _CacheEntry[_T]] = {}

    def get(self, key: str) -> _T | None:
        entry = self._entries.get(key)
        if entry is None or time.monotonic() > entry.expires_at:
            return None
        return entry.value

    def set(self, key: str, value: _T) -> None:
        self._entries[key] = _CacheEntry(value=value, expires_at=time.monotonic() + self._ttl)

    def invalidate(self, key: str | None = None) -> None:
        if key is None:
            self._entries.clear()
        else:
            self._entries.pop(key, None)


class MiamiMetroMoverService:
    def __init__(self) -> None:
        self._stations_cache: _TTLCache[list[dict[str, object]]] = _TTLCache(_CACHE_TTL_SECONDS)
        self._loops_cache: _TTLCache[list[str]] = _TTLCache(_CACHE_TTL_SECONDS)
        self._loop_shape_cache: _KeyedTTLCache[list[dict[str, object]]] = _KeyedTTLCache(
            _CACHE_TTL_SECONDS
        )
    def get_trains(self, train_id: str | None = None) -> list[dict[str, object]]:
        # Handle string "null" from MCP clients that serialize None as "null"
        if train_id == "null":
            train_id = None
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
        cached = self._stations_cache.get()
        if cached is not None:
            return cached
        result = parse_stations_xml(self._fetch_xml(_STATIONS_URL))
        self._stations_cache.set(result)
        return result

    def get_loops(self) -> list[str]:
        cached = self._loops_cache.get()
        if cached is not None:
            return cached
        result = parse_shape_loops_xml(self._fetch_xml(_LOOPS_URL))
        self._loops_cache.set(result)
        return result

    def get_loop_shape(self, loop_id: str) -> list[dict[str, object]]:
        cached = self._loop_shape_cache.get(loop_id)
        if cached is not None:
            return cached
        query = urlencode({"LoopID": loop_id})
        result = parse_loop_shape_xml(self._fetch_xml(f"{_LOOP_SHAPE_URL}?{query}"))
        self._loop_shape_cache.set(loop_id, result)
        return result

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


