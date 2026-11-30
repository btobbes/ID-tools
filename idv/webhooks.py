"""Signed webhook delivery."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import threading
import time
from typing import Any

import httpx

from idv.store import iso

log = logging.getLogger("idv.webhooks")
TOLERANCE_SECONDS = 300


def sign(secret: str, body: bytes, timestamp: int | None = None) -> str:
    timestamp = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"t={timestamp},v1={digest.hexdigest()}"


def verify(secret: str, body: bytes, header: str, now: float | None = None) -> bool:
    """What a receiver should do. Shipped so integrators can copy it."""
    parts = dict(item.split("=", 1) for item in header.split(",") if "=" in item)
    try:
        timestamp = int(parts["t"])
    except (KeyError, ValueError):
        return False
    current = time.time() if now is None else now
    if abs(current - timestamp) > TOLERANCE_SECONDS:
        return False
    expected = sign(secret, body, timestamp).split("v1=")[1]
    # Compare bytes: compare_digest raises on non-ASCII str input.
    return hmac.compare_digest(expected.encode(), parts.get("v1", "").encode())


def deliver(url: str, secret: str, event_type: str, session: dict[str, Any],
            on_done=None) -> threading.Thread:
    """POST the event on a background thread, making up to three attempts."""
    payload = {"id": "evt_" + secrets.token_hex(12), "type": event_type,
               "created_at": iso(), "data": {"session": session}}
    body = json.dumps(payload, separators=(",", ":")).encode()

    def run() -> None:
        status: int | str = "not sent"
        for attempt in range(3):
            try:
                response = httpx.post(
                    url, content=body, timeout=10,
                    headers={"Content-Type": "application/json",
                             "IDV-Signature": sign(secret, body)})
                status = response.status_code
                if response.status_code < 300:
                    break
            except httpx.HTTPError as exc:
                status = type(exc).__name__
            if attempt < 2:
                time.sleep(2 ** attempt)
        log.info("webhook %s to %s: %s", event_type, url, status)
        if on_done:
            on_done(status)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread
