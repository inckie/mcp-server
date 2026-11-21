from __future__ import annotations

import time
from email.message import Message
from urllib.error import HTTPError

import pytest

from mcp_host.plugins.miami_metromover import service
from mcp_host.plugins.miami_metromover.service import (
    MiamiMetroMoverService,
    _KeyedTTLCache,
    _TTLCache,
)


class _FakeResponse:
    def __init__(self, body: str) -> None:
        self._body = body.encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


def test_fetch_xml_sends_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_urlopen(request, timeout: int):
        captured["url"] = request.full_url
        captured["user_agent"] = request.headers.get("User-agent")
        captured["accept"] = request.headers.get("Accept")
        captured["timeout"] = timeout
        return _FakeResponse("<RecordSet />")

    monkeypatch.setattr(service, "urlopen", fake_urlopen)

    xml = MiamiMetroMoverService()._fetch_json("http://example.com/feed")

    assert xml == "<RecordSet />"
    assert captured["url"] == "http://example.com/feed"
    assert isinstance(captured["user_agent"], str)
    assert isinstance(captured["accept"], str)
    assert captured["timeout"] == 20


def test_fetch_xml_falls_back_on_403(monkeypatch: pytest.MonkeyPatch) -> None:
    called_urls: list[str] = []

    def fake_urlopen(request, timeout: int):
        called_urls.append(request.full_url)
        if len(called_urls) == 1:
            raise HTTPError(
                request.full_url,
                403,
                "Forbidden",
                hdrs=Message(),
                fp=None,
            )
        return _FakeResponse("<RecordSet><Record><LoopID>INN</LoopID></Record></RecordSet>")

    monkeypatch.setattr(service, "urlopen", fake_urlopen)

    xml = MiamiMetroMoverService()._fetch_json("http://example.com/feed")

    assert "<LoopID>INN</LoopID>" in xml
    assert called_urls == ["http://example.com/feed", "https://example.com/feed"]


def test_fetch_xml_raises_clear_error_when_fallback_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_urlopen(request, timeout: int):
        raise HTTPError(
            request.full_url,
            403,
            "Forbidden",
            hdrs=Message(),
            fp=None,
        )

    monkeypatch.setattr(service, "urlopen", fake_urlopen)

    with pytest.raises(RuntimeError, match="Fallback"):
        MiamiMetroMoverService()._fetch_json("http://example.com/feed")


# ---------------------------------------------------------------------------
# Cache unit tests
# ---------------------------------------------------------------------------


def test_ttl_cache_miss_then_hit() -> None:
    cache: _TTLCache[list[str]] = _TTLCache(ttl_seconds=60)

    assert cache.get() is None

    cache.set(["INN", "OMN"])
    assert cache.get() == ["INN", "OMN"]


def test_ttl_cache_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    cache: _TTLCache[list[str]] = _TTLCache(ttl_seconds=60)
    cache.set(["INN"])

    # Advance monotonic time beyond TTL
    original_monotonic = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: original_monotonic() + 3601)

    assert cache.get() is None


def test_ttl_cache_invalidate() -> None:
    cache: _TTLCache[list[str]] = _TTLCache(ttl_seconds=60)
    cache.set(["INN"])
    cache.invalidate()
    assert cache.get() is None


def test_keyed_ttl_cache_miss_then_hit() -> None:
    cache: _KeyedTTLCache[list[dict[str, object]]] = _KeyedTTLCache(ttl_seconds=60)

    assert cache.get("INN") is None

    data = [{"order": 1, "latitude": 25.77, "longitude": -80.19}]
    cache.set("INN", data)
    assert cache.get("INN") == data
    assert cache.get("OMN") is None


def test_keyed_ttl_cache_invalidate_single() -> None:
    cache: _KeyedTTLCache[list[str]] = _KeyedTTLCache(ttl_seconds=60)
    cache.set("INN", ["a"])
    cache.set("OMN", ["b"])
    cache.invalidate("INN")
    assert cache.get("INN") is None
    assert cache.get("OMN") == ["b"]


def test_keyed_ttl_cache_invalidate_all() -> None:
    cache: _KeyedTTLCache[list[str]] = _KeyedTTLCache(ttl_seconds=60)
    cache.set("INN", ["a"])
    cache.set("OMN", ["b"])
    cache.invalidate()
    assert cache.get("INN") is None
    assert cache.get("OMN") is None


def test_get_stations_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    call_count = 0

    _STATIONS_XML = """<RecordSet>
    <Record>
      <StationID>GVT</StationID><Station>Government Center</Station>
      <Latitude>25.775899</Latitude><Longitude>-80.196109</Longitude>
    </Record>
    </RecordSet>"""

    def fake_urlopen(request, timeout: int):
        nonlocal call_count
        call_count += 1
        return _FakeResponse(_STATIONS_XML)

    monkeypatch.setattr(service, "urlopen", fake_urlopen)
    svc = MiamiMetroMoverService()

    svc.get_stations()
    svc.get_stations()
    svc.get_stations()

    assert call_count == 1, "Expected only one network call due to caching"


def test_get_loop_shape_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    call_count = 0

    _SHAPE_XML = """<RecordSet>
    <Record>
      <LoopID>INN</LoopID><OrderNum>1</OrderNum>
      <Latitude>25.771922</Latitude><Longitude>-80.19095</Longitude>
    </Record>
    </RecordSet>"""

    def fake_urlopen(request, timeout: int):
        nonlocal call_count
        call_count += 1
        return _FakeResponse(_SHAPE_XML)

    monkeypatch.setattr(service, "urlopen", fake_urlopen)
    svc = MiamiMetroMoverService()

    svc.get_loop_shape("INN")
    svc.get_loop_shape("INN")

    assert call_count == 1, "Expected only one network call for same loop_id"


def test_get_loop_shape_separate_keys_fetch_separately(monkeypatch: pytest.MonkeyPatch) -> None:
    call_count = 0

    def fake_urlopen(request, timeout: int):
        nonlocal call_count
        call_count += 1
        loop = "INN" if "INN" in request.full_url else "OMN"
        xml = f"<RecordSet><Record><LoopID>{loop}</LoopID><OrderNum>1</OrderNum><Latitude>25.0</Latitude><Longitude>-80.0</Longitude></Record></RecordSet>"
        return _FakeResponse(xml)

    monkeypatch.setattr(service, "urlopen", fake_urlopen)
    svc = MiamiMetroMoverService()

    svc.get_loop_shape("INN")
    svc.get_loop_shape("OMN")
    svc.get_loop_shape("INN")  # served from cache

    assert call_count == 2


