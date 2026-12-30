import os
import sys
import tempfile
from datetime import date, datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("PORSSI_DATA_DIR", tempfile.mkdtemp(prefix="porssi-test-"))

from prices import HELSINKI, PricePoint  # noqa: E402

# Real prices from porssisahkoa.fi on 9.10.2026 (c/kWh)
SAMPLE_DAY = [3.41, 3.05, 2.48, 1.94, 1.69, 1.65, 1.88, 2.22, 2.79, 3.15, 3.07, 2.73,
              2.31, 2.29, 2.27, 2.38, 2.86, 3.28, 3.28, 3.14, 2.65, 2.49, 2.51, 2.59]


def make_points(first_day: date, days: int = 2):
    pts = []
    for d in range(days):
        day = first_day + timedelta(days=d)
        for h, p in enumerate(SAMPLE_DAY):
            start = datetime(day.year, day.month, day.day, h, tzinfo=HELSINKI)
            pts.append(PricePoint(start, start + timedelta(hours=1), p * (1 - 0.2 * d)))
    return pts


@pytest.fixture
def fake_prices(monkeypatch):
    """Replace the network fetch with sample prices for today (+ tomorrow)."""
    import service

    def install(with_tomorrow=True):
        today = datetime.now(HELSINKI).date()
        pts = make_points(today, 2 if with_tomorrow else 1)
        monkeypatch.setattr(service, "fetch_prices", lambda source="auto": (pts, "test-data"))
    install()
    return install


@pytest.fixture
def outbox(monkeypatch):
    """Capture emails instead of sending them."""
    import service
    sent = []
    monkeypatch.setattr(service, "send_email",
                        lambda settings, to, name, subject, text, html: sent.append((to, subject)))
    return sent
