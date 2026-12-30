"""AWS Lambda entry point: the daily email job in the cloud.

The schedule (EventBridge Scheduler) calls `handler` a few times every afternoon.
Configuration comes from environment variables set by Terraform (infra/lambda.tf):

    PORSSI_STORAGE=s3, PORSSI_BUCKET=...      where subscribers.json / state.json live
    PORSSI_SMTP_HOST, PORSSI_SMTP_PORT, ...   email settings (see storage.Settings.load)
    PORSSI_SMTP_PASSWORD_PARAM=/porssi/...    name of the SSM parameter holding the
                                              SMTP password (never stored in code or
                                              Terraform state)

You can also invoke it by hand. The event may contain {"force": true} to send even
if today's email already went out or tomorrow's prices are missing.
"""
from __future__ import annotations

import json
import logging
import os

# Lambda's file system is read-only except /tmp. Nothing is written locally in
# S3 mode, but point the data folder there just in case.
os.environ.setdefault("PORSSI_DATA_DIR", "/tmp/porssi-data")

from service import run_scheduled  # noqa: E402
from storage import Settings, SubscriberStore  # noqa: E402

logging.getLogger().setLevel(logging.INFO)
log = logging.getLogger("porssi")


def _load_smtp_password() -> None:
    """Read the SMTP password from SSM Parameter Store once per container."""
    name = os.environ.get("PORSSI_SMTP_PASSWORD_PARAM")
    if not name or os.environ.get("PORSSI_SMTP_PASSWORD"):
        return
    import boto3
    value = boto3.client("ssm").get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"]
    if value == "CHANGE_ME":
        log.warning("SMTP password parameter %s still has its placeholder value.", name)
    os.environ["PORSSI_SMTP_PASSWORD"] = value


def handler(event, context):
    event = event or {}
    _load_smtp_password()
    outcome = run_scheduled(SubscriberStore(), Settings.load(), force=bool(event.get("force")))
    log.info("Outcome: %s", json.dumps(outcome, ensure_ascii=False))
    if outcome["errors"]:
        # Failing the invocation makes the CloudWatch "Errors" metric (and alarm) fire.
        raise RuntimeError(f"{len(outcome['errors'])} email(s) failed: {outcome['errors']}")
    return outcome
