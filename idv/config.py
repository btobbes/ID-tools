"""Runtime settings, read once from the environment.

Secrets that are not supplied are generated on first start and kept in
``<data dir>/secrets.json`` so restarts do not invalidate keys.
"""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

CONSENT_TEXT_VERSION = "2026-11"
# Shown before any capture. The wording follows what Illinois BIPA section
# 15(b) asks for: say what is collected, why, and for how long, and get a
# written release. Have counsel review it before production use.
CONSENT_TEXT = (
    "To verify your identity we will take photos of your ID and of your face. "
    "We will scan your face from those photos (biometric data) and compare the "
    "two, and we will read the information printed and encoded on your ID. "
    "We use this only to verify your identity and prevent fraud on behalf of "
    "the business that sent you here. Your photos and biometric data are "
    "deleted within {retention_days} days of this verification unless the law "
    "requires us to keep them longer. By selecting I agree you consent to this "
    "collection, use and storage."
)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    base_url: str
    api_key: str
    admin_password: str
    webhook_secret: str
    webhook_url: str | None = None
    session_ttl_hours: int = 24
    max_attempts: int = 4
    retention_days: int = 30
    minimum_age: int | None = None
    # OpenCV's published SFace operating point is cosine 0.363. Scores between
    # the two thresholds go to a human.
    face_match_threshold: float = 0.363
    face_review_threshold: float = 0.25
    liveness_fail_action: str = "review"  # or "decline"
    demo_enabled: bool = True
    secure_cookies: bool = False
    generated: tuple[str, ...] = field(default_factory=tuple)

    @property
    def consent_text(self) -> str:
        return CONSENT_TEXT.format(retention_days=self.retention_days)

    def thresholds(self) -> dict[str, object]:
        return {
            "face_match_threshold": self.face_match_threshold,
            "face_review_threshold": self.face_review_threshold,
            "minimum_age": self.minimum_age,
            "max_attempts": self.max_attempts,
            "retention_days": self.retention_days,
            "session_ttl_hours": self.session_ttl_hours,
            "liveness_fail_action": self.liveness_fail_action,
        }


def _env_int(name: str, default: int | None) -> int | None:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    return float(raw) if raw else default


def load_settings(data_dir: str | Path | None = None) -> Settings:
    root = Path(data_dir or os.environ.get("IDV_DATA_DIR", "idv_data")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    secrets_path = root / "secrets.json"
    stored: dict[str, str] = {}
    if secrets_path.is_file():
        stored = json.loads(secrets_path.read_text())
    generated: list[str] = []

    def secret(env: str, key: str, prefix: str) -> str:
        value = os.environ.get(env, "").strip() or stored.get(key, "")
        if not value:
            value = prefix + secrets.token_urlsafe(24)
            stored[key] = value
            generated.append(key)
        return value

    api_key = secret("IDV_API_KEY", "api_key", "sk_test_")
    admin_password = secret("IDV_ADMIN_PASSWORD", "admin_password", "")
    webhook_secret = secret("IDV_WEBHOOK_SECRET", "webhook_secret", "whsec_")
    if generated:
        secrets_path.write_text(json.dumps(stored, indent=2))
        secrets_path.chmod(0o600)

    base_url = os.environ.get("IDV_BASE_URL", "http://localhost:8000").rstrip("/")
    return Settings(
        data_dir=root,
        base_url=base_url,
        api_key=api_key,
        admin_password=admin_password,
        webhook_secret=webhook_secret,
        webhook_url=os.environ.get("IDV_WEBHOOK_URL") or None,
        session_ttl_hours=_env_int("IDV_SESSION_TTL_HOURS", 24) or 24,
        max_attempts=_env_int("IDV_MAX_ATTEMPTS", 4) or 4,
        retention_days=_env_int("IDV_RETENTION_DAYS", 30) or 30,
        minimum_age=_env_int("IDV_MINIMUM_AGE", None),
        face_match_threshold=_env_float("IDV_FACE_MATCH_THRESHOLD", 0.363),
        face_review_threshold=_env_float("IDV_FACE_REVIEW_THRESHOLD", 0.25),
        liveness_fail_action=os.environ.get("IDV_LIVENESS_FAIL_ACTION", "review"),
        demo_enabled=os.environ.get("IDV_DEMO", "1") not in {"0", "false", ""},
        secure_cookies=base_url.startswith("https://"),
        generated=tuple(generated),
    )
