from __future__ import annotations

from datetime import datetime

import pytest

from mcp_host.host import MCPHost
from mcp_host.plugins.datetime_plugin import DateTimePlugin, get_plugin


def _build_host() -> MCPHost:
    host = MCPHost(version="0.1.0")
    host.register_plugin(get_plugin())
    return host


def test_now_returns_expected_fields() -> None:
    result = _build_host().invoke("datetime", "now")

    assert "iso" in result
    assert "friendly" in result
    assert "year" in result
    assert "month" in result
    assert "day" in result
    assert "weekday" in result
    assert result["utcOffsetHours"] == 0.0


def test_now_with_utc_offset() -> None:
    result = _build_host().invoke("datetime", "now", timezone_offset_hours=-5.0)

    assert result["utcOffsetHours"] == -5.0


def test_now_iso_is_parseable() -> None:
    result = _build_host().invoke("datetime", "now")
    parsed = datetime.strptime(result["iso"], "%Y-%m-%dT%H:%M:%S")
    assert parsed.year >= 2024


def test_diff_positive() -> None:
    result = _build_host().invoke("datetime", "diff", from_date="2024-01-01", to_date="2024-01-11")

    assert result["days"] == 10
    assert result["totalSeconds"] == 10 * 86400
    assert result["isPast"] is False


def test_diff_negative() -> None:
    result = _build_host().invoke("datetime", "diff", from_date="2024-01-11", to_date="2024-01-01")

    assert result["days"] == -10
    assert result["isPast"] is True


def test_diff_with_datetime_strings() -> None:
    result = _build_host().invoke(
        "datetime",
        "diff",
        from_date="2024-06-01T10:00:00",
        to_date="2024-06-01T12:30:45",
    )

    assert result["days"] == 0
    assert result["hours"] == 2
    assert result["minutes"] == 30
    assert result["seconds"] == 45
    assert result["isPast"] is False


def test_diff_same_date() -> None:
    result = _build_host().invoke("datetime", "diff", from_date="2025-03-15", to_date="2025-03-15")

    assert result["days"] == 0
    assert result["totalSeconds"] == 0


def test_diff_invalid_date_raises() -> None:
    with pytest.raises(ValueError, match="Cannot parse"):
        _build_host().invoke("datetime", "diff", from_date="not-a-date", to_date="2024-01-01")

