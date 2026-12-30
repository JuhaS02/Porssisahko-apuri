"""Price parsing, analysis, email text and the local (file) storage."""
import json
from datetime import date, datetime, timedelta, timezone

from analysis import analyze_day, format_ranges
from conftest import SAMPLE_DAY, make_points
from prices import HELSINKI, hourly_prices, merge_points, parse_porssisahko_net, parse_porssisahkoa_html
from service import PriceSnapshot, render_for
from storage import FileDoc, Settings, Subscriber, SubscriberStore

TODAY = date(2026, 10, 9)
TOMORROW = TODAY + timedelta(days=1)


def _table(label, prices):
    rows = "".join(f"<tr><td>{h:02d} - {(h + 1) % 24:02d}</td><td>{str(p).replace('.', ',')} c/kWh</td></tr>"
                   for h, p in enumerate(prices))
    return f"<table><tr><th>Tunti</th><th>Hinta {label}</th></tr>{rows}</table>"


def test_parse_html_table():
    html = _table("tänään", SAMPLE_DAY) + _table("huomenna", SAMPLE_DAY)
    pts = parse_porssisahkoa_html(html, today=TODAY)
    assert len(hourly_prices(pts, TODAY)) == 24
    assert len(hourly_prices(pts, TOMORROW)) == 24
    assert abs(hourly_prices(pts, TODAY)[5][1] - 1.65) < 1e-9


def test_parse_next_data_quarter_hours():
    start = datetime(2026, 10, 9, tzinfo=HELSINKI)
    quarters = [{"startDate": (start + timedelta(minutes=15 * i)).astimezone(timezone.utc).isoformat(),
                 "price": SAMPLE_DAY[(i // 4) % 24]} for i in range(192)]
    monthly = [{"date": f"2026-0{m}-01T00:00:00Z", "avgPrice": 5.0} for m in range(1, 9)]
    nd = {"props": {"pageProps": {"prices": quarters, "monthly": monthly}}}
    html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(nd)}</script>'
    pts = parse_porssisahkoa_html(html, today=TODAY)
    assert len(pts) == 192
    assert len(hourly_prices(pts, TODAY)) == 24


def test_fallback_api_and_merge():
    s = datetime(2026, 10, 10, tzinfo=HELSINKI).astimezone(timezone.utc)
    api = {"prices": [{"price": 1.0, "startDate": (s + timedelta(minutes=15 * i)).isoformat()} for i in range(96)]}
    merged = merge_points(make_points(TODAY, 1), parse_porssisahko_net(api))
    assert len(hourly_prices(merged, TOMORROW)) == 24


def test_dst_day_has_25_hours():
    s = datetime(2026, 10, 25, tzinfo=HELSINKI).astimezone(timezone.utc)
    pts = parse_porssisahko_net({"prices": [{"price": 1.0, "startDate": (s + timedelta(minutes=15 * i)).isoformat()}
                                            for i in range(100)]})
    assert len(hourly_prices(pts, date(2026, 10, 25))) == 25


def test_analysis():
    a = analyze_day(TODAY, hourly_prices(make_points(TODAY, 1), TODAY), cheap_hours=4, expensive_hours=4)
    assert format_ranges([h for h, r in a.rating.items() if r == "cheap"]) == "03–07"
    assert a.best_window.start.hour == 4


def test_email_texts():
    snap = PriceSnapshot(make_points(TODAY), "test", datetime.now(HELSINKI), TODAY)
    subject, text, html = render_for(Subscriber(name="Juha", email="j@example.test"), snap)
    assert "halvin" in subject and "Keskitä kulutus: 03–07" in text and "<table" in html
    subject_en, text_en, _ = render_for(Subscriber(name="Anna", email="a@example.test", language="en"), snap)
    assert "cheapest" in subject_en and "Focus consumption on" in text_en
    _, text_missing, _ = render_for(Subscriber(name="J", email="j@example.test"),
                                    PriceSnapshot(make_points(TODAY, 1), "t", datetime.now(HELSINKI), TODAY))
    assert "eivät olleet vielä" in text_missing


def test_file_store_roundtrip(tmp_path):
    path = str(tmp_path / "subs.json")
    store = SubscriberStore(path=path)
    store.add(Subscriber(name="A", email="a@example.test"))
    try:
        store.add(Subscriber(name="Dup", email="A@EXAMPLE.TEST"))
        raise AssertionError("duplicate not caught")
    except ValueError:
        pass
    assert [s.email for s in SubscriberStore(doc=FileDoc(path)).subscribers] == ["a@example.test"]
    assert Subscriber(name="", email="bad").validate()


def test_settings_env_overrides(monkeypatch):
    monkeypatch.setenv("PORSSI_SMTP_HOST", "mailpit")
    monkeypatch.setenv("PORSSI_SMTP_PORT", "1025")
    monkeypatch.setenv("PORSSI_AUTO_SEND", "false")
    s = Settings.load()
    assert (s.smtp_host, s.smtp_port, s.auto_send) == ("mailpit", 1025, False)
