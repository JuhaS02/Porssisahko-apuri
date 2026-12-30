"""Turns hourly prices into consumption advice."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple

CHEAP, NORMAL, EXPENSIVE = "cheap", "normal", "expensive"
FLAT_SPREAD = 1.0  # c/kWh: if max-min is below this, timing barely matters


@dataclass
class Window:
    start: datetime
    hours: int
    avg: float

    @property
    def end_hour(self) -> int:
        return (self.start.hour + self.hours) % 24


@dataclass
class DayAnalysis:
    day: date
    hours: List[Tuple[datetime, float]]          # (local hour start, c/kWh)
    rating: Dict[datetime, str] = field(default_factory=dict)
    avg: float = 0.0
    min: float = 0.0
    max: float = 0.0
    cheapest: List[Tuple[datetime, float]] = field(default_factory=list)
    priciest: List[Tuple[datetime, float]] = field(default_factory=list)
    best_window: Optional[Window] = None
    worst_window: Optional[Window] = None
    negative_hours: List[datetime] = field(default_factory=list)

    @property
    def available(self) -> bool:
        return bool(self.hours)

    @property
    def flat(self) -> bool:
        return self.available and (self.max - self.min) < FLAT_SPREAD

    @property
    def savings_vs_worst(self) -> float:
        """c/kWh difference between best and worst window (how much timing matters)."""
        if self.best_window and self.worst_window:
            return self.worst_window.avg - self.best_window.avg
        return 0.0


def analyze_day(day: date, hours: List[Tuple[datetime, float]], cheap_hours: int = 4,
                expensive_hours: int = 4, window_hours: int = 3,
                low_threshold: Optional[float] = None,
                high_threshold: Optional[float] = None) -> DayAnalysis:
    a = DayAnalysis(day=day, hours=list(hours))
    if not hours:
        return a

    prices = [p for _, p in hours]
    a.avg = sum(prices) / len(prices)
    a.min, a.max = min(prices), max(prices)

    by_price = sorted(hours, key=lambda hp: hp[1])
    a.cheapest = sorted(by_price[:cheap_hours])
    a.priciest = sorted(by_price[-expensive_hours:])
    cheap_set = {h for h, _ in a.cheapest}
    pricey_set = {h for h, _ in a.priciest}

    for h, p in hours:
        if low_threshold is not None and p <= low_threshold:
            r = CHEAP
        elif high_threshold is not None and p >= high_threshold:
            r = EXPENSIVE
        elif a.flat:
            r = NORMAL
        elif h in cheap_set:
            r = CHEAP
        elif h in pricey_set:
            r = EXPENSIVE
        else:
            r = NORMAL
        a.rating[h] = r

    a.negative_hours = [h for h, p in hours if p < 0]

    w = max(1, min(window_hours, len(hours)))
    windows = [
        Window(hours[i][0], w, sum(p for _, p in hours[i:i + w]) / w)
        for i in range(len(hours) - w + 1)
    ]
    a.best_window = min(windows, key=lambda x: x.avg)
    a.worst_window = max(windows, key=lambda x: x.avg)
    return a


def group_ranges(hour_starts: List[datetime]) -> List[Tuple[int, int]]:
    """[02,03,04,13] -> [(2,5),(13,14)] as (start hour, end hour)."""
    ranges: List[Tuple[int, int]] = []
    for h in sorted(hour_starts):
        if ranges and ranges[-1][1] == h.hour:
            ranges[-1] = (ranges[-1][0], (h.hour + 1) % 24 or 24)
        else:
            ranges.append((h.hour, (h.hour + 1) % 24 or 24))
    return ranges


def format_ranges(hour_starts: List[datetime]) -> str:
    return ", ".join(f"{s:02d}–{e % 24:02d}" for s, e in group_ranges(hour_starts))
