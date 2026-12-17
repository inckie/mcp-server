from __future__ import annotations

from datetime import datetime, timezone, timedelta

from mcp_host.host import MCPHost
from mcp_host.plugin_api import Plugin

_ISO_FORMAT = "%Y-%m-%dT%H:%M:%S"
_FRIENDLY_FORMAT = "%A, %B %d, %Y %H:%M:%S"


class DateTimePlugin(Plugin):
    name = "datetime"
    description = "Date and time utilities: current time, date arithmetic, and difference calculations."
    skill_summary = "Get the current date and time and compute differences between dates."
    skill = """\
- Never guess the current date or time: call `now` (pass `timezone_offset_hours` for a local zone, e.g. 2 for UTC+2).
- Use `diff` for date arithmetic (days or hours between two timestamps) instead of computing by hand.
- Timestamps are ISO 8601 (`2026-01-31T14:00:00`)."""

    def register(self, host: MCPHost) -> None:
        host.register_capability(self.name, "now", self.now)
        host.register_capability(self.name, "diff", self.diff)

    def now(self, timezone_offset_hours: float = 0.0) -> dict[str, object]:
        """Return current UTC date/time, optionally shifted by a UTC offset."""
        tz = timezone(timedelta(hours=timezone_offset_hours))
        dt = datetime.now(tz=tz)
        return {
            "iso": dt.strftime(_ISO_FORMAT),
            "friendly": dt.strftime(_FRIENDLY_FORMAT),
            "utcOffsetHours": timezone_offset_hours,
            "year": dt.year,
            "month": dt.month,
            "day": dt.day,
            "hour": dt.hour,
            "minute": dt.minute,
            "second": dt.second,
            "weekday": dt.strftime("%A"),
        }

    def diff(self, from_date: str, to_date: str) -> dict[str, object]:
        """Calculate the difference between two ISO-8601 dates or datetimes.

        Both arguments accept:
          - Date only:     YYYY-MM-DD
          - Date + time:   YYYY-MM-DDTHH:MM:SS
        """
        from_dt = _parse_flexible(from_date)
        to_dt = _parse_flexible(to_date)
        delta = to_dt - from_dt
        total_seconds = int(delta.total_seconds())
        sign = 1 if total_seconds >= 0 else -1
        abs_seconds = abs(total_seconds)
        return {
            "fromDate": from_dt.strftime(_ISO_FORMAT),
            "toDate": to_dt.strftime(_ISO_FORMAT),
            "days": delta.days,
            "totalSeconds": total_seconds,
            "hours": sign * (abs_seconds // 3600),
            "minutes": sign * ((abs_seconds % 3600) // 60),
            "seconds": sign * (abs_seconds % 60),
            "isPast": total_seconds < 0,
        }


def _parse_flexible(value: str) -> datetime:
    value = value.strip()
    for fmt in (_ISO_FORMAT, "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    raise ValueError(
        f"Cannot parse date/datetime '{value}'. "
        "Expected YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS."
    )


def get_plugin() -> Plugin:
    return DateTimePlugin()

