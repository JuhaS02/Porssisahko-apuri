"""Glue: fetch prices -> analyse per subscriber -> send. Plus the daily scheduler."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable, List, Optional, Tuple

from analysis import DayAnalysis, analyze_day
from emailer import build_email, send_email
from prices import HELSINKI, PricePoint, fetch_prices, hourly_prices
from storage import Settings, Subscriber, SubscriberStore, load_state, save_state

log = logging.getLogger("porssi")


@dataclass
class PriceSnapshot:
    points: List[PricePoint]
    source: str
    fetched_at: datetime
    today: date

    @property
    def tomorrow(self) -> date:
        return self.today + timedelta(days=1)

    def hourly(self, day: date):
        return hourly_prices(self.points, day)

    @property
    def has_tomorrow(self) -> bool:
        return bool(self.hourly(self.tomorrow))


def get_snapshot(settings: Settings) -> PriceSnapshot:
    points, source = fetch_prices(settings.price_source)
    now = datetime.now(HELSINKI)
    snap = PriceSnapshot(points, source, now, now.date())
    log.info("Fetched %d price points from %s (tomorrow available: %s)",
             len(points), source, "yes" if snap.has_tomorrow else "no")
    return snap


def analyses_for(sub: Subscriber, snap: PriceSnapshot) -> Tuple[DayAnalysis, DayAnalysis]:
    kw = dict(cheap_hours=sub.cheap_hours, expensive_hours=sub.expensive_hours,
              window_hours=sub.window_hours, low_threshold=sub.low_threshold,
              high_threshold=sub.high_threshold)
    return (analyze_day(snap.today, snap.hourly(snap.today), **kw),
            analyze_day(snap.tomorrow, snap.hourly(snap.tomorrow), **kw))


def render_for(sub: Subscriber, snap: PriceSnapshot):
    today, tomorrow = analyses_for(sub, snap)
    return build_email(sub, today, tomorrow, snap.source)


def send_to(subs: List[Subscriber], settings: Settings, snap: PriceSnapshot) -> Tuple[int, List[str]]:
    """Send to the given subscribers. Returns (sent count, list of error messages)."""
    if not settings.smtp_host or not (settings.from_address or settings.smtp_user):
        raise RuntimeError("SMTP settings are incomplete – fill them in on the Settings tab.")
    sent, errors = 0, []
    for sub in subs:
        try:
            subject, text, html = render_for(sub, snap)
            send_email(settings, sub.email, sub.name, subject, text, html)
            sent += 1
            log.info("Sent to %s <%s>", sub.name, sub.email)
        except Exception as exc:
            errors.append(f"{sub.email}: {exc}")
            log.error("Failed to send to %s: %s", sub.email, exc)
    return sent, errors


def run_daily_job(store: SubscriberStore, settings: Settings, force: bool = False) -> str:
    """Fetch and send to all active subscribers. Used by the scheduler and CLI.

    Returns "sent", "waiting" (tomorrow's prices not out yet, try later) or "nothing".
    """
    store.load()  # pick up hand edits to the file
    subs = store.active()
    if not subs:
        log.info("No active subscribers – nothing to send.")
        return "nothing"
    snap = get_snapshot(settings)
    if not snap.hourly(snap.today):
        raise RuntimeError("No prices for today in the fetched data.")
    wants_tomorrow = any(s.include_tomorrow for s in subs)
    if wants_tomorrow and not snap.has_tomorrow and not force:
        if datetime.now(HELSINKI).strftime("%H:%M") < settings.retry_until:
            log.info("Tomorrow's prices not published yet – will retry.")
            return "waiting"
        log.warning("Tomorrow's prices still missing after %s – sending anyway.", settings.retry_until)
    sent, errors = send_to(subs, settings, snap)
    log.info("Daily send finished: %d sent, %d failed.", sent, len(errors))
    return "sent"


def run_scheduled(store: SubscriberStore, settings: Settings, force: bool = False,
                  now: Optional[datetime] = None) -> dict:
    """One scheduled attempt, safe to call many times a day (idempotent).

    Used by the cloud function, which is triggered several times each afternoon:
      - if today's email has already gone out, do nothing ("already_sent")
      - if tomorrow's prices aren't published yet, do nothing ("waiting")
      - otherwise send, remember today's date, and report any failures.
    The date is saved *before* failures are reported, so a retry never sends
    the same email twice.
    """
    now = now or datetime.now(HELSINKI)
    today = now.date().isoformat()
    state = load_state()
    if state.get("last_sent_date") == today and not force:
        log.info("Already sent today (%s) – nothing to do.", today)
        return {"result": "already_sent", "sent": 0, "errors": []}

    store.load()
    subs = store.active()
    if not subs:
        log.info("No active subscribers – nothing to send.")
        return {"result": "nothing", "sent": 0, "errors": []}

    snap = get_snapshot(settings)
    if not snap.hourly(snap.today):
        raise RuntimeError("No prices for today in the fetched data.")
    if (any(s.include_tomorrow for s in subs) and not snap.has_tomorrow and not force
            and now.strftime("%H:%M") < settings.retry_until):
        log.info("Tomorrow's prices not published yet – waiting for the next run.")
        return {"result": "waiting", "sent": 0, "errors": []}

    sent, errors = send_to(subs, settings, snap)
    state["last_sent_date"] = today
    save_state(state)
    log.info("Scheduled send finished: %d sent, %d failed.", sent, len(errors))
    return {"result": "sent", "sent": sent, "errors": errors}


class DailyScheduler(threading.Thread):
    """Runs the daily job at settings.send_time while the app is open."""

    RETRY_MINUTES = 15

    def __init__(self, store: SubscriberStore, settings_provider: Callable[[], Settings],
                 on_status: Optional[Callable[[str], None]] = None):
        super().__init__(daemon=True, name="DailyScheduler")
        self.store = store
        self.settings_provider = settings_provider
        self.on_status = on_status or (lambda s: None)
        self._stop_event = threading.Event()
        self._next_retry: Optional[datetime] = None
        self._lock = threading.Lock()

    def stop(self):
        self._stop_event.set()

    def status_text(self) -> str:
        s = self.settings_provider()
        last = load_state().get("last_sent_date", "never")
        if not s.auto_send:
            return f"Auto-send OFF · last sent: {last}"
        extra = f" · retrying at {self._next_retry:%H:%M}" if self._next_retry else ""
        return f"Auto-send daily at {s.send_time} · last sent: {last}{extra}"

    def run(self):
        while not self._stop_event.wait(30):
            try:
                self._tick()
            except Exception as exc:
                log.exception("Scheduler error: %s", exc)
                self._next_retry = datetime.now(HELSINKI) + timedelta(minutes=self.RETRY_MINUTES)
            self.on_status(self.status_text())

    def _tick(self):
        settings = self.settings_provider()
        if not settings.auto_send:
            return
        now = datetime.now(HELSINKI)
        today = now.date().isoformat()
        if load_state().get("last_sent_date") == today:
            self._next_retry = None
            return
        if now.strftime("%H:%M") < settings.send_time:
            return
        if self._next_retry and now < self._next_retry:
            return
        with self._lock:
            result = run_daily_job(self.store, settings)
        if result == "waiting":
            self._next_retry = now + timedelta(minutes=self.RETRY_MINUTES)
        else:
            self._next_retry = None
            state = load_state()
            state["last_sent_date"] = today
            save_state(state)
