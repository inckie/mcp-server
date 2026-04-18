from __future__ import annotations

from email.message import Message
from urllib.error import HTTPError

import pytest

from mcp_host.plugins.miami_metromover import service
from mcp_host.plugins.miami_metromover.service import MiamiMetroMoverService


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

    xml = MiamiMetroMoverService()._fetch_xml("http://example.com/feed")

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

    xml = MiamiMetroMoverService()._fetch_xml("http://example.com/feed")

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
        MiamiMetroMoverService()._fetch_xml("http://example.com/feed")

