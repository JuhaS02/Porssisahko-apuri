"""Fetching and parsing spot electricity prices.

Primary source: https://www.porssisahkoa.fi (a Next.js site). The page embeds its
data in a <script id="__NEXT_DATA__"> JSON blob, and also renders an hourly HTML
table. We try the JSON first, then the table.

Fallback source: https://api.porssisahko.net/v2/latest-prices.json (free public
API, 15-minute prices in c/kWh incl. VAT). Used if porssisahkoa.fi changes its
markup or is unreachable, or to fill in tomorrow's prices if they're missing.

All prices are returned in c/kWh including VAT, as both sources publish them.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Iterable, List, Optional, Tuple

import requests

from helsinki_tz import HELSINKI

log = logging.getLogger(__name__)

PORSSISAHKOA_URL = "https://www.porssisahkoa.fi/"
PORSSISAHKO_NET_URL = "https://api.porssisahko.net/v2/latest-prices.json"
HEADERS = {
    "User-Agent": "PorssisahkoApuri/1.0 (desktop app; personal use)",
    "Accept-Language": "fi,en;q=0.8",
}

SOURCES = ("auto", "porssisahkoa.fi", "porssisahko.net")


@dataclass(frozen=True)
class PricePoint:
    start: datetime  # timezone-aware
    end: datetime
    price: float  # c/kWh incl. VAT


class PriceFetchError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def fetch_prices(source: str = "auto", timeout: float = 20) -> Tuple[List[PricePoint], str]:
    """Return (price points sorted by start, description of source used)."""
    if source == "porssisahko.net":
        return _fetch_porssisahko_net(timeout), "porssisahko.net"

    try:
        points = _fetch_porssisahkoa(timeout)
        used = "porssisahkoa.fi"
    except Exception as exc:
        if source == "porssisahkoa.fi":
            raise
        log.warning("porssisahkoa.fi failed (%s); using porssisahko.net", exc)
        return _fetch_porssisahko_net(timeout), "porssisahko.net (fallback)"

    if source == "auto":
        tomorrow = datetime.now(HELSINKI).date() + timedelta(days=1)
        if not points_for_day(points, tomorrow):
            try:
                extra = _fetch_porssisahko_net(timeout)
                if points_for_day(extra, tomorrow):
                    points = merge_points(points, extra)
                    used += " + porssisahko.net (tomorrow)"
            except Exception as exc:  # fallback is best-effort
                log.info("Fallback for tomorrow failed: %s", exc)
    return points, used


def points_for_day(points: Iterable[PricePoint], day: date) -> List[PricePoint]:
    return [p for p in points if p.start.astimezone(HELSINKI).date() == day]


def hourly_prices(points: Iterable[PricePoint], day: date) -> List[Tuple[datetime, float]]:
    """Average the (15-min or hourly) points of a local day into hourly prices.

    Returns a list of (local hour start, c/kWh) sorted in time order. Handles
    DST days (23 or 25 hours) because buckets are keyed by the UTC hour.
    """
    buckets: dict = {}
    for p in points_for_day(points, day):
        utc_hour = p.start.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
        buckets.setdefault(utc_hour, []).append(p.price)
    return [
        (k.astimezone(HELSINKI), sum(v) / len(v))
        for k, v in sorted(buckets.items())
    ]


def merge_points(primary: List[PricePoint], secondary: List[PricePoint]) -> List[PricePoint]:
    """Union of two point lists; for a day present in primary, primary wins."""
    primary_days = {p.start.astimezone(HELSINKI).date() for p in primary}
    merged = list(primary) + [
        p for p in secondary if p.start.astimezone(HELSINKI).date() not in primary_days
    ]
    return sorted(merged, key=lambda p: p.start)


# --------------------------------------------------------------------------- #
# porssisahkoa.fi
# --------------------------------------------------------------------------- #
def _fetch_porssisahkoa(timeout: float) -> List[PricePoint]:
    resp = requests.get(PORSSISAHKOA_URL, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    return parse_porssisahkoa_html(resp.text)


def parse_porssisahkoa_html(html: str, today: Optional[date] = None) -> List[PricePoint]:
    points = []
    try:
        points = _parse_next_data(html)
    except Exception as exc:
        log.debug("__NEXT_DATA__ parse failed: %s", exc)
    if points:
        return points
    points = _parse_html_tables(html, today)
    if not points:
        raise PriceFetchError("Could not find price data on porssisahkoa.fi page")
    return points


def _parse_next_data(html: str) -> List[PricePoint]:
    m = re.search(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return []
    data = json.loads(m.group(1))
    found: dict = {}
    for lst in _iter_lists(data):
        pts = _points_from_list(lst)
        if not pts:
            continue
        # Keep only intraday series (15 min or 1 h steps), not daily/monthly averages.
        starts = sorted(p.start for p in pts)
        steps = [(b - a).total_seconds() / 60 for a, b in zip(starts, starts[1:])]
        if not steps or median(steps) > 60:
            continue
        step = median(steps)
        for p in pts:
            prev = found.get(p.start)
            # Prefer finer-grained data when the same start appears twice.
            if prev is None or step < prev[1]:
                found[p.start] = (p, step)
    return sorted((v[0] for v in found.values()), key=lambda p: p.start)


def _iter_lists(obj):
    if isinstance(obj, list):
        if obj and all(isinstance(x, dict) for x in obj):
            yield obj
        for x in obj:
            yield from _iter_lists(x)
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _iter_lists(v)


_TIME_HINTS = ("start", "date", "time", "timestamp", "ts", "from", "aika", "alku")
_PRICE_HINTS = ("price", "hinta", "value", "avg", "p")


def _points_from_list(lst: list) -> List[PricePoint]:
    if len(lst) < 4:
        return []
    keys = set(lst[0].keys())
    for item in lst[1:]:
        keys &= set(item.keys())

    def parses_as_time(k):
        return all(_to_datetime(item[k], k) is not None for item in lst)

    time_keys = [k for k in keys if any(h in k.lower() for h in _TIME_HINTS) and parses_as_time(k)]
    if not time_keys:
        return []
    start_key = next((k for k in time_keys if "start" in k.lower() or "from" in k.lower()), time_keys[0])
    end_key = next((k for k in time_keys if "end" in k.lower() or k.lower() == "to"), None)

    numeric = [k for k in keys if k not in time_keys and all(_to_float(item[k]) is not None for item in lst)]
    price_key = None
    for hint in _PRICE_HINTS:
        price_key = next((k for k in numeric if hint in k.lower()), None)
        if price_key:
            break
    if not price_key:
        return []
    factor = 0.1 if "mwh" in price_key.lower() else 1.0  # €/MWh -> c/kWh

    pts = []
    starts = [_to_datetime(item[start_key], start_key) for item in lst]
    for i, item in enumerate(lst):
        start = starts[i]
        if end_key:
            end = _to_datetime(item[end_key], end_key)
        elif i + 1 < len(starts) and starts[i + 1] > start:
            end = starts[i + 1]
        else:
            end = start + timedelta(minutes=15)
        pts.append(PricePoint(start, end, _to_float(item[price_key]) * factor))
    return pts


def _to_float(v) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v.replace(",", ".").strip())
        except ValueError:
            return None
    return None


def _to_datetime(v, key: str = "") -> Optional[datetime]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        if v > 1e12:  # epoch ms
            return datetime.fromtimestamp(v / 1000, tz=timezone.utc)
        if v > 1e9:  # epoch s
            return datetime.fromtimestamp(v, tz=timezone.utc)
        return None
    if isinstance(v, str) and re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", v):
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=HELSINKI)
    return None


_ROW_RE = re.compile(r"(\d{1,2})\s*[-–]\s*(\d{1,2})\s+(-?\d+(?:[.,]\d+)?)\s*c/kWh")
_SECTIONS = (("eilen", -1), ("tänään", 0), ("huomenna", 1))


def _parse_html_tables(html: str, today: Optional[date] = None) -> List[PricePoint]:
    """Parse the visible 'Tunti | Hinta tänään/huomenna' tables."""
    today = today or datetime.now(HELSINKI).date()
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"&nbsp;|\s+", " ", text)

    # Locate table headers like "Hinta tänään" / "Hinta huomenna".
    marks = []
    for word, offset in _SECTIONS:
        for m in re.finditer(r"Hinta\s+" + word, text, re.I):
            marks.append((m.start(), offset))
    marks.sort()
    if not marks:
        marks = [(0, 0)]

    points: List[PricePoint] = []
    seen_days = set()
    for idx, (pos, offset) in enumerate(marks):
        end = marks[idx + 1][0] if idx + 1 < len(marks) else len(text)
        day = today + timedelta(days=offset)
        if day in seen_days:
            continue
        rows = _ROW_RE.findall(text[pos:end])
        if len(rows) < 20:
            continue
        seen_days.add(day)
        for h_from, _h_to, price in rows:
            start = datetime(day.year, day.month, day.day, int(h_from), tzinfo=HELSINKI)
            points.append(PricePoint(start, start + timedelta(hours=1), float(price.replace(",", "."))))
    return sorted(points, key=lambda p: p.start)


# --------------------------------------------------------------------------- #
# porssisahko.net fallback
# --------------------------------------------------------------------------- #
def _fetch_porssisahko_net(timeout: float) -> List[PricePoint]:
    resp = requests.get(PORSSISAHKO_NET_URL, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    return parse_porssisahko_net(resp.json())


def parse_porssisahko_net(data: dict) -> List[PricePoint]:
    pts = []
    for item in data.get("prices", []):
        start = _to_datetime(item["startDate"])
        end = _to_datetime(item.get("endDate", "")) or start + timedelta(minutes=15)
        pts.append(PricePoint(start, end, float(item["price"])))
    if not pts:
        raise PriceFetchError("porssisahko.net returned no prices")
    return sorted(pts, key=lambda p: p.start)


def dump_raw_page(path: str, timeout: float = 20) -> None:
    """Save the raw porssisahkoa.fi HTML for debugging the parser."""
    resp = requests.get(PORSSISAHKOA_URL, headers=HEADERS, timeout=timeout)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(resp.text)
