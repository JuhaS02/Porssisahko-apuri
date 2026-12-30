"""Europe/Helsinki time zone that works even without a time zone database.

Windows has no built-in IANA time zone data, so `ZoneInfo("Europe/Helsinki")`
fails unless the `tzdata` package is installed. We use ZoneInfo when it is
available and otherwise fall back to a built-in implementation of Finnish time:
EET (UTC+2) in winter, EEST (UTC+3) in summer, with the EU rule (summer time
from the last Sunday of March 01:00 UTC to the last Sunday of October 01:00 UTC).
"""
from __future__ import annotations

from datetime import datetime, timedelta, tzinfo

_WINTER = timedelta(hours=2)
_SUMMER = timedelta(hours=3)


def _last_sunday_utc(year: int, month: int) -> datetime:
    """Naive UTC datetime for 01:00 on the last Sunday of the month."""
    d = datetime(year, month + 1, 1) - timedelta(days=1)  # month is 3 or 10
    d -= timedelta(days=(d.weekday() + 1) % 7)
    return d.replace(hour=1)


class _FinnishTime(tzinfo):
    def _bounds(self, year: int):
        return _last_sunday_utc(year, 3), _last_sunday_utc(year, 10)

    def utcoffset(self, dt):
        if dt is None:
            return _WINTER
        local = dt.replace(tzinfo=None)
        start, end = self._bounds(local.year)
        start_local = start + _WINTER          # 03:00 local, clocks jump to 04:00
        end_local = end + _SUMMER              # 04:00 local, clocks go back to 03:00
        if start_local <= local < end_local - timedelta(hours=1):
            return _SUMMER
        if end_local - timedelta(hours=1) <= local < end_local:  # repeated hour 03–04
            return _WINTER if dt.fold else _SUMMER
        return _WINTER

    def dst(self, dt):
        return self.utcoffset(dt) - _WINTER

    def tzname(self, dt):
        return "EEST" if self.dst(dt) else "EET"

    def fromutc(self, dt):
        utc = dt.replace(tzinfo=None)
        start, end = self._bounds(utc.year)
        offset = _SUMMER if start <= utc < end else _WINTER
        fold = 1 if end <= utc < end + timedelta(hours=1) else 0
        return (utc + offset).replace(tzinfo=self, fold=fold)

    def __repr__(self):
        return "Europe/Helsinki (built-in)"


def get_helsinki() -> tzinfo:
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Europe/Helsinki")
    except Exception:  # ImportError or ZoneInfoNotFoundError (no tzdata)
        return _FinnishTime()


HELSINKI = get_helsinki()
