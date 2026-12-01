import hashlib
import hmac
import json

import pytest

from idv import webhooks
from idv.webhooks import TOLERANCE_SECONDS, sign, verify

SECRET = "whsec_test"
BODY = b'{"id":"evt_1","type":"session.completed"}'
T = 1_800_000_000


def test_sign_format_matches_contract():
    header = sign(SECRET, BODY, T)
    expected = hmac.new(SECRET.encode(), f"{T}.".encode() + BODY, hashlib.sha256).hexdigest()
    assert header == f"t={T},v1={expected}"


def test_round_trip():
    assert verify(SECRET, BODY, sign(SECRET, BODY, T), now=T + 1) is True


def test_round_trip_with_current_time():
    assert verify(SECRET, BODY, sign(SECRET, BODY)) is True


def test_tampered_body_is_rejected():
    header = sign(SECRET, BODY, T)
    assert verify(SECRET, BODY.replace(b"completed", b"reviewed"), header, now=T) is False


def test_wrong_secret_is_rejected():
    assert verify("whsec_other", BODY, sign(SECRET, BODY, T), now=T) is False


def test_tampered_timestamp_is_rejected():
    header = sign(SECRET, BODY, T).replace(f"t={T}", f"t={T + 10}")
    assert verify(SECRET, BODY, header, now=T) is False


def test_timestamp_tolerance_is_five_minutes_both_ways():
    header = sign(SECRET, BODY, T)
    assert verify(SECRET, BODY, header, now=T + TOLERANCE_SECONDS) is True
    assert verify(SECRET, BODY, header, now=T + TOLERANCE_SECONDS + 1) is False
    assert verify(SECRET, BODY, header, now=T - TOLERANCE_SECONDS - 1) is False


@pytest.mark.parametrize("header", [
    "", "garbage", "v1=abc", "t=,v1=abc", "t=notanumber,v1=abc", f"t={T}",
    f"t={T},v1=", f"t={T},v1=00",
])
def test_malformed_headers_are_rejected(header):
    assert verify(SECRET, BODY, header, now=T) is False


def test_non_ascii_signature_is_rejected_not_raised():
    assert verify(SECRET, BODY, f"t={T},v1=é", now=T) is False


def test_deliver_posts_signed_contract_body(monkeypatch):
    sent = []

    class Response:
        status_code = 200

    def fake_post(url, content, timeout, headers):
        sent.append((url, content, headers))
        return Response()

    monkeypatch.setattr(webhooks.httpx, "post", fake_post)
    monkeypatch.setattr(webhooks.time, "sleep", lambda _s: None)
    done = []
    thread = webhooks.deliver("https://hooks.example/idv", SECRET, "session.completed",
                              {"id": "vs_1", "status": "completed"}, on_done=done.append)
    thread.join(5)

    assert done == [200]
    [(url, body, headers)] = sent
    assert url == "https://hooks.example/idv"
    assert headers["Content-Type"] == "application/json"
    assert verify(SECRET, body, headers["IDV-Signature"]) is True
    event = json.loads(body)
    assert set(event) == {"id", "type", "created_at", "data"}
    assert event["id"].startswith("evt_") and event["type"] == "session.completed"
    assert event["data"] == {"session": {"id": "vs_1", "status": "completed"}}


def test_deliver_retries_failures_then_reports_status(monkeypatch):
    calls = []

    class Response:
        status_code = 503

    monkeypatch.setattr(webhooks.httpx, "post",
                        lambda url, content, timeout, headers: calls.append(1) or Response())
    monkeypatch.setattr(webhooks.time, "sleep", lambda _s: None)
    done = []
    webhooks.deliver("https://hooks.example/idv", SECRET, "session.reviewed", {},
                     on_done=done.append).join(5)
    assert done == [503]
    assert len(calls) >= 3
