"""Storage: subscriber list, app settings and send state, all as JSON documents.

Desktop (default): files in the `data/` folder next to the app (override with
the PORSSI_DATA_DIR environment variable):
    data/subscribers.json  - the subscriber list (safe to edit by hand)
    data/settings.json     - SMTP + schedule settings
    data/state.json        - last automatic send date

Cloud: set PORSSI_STORAGE=s3 and PORSSI_BUCKET=<bucket name>. Then
subscribers.json and state.json are read from / written to that S3 bucket
(optionally under PORSSI_S3_PREFIX). Settings come from environment variables
(PORSSI_SMTP_HOST, PORSSI_SMTP_PORT, ... – see Settings.load).
"""
from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import asdict, dataclass, field, fields
from typing import List, Optional

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("PORSSI_DATA_DIR", os.path.join(APP_DIR, "data"))
SUBSCRIBERS_FILE = os.path.join(DATA_DIR, "subscribers.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
STATE_FILE = os.path.join(DATA_DIR, "state.json")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _atomic_write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _read_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default


# --------------------------------------------------------------------------- #
# Document backends: one JSON document, stored either as a file or in S3
# --------------------------------------------------------------------------- #
class FileDoc:
    def __init__(self, path: str):
        self.path = path

    def read(self, default=None):
        return _read_json(self.path, default)

    def write(self, data) -> None:
        _atomic_write_json(self.path, data)

    def __repr__(self):
        return self.path


class S3Doc:
    """A JSON document in an S3 bucket. boto3 is only imported when used, so the
    desktop app doesn't need it installed."""

    def __init__(self, bucket: str, key: str, client=None):
        self.bucket, self.key = bucket, key
        self._client = client

    @property
    def client(self):
        if self._client is None:
            import boto3
            self._client = boto3.client("s3")
        return self._client

    def read(self, default=None):
        try:
            obj = self.client.get_object(Bucket=self.bucket, Key=self.key)
        except self.client.exceptions.NoSuchKey:
            return default
        return json.loads(obj["Body"].read().decode("utf-8"))

    def write(self, data) -> None:
        body = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        self.client.put_object(Bucket=self.bucket, Key=self.key, Body=body,
                               ContentType="application/json")

    def __repr__(self):
        return f"s3://{self.bucket}/{self.key}"


def storage_mode() -> str:
    return os.environ.get("PORSSI_STORAGE", "file").lower()


def default_doc(name: str):
    """The document called `name` (e.g. 'subscribers.json') in the active backend."""
    if storage_mode() == "s3":
        bucket = os.environ.get("PORSSI_BUCKET")
        if not bucket:
            raise RuntimeError("PORSSI_STORAGE=s3 requires PORSSI_BUCKET to be set.")
        return S3Doc(bucket, os.environ.get("PORSSI_S3_PREFIX", "") + name)
    return FileDoc(os.path.join(DATA_DIR, name))


def _from_dict(cls, d: dict):
    """Build a dataclass from a dict, ignoring unknown keys (forward compatible)."""
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in d.items() if k in names})


# --------------------------------------------------------------------------- #
# Subscribers
# --------------------------------------------------------------------------- #
@dataclass
class Subscriber:
    name: str
    email: str
    active: bool = True
    language: str = "fi"             # "fi" or "en"
    cheap_hours: int = 4             # how many cheapest hours to recommend
    expensive_hours: int = 4         # how many priciest hours to warn about
    window_hours: int = 3            # length of best continuous block (e.g. laundry, EV)
    low_threshold: Optional[float] = None   # c/kWh: at/below is always "good"
    high_threshold: Optional[float] = None  # c/kWh: at/above is always "avoid"
    include_tomorrow: bool = True
    notes: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    def validate(self) -> List[str]:
        errors = []
        if not self.name.strip():
            errors.append("Name is required.")
        if not EMAIL_RE.match(self.email.strip()):
            errors.append("Email address looks invalid.")
        if self.language not in ("fi", "en"):
            errors.append("Language must be 'fi' or 'en'.")
        for label, val, lo, hi in (
            ("Cheap hours", self.cheap_hours, 1, 12),
            ("Expensive hours", self.expensive_hours, 1, 12),
            ("Window length", self.window_hours, 1, 8),
        ):
            if not (lo <= int(val) <= hi):
                errors.append(f"{label} must be between {lo} and {hi}.")
        if (self.low_threshold is not None and self.high_threshold is not None
                and self.low_threshold >= self.high_threshold):
            errors.append("Low threshold must be below high threshold.")
        return errors


