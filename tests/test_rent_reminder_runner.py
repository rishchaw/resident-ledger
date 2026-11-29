"""Test delivery decisions through a synthetic API and SMTP stand-in."""
from contextlib import contextmanager
import json
import smtplib
from unittest.mock import Mock

import httpx
import pytest

from scripts import send_rent_reminders as runner

DAY = "2026-11-27"
REMINDER = {
    "key": "a" * 32 + ":rent_due:" + DAY,
    "kind": "rent_due",
    "unit": "1A",
    "due_date": DAY,
}
MAIL = {"RENT_EMAIL_FROM": "sender@example.com", "RENT_EMAIL_TO": "manager@example.com"}


@pytest.fixture
def relay(monkeypatch):
    calls = []
    server = Mock()
    server.send_message.return_value = {}

    @contextmanager
    def connect(_):
        yield server

    def example_api(request):
        calls.append((request.method, request.url.path, request.content))
        if request.method == "GET":
            return httpx.Response(200, json={"date": DAY, "reminders": [REMINDER]})
        if request.url.path.endswith("/claim"):
            claim = len([path for _, path, _ in calls if path.endswith("/claim")]) == 1
            return httpx.Response(200, json={"claimed": claim, "claim_token": "t" * 43} if claim else {"claimed": False})
        if request.url.path.endswith("/finish"):
            return httpx.Response(200, json={"finished": True})
        raise AssertionError("Unexpected broker request")

    monkeypatch.setattr(runner, "smtp_connection", connect)
    with httpx.Client(base_url="https://app.example.com", transport=httpx.MockTransport(example_api)) as api:
        yield api, server, calls


def test_matching_claim_and_private_digest(relay):
    api, server, calls = relay
    day, reminders = runner.read_digest(api)
    result = runner.send_digest(api, MAIL, "https://app.example.com", day, reminders)
    assert "accepted" in result
    msg = server.send_message.call_args.args[0]
    assert str(msg["To"]) == "manager@example.com"
    assert msg["Cc"] is None
    assert "Unit 1A" in msg.get_content()
    assert "2026-11-27" in msg.get_content()
    assert REMINDER["key"] not in msg.get_content()
    assert json.loads(calls[-1][2]) == {"date": DAY, "sent": True, "claim_token": "t" * 43}
    assert "already" in runner.send_digest(api, MAIL, "https://app.example.com", day, reminders)
    assert server.send_message.call_count == 1


def test_definite_rejection_allows_retry(relay):
    api, server, calls = relay
    server.send_message.side_effect = smtplib.SMTPDataError(554, b"synthetic error")
    with pytest.raises(runner.ReminderError, match="rejected"):
        runner.send_digest(api, MAIL, "https://app.example.com", DAY, [REMINDER])
    assert json.loads(calls[-1][2])["sent"] is False


def test_ambiguous_delivery_keeps_claim(relay):
    api, server, calls = relay
    server.send_message.side_effect = smtplib.SMTPServerDisconnected("synthetic disconnect")
    with pytest.raises(runner.ReminderError, match="retained"):
        runner.send_digest(api, MAIL, "https://app.example.com", DAY, [REMINDER])
    assert not any(path.endswith("/finish") for _, path, _ in calls)


@pytest.mark.parametrize("value", ["http://example.com", "https://u:p@example.com", "https://example.com/?key=abc"])
def test_app_credentials_only_target_https_or_loopback(value):
    with pytest.raises(runner.ReminderError):
        runner.endpoint(value)
    assert runner.endpoint("http://127.0.0.1:8080/") == "http://127.0.0.1:8080"
