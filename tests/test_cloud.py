"""The cloud path: S3 storage + SSM password + Lambda handler, against a fake
AWS (moto) – runs offline, no account needed."""
import json

import boto3
import pytest
from moto import mock_aws

BUCKET = "porssi-test-bucket"
PARAM = "/porssisahko-apuri/smtp-password"


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-north-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("PORSSI_STORAGE", "s3")
    monkeypatch.setenv("PORSSI_BUCKET", BUCKET)
    monkeypatch.setenv("PORSSI_SMTP_PASSWORD_PARAM", PARAM)
    monkeypatch.setenv("PORSSI_SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("PORSSI_FROM_ADDRESS", "apuri@example.test")
    monkeypatch.delenv("PORSSI_SMTP_PASSWORD", raising=False)
    with mock_aws():
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "eu-north-1"})
        boto3.client("ssm").put_parameter(Name=PARAM, Type="SecureString", Value="app-password")
        yield s3


def _upload_subscribers(s3):
    subs = {"subscribers": [
        {"name": "Juha", "email": "juha@example.test"},
        {"name": "Anna", "email": "anna@example.test", "language": "en"},
        {"name": "Paused", "email": "p@example.test", "active": False},
    ]}
    s3.put_object(Bucket=BUCKET, Key="subscribers.json", Body=json.dumps(subs).encode())


def test_handler_sends_once_per_day(aws, fake_prices, outbox):
    import lambda_handler
    _upload_subscribers(aws)

    first = lambda_handler.handler({}, None)
    assert first == {"result": "sent", "sent": 2, "errors": []}
    assert sorted(to for to, _ in outbox) == ["anna@example.test", "juha@example.test"]

    # The password came from SSM
    import os
    assert os.environ["PORSSI_SMTP_PASSWORD"] == "app-password"

    # The date was written to S3, so the next scheduled run does nothing...
    state = json.loads(aws.get_object(Bucket=BUCKET, Key="state.json")["Body"].read())
    assert "last_sent_date" in state
    assert lambda_handler.handler({}, None)["result"] == "already_sent"
    assert len(outbox) == 2
    # ...unless forced.
    assert lambda_handler.handler({"force": True}, None)["sent"] == 2


def test_waits_for_tomorrows_prices(aws, fake_prices, outbox, monkeypatch):
    import lambda_handler
    _upload_subscribers(aws)
    fake_prices(with_tomorrow=False)
    monkeypatch.setenv("PORSSI_RETRY_UNTIL", "23:59")
    assert lambda_handler.handler({}, None)["result"] == "waiting"
    assert outbox == []


def test_empty_bucket_is_not_an_error(aws, fake_prices, outbox):
    import lambda_handler
    assert lambda_handler.handler({}, None)["result"] == "nothing"


def test_failed_email_fails_the_invocation(aws, fake_prices, monkeypatch):
    import lambda_handler
    import service
    _upload_subscribers(aws)

    def boom(*a, **k):
        raise OSError("SMTP down")
    monkeypatch.setattr(service, "send_email", boom)
    with pytest.raises(RuntimeError, match="failed"):
        lambda_handler.handler({}, None)
    # ...but the day is still marked as handled, so a retry won't double-send.
    assert lambda_handler.handler({}, None)["result"] == "already_sent"