class SubscriberStore:
    def __init__(self, path: Optional[str] = None, doc=None):
        # `path` keeps the old desktop behaviour; `doc` lets the cloud pass an S3Doc.
        self.doc = doc or (FileDoc(path) if path else default_doc("subscribers.json"))
        self.subscribers: List[Subscriber] = []
        self.load()

    def load(self) -> None:
        raw = self.doc.read(None)
        if raw is None:
            self.subscribers = []
            self.save()  # create an empty list so it's easy to find
            return
        items = raw.get("subscribers", raw) if isinstance(raw, dict) else raw
        self.subscribers = [_from_dict(Subscriber, d) for d in items]

    def save(self) -> None:
        self.doc.write({"subscribers": [asdict(s) for s in self.subscribers]})

    def active(self) -> List[Subscriber]:
        return [s for s in self.subscribers if s.active]

    def get(self, sub_id: str) -> Optional[Subscriber]:
        return next((s for s in self.subscribers if s.id == sub_id), None)

    def add(self, sub: Subscriber) -> None:
        if any(s.email.lower() == sub.email.lower() for s in self.subscribers):
            raise ValueError(f"{sub.email} is already subscribed.")
        self.subscribers.append(sub)
        self.save()

    def update(self, sub: Subscriber) -> None:
        for i, s in enumerate(self.subscribers):
            if s.id == sub.id:
                self.subscribers[i] = sub
                self.save()
                return
        raise KeyError(sub.id)

    def remove(self, sub_id: str) -> None:
        self.subscribers = [s for s in self.subscribers if s.id != sub_id]
        self.save()


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
@dataclass
class Settings:
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_security: str = "starttls"   # "starttls", "ssl" or "none"
    smtp_user: str = ""
    smtp_password: str = ""           # PORSSI_SMTP_PASSWORD env var overrides
    from_address: str = ""
    from_name: str = "Pörssisähkö-apuri"
    auto_send: bool = True
    send_time: str = "15:00"          # local time; tomorrow's prices are out ~14:15
    retry_until: str = "18:00"        # keep waiting for tomorrow's prices until this
    price_source: str = "auto"

    @property
    def password(self) -> str:
        return os.environ.get("PORSSI_SMTP_PASSWORD") or self.smtp_password

    @classmethod
    def load(cls) -> "Settings":
        """settings.json (if present), then environment variables on top.

        Every field can be overridden with PORSSI_<FIELD NAME IN CAPITALS>, e.g.
        PORSSI_SMTP_HOST, PORSSI_SMTP_PORT, PORSSI_AUTO_SEND, PORSSI_SEND_TIME.
        This is how the container and the cloud function are configured.
        """
        s = _from_dict(cls, _read_json(SETTINGS_FILE, {}))
        for f in fields(cls):
            raw = os.environ.get("PORSSI_" + f.name.upper())
            if raw is None:
                continue
            current = getattr(s, f.name)
            if isinstance(current, bool):
                value = raw.strip().lower() in ("1", "true", "yes", "on")
            elif isinstance(current, int):
                value = int(raw)
            else:
                value = raw
            setattr(s, f.name, value)
        return s

    def save(self) -> None:
        _atomic_write_json(SETTINGS_FILE, asdict(self))


def load_state() -> dict:
    return default_doc("state.json").read({})


def save_state(state: dict) -> None:
    default_doc("state.json").write(state)
