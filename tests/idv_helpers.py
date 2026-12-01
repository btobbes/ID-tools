"""Shared builders and fakes for the idv test files.

Nothing here touches the network or a file outside the test's tmp_path. Face
detection and embedding are replaced by fakes keyed on a marker pixel that the
image builders write, so the face models are never needed.
"""

from __future__ import annotations

import io
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
from PIL import Image

from aamva_pdf417.aamva import build_payload
from idv import face as facelib

# A clean California (IIN 636014) version 10 DL. DDJ is DOB + 21 years.
CA_ELEMENTS: list[tuple[str, str]] = [
    ("DCA", "C"), ("DCB", "NONE"), ("DCD", "NONE"),
    ("DBA", "08292031"), ("DCS", "DOE"), ("DAC", "JANE"), ("DAD", "QUINN"),
    ("DBD", "06202021"), ("DBB", "08291990"), ("DBC", "2"), ("DAY", "BRO"),
    ("DAU", "066 IN"), ("DAG", "123 MAIN ST"), ("DAI", "SACRAMENTO"),
    ("DAJ", "CA"), ("DAK", "945010000  "), ("DAQ", "D1234567"),
    ("DCF", "ABC123DEF456"), ("DCG", "USA"), ("DDE", "N"), ("DDF", "N"),
    ("DDG", "N"), ("DAZ", "BRO"), ("DAW", "139"), ("DDA", "F"), ("DDJ", "08292011"),
]

# What a perfect OCR of that card's front would return.
CA_FRONT: dict[str, str] = {
    "license_number": "D1234567", "full_name": "JANE QUINN DOE",
    "date_of_birth": "08/29/1990", "expiration_date": "08/29/2031",
    "issue_date": "06/20/2021", "street": "123 MAIN ST", "city": "SACRAMENTO",
    "state": "CA", "postal_code": "94501", "sex": "F", "height": "5'-06\"",
    "eye_color": "BRO", "hair_color": "BRO", "weight": "139",
}

IDV_ENV = (
    "IDV_DATA_DIR", "IDV_API_KEY", "IDV_ADMIN_PASSWORD", "IDV_WEBHOOK_SECRET",
    "IDV_WEBHOOK_URL", "IDV_BASE_URL", "IDV_SESSION_TTL_HOURS", "IDV_MAX_ATTEMPTS",
    "IDV_RETENTION_DAYS", "IDV_MINIMUM_AGE", "IDV_FACE_MATCH_THRESHOLD",
    "IDV_FACE_REVIEW_THRESHOLD", "IDV_LIVENESS_FAIL_ACTION", "IDV_DEMO", "IDV_MRZ_STATES",
)

# Marker values written at pixel (2, 2) so the fake detector knows the image.
MARK_FRONT, MARK_SELFIE, MARK_TURN = 11, 22, 33


def payload(
    *,
    overrides: dict[str, str] | None = None,
    drop: tuple[str, ...] = (),
    add: list[tuple[str, str]] | None = None,
    iin: str = "636014",
    version: int = 10,
    subfile_type: str = "DL",
    base: list[tuple[str, str]] | None = None,
) -> str:
    overrides = overrides or {}
    elements = [
        (element_id, overrides.get(element_id, value))
        for element_id, value in (base or CA_ELEMENTS)
        if element_id not in drop
    ]
    elements += add or []
    return build_payload(iin=iin, aamva_version=version, jurisdiction_version=0,
                         elements=elements, subfile_type=subfile_type)


def fake_face(turn: float = 0.0, box: tuple[int, int, int, int] = (300, 200, 300, 400),
              score: float = 0.95) -> facelib.Face:
    """A Face whose ``turn`` property equals ``turn``.

    Positive turn means the subject turned to their own left (nose right of the
    eye midpoint in an unmirrored photo), as documented on ``Face.turn``.
    """
    left, top, width, height = box
    ax, bx = left + 0.3 * width, left + 0.7 * width
    eye_y = top + 0.4 * height
    nose_x = (ax + bx) / 2 + turn * (bx - ax)
    landmarks = ((ax, eye_y), (bx, eye_y), (nose_x, top + 0.6 * height),
                 (ax, top + 0.8 * height), (bx, top + 0.8 * height))
    return facelib.Face(box, score, landmarks, np.zeros(15, dtype=np.float32))


def textured_png(width: int = 1000, height: int = 800, marker: int | None = None) -> bytes:
    """A sharp, mid-brightness checkerboard PNG, optionally with a marker pixel."""
    yy, xx = np.indices((height, width))
    board = np.where(((yy // 4) + (xx // 4)) % 2 == 0, 70, 190).astype(np.uint8)
    rgb = np.stack([board] * 3, axis=-1)
    if marker is not None:
        rgb[0:6, 0:6] = marker
    buffer = io.BytesIO()
    Image.fromarray(rgb).save(buffer, "PNG")
    return buffer.getvalue()


def card_back_png(text: str, work_dir: Path) -> bytes:
    """Render ``text`` as a PDF417 symbol pasted on a card-sized light canvas."""
    from aamva_pdf417.barcode import generate_barcode

    symbol_path = generate_barcode(text, work_dir / "symbol.png", columns=13,
                                   security_level=5, ratio=2, scale=3)
    with Image.open(symbol_path) as symbol:
        symbol = symbol.convert("RGB")
        # Off-white rather than pure white: a mostly-white frame would trip
        # the too_bright pre-check, which is not what these tests are about.
        canvas = Image.new("RGB", (1400, 900), (232, 230, 225))
        canvas.paste(symbol, ((1400 - symbol.width) // 2, (900 - symbol.height) // 2))
    buffer = io.BytesIO()
    canvas.save(buffer, "PNG")
    return buffer.getvalue()


class FaceFakes:
    """Replacement for ``idv.face.detect_faces`` and ``idv.face.embed``.

    The detector reads the marker pixel and returns the faces registered for
    it. Both ``idv.app`` and ``idv.pipeline`` call ``facelib.detect_faces``
    through the module, so patching the module attribute covers them.
    """

    def __init__(self) -> None:
        self.faces: dict[int, list[facelib.Face]] = {
            MARK_FRONT: [fake_face(0.0, box=(100, 100, 160, 200))],
            MARK_SELFIE: [fake_face(0.02)],
            MARK_TURN: [fake_face(0.45)],
        }
        self.features: dict[int, np.ndarray] = {}
        self.calls = 0

    def set_challenge(self, challenge: str, amount: float = 0.45) -> None:
        self.faces[MARK_TURN] = [fake_face(amount if challenge == "left" else -amount)]

    def detect(self, image: np.ndarray) -> list[facelib.Face]:
        self.calls += 1
        return list(self.faces.get(int(image[2, 2, 0]), []))

    def embed(self, image: np.ndarray, face: facelib.Face):
        feature = self.features.get(int(image[2, 2, 0]), np.ones((1, 128), np.float32))
        return np.zeros((112, 112, 3), np.uint8), feature

    def install(self, monkeypatch) -> "FaceFakes":
        monkeypatch.setattr(facelib, "detect_faces", self.detect)
        monkeypatch.setattr(facelib, "embed", self.embed)
        return self


def make_env(tmp_path: Path, monkeypatch) -> SimpleNamespace:
    """A fresh app on tmp_path with faces, OCR and MRZ faked out."""
    from fastapi.testclient import TestClient

    import idv.mrz
    from aamva_pdf417.front_ocr import FrontOcrResult
    from idv import pipeline
    from idv.app import create_app
    from idv.config import load_settings

    for name in IDV_ENV:
        monkeypatch.delenv(name, raising=False)
    faces = FaceFakes().install(monkeypatch)
    front: dict[str, Any] = {"fields": dict(CA_FRONT)}

    def read_front(_path):
        fields = front["fields"]
        return FrontOcrResult(fields=dict(fields), confidences={k: 95.0 for k in fields},
                              raw_text="", warnings=())

    monkeypatch.setattr(pipeline, "read_front_details", read_front)
    monkeypatch.setattr(pipeline, "front_text_views", lambda _path: [])
    monkeypatch.setattr(idv.mrz, "read_mrz", lambda _path, today=None: None)

    settings = load_settings(tmp_path / "data")
    app = create_app(settings)
    client = TestClient(app)
    return SimpleNamespace(
        app=app, client=client, settings=settings, store=app.state.store, faces=faces,
        front=front, api={"Authorization": f"Bearer {settings.api_key}"},
    )


def close_env(env: SimpleNamespace) -> None:
    env.client.close()
    env.app.state.workers.shutdown(wait=True)
    env.store.close()


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def create_session(env, **body) -> dict[str, Any]:
    response = env.client.post("/v1/sessions", json=body, headers=env.api)
    assert response.status_code == 201, response.text
    return response.json()


def accept_consent(env, token: str) -> None:
    response = env.client.post("/capture/v1/consent", headers=bearer(token),
                               json={"accepted": True, "text_version": "2026-11"})
    assert response.status_code == 200, response.text


def upload(env, token: str, kind: str, data: bytes, source: str = "camera"):
    return env.client.post(f"/capture/v1/images/{kind}", headers=bearer(token),
                           files={"file": (f"{kind}.png", data, "image/png")},
                           data={"source": source})


def capture_all(env, token: str, back_png: bytes) -> None:
    """Consent, then upload four photos that pass every pre-check."""
    accept_consent(env, token)
    challenge = env.client.get("/capture/v1/session", headers=bearer(token)).json()[
        "liveness_challenge"]
    env.faces.set_challenge(challenge)
    for kind, data in (("front", textured_png(marker=MARK_FRONT)), ("back", back_png),
                       ("selfie", textured_png(marker=MARK_SELFIE)),
                       ("selfie_turn", textured_png(marker=MARK_TURN))):
        body = upload(env, token, kind, data).json()
        assert body["accepted"] is True, (kind, body)


def wait_completed(env, token: str, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = env.client.get("/capture/v1/status", headers=bearer(token)).json()["status"]
        if status == "completed":
            return
        time.sleep(0.05)
    raise AssertionError("pipeline did not finish in time")


def completed_session(env, back_png: bytes, **body) -> dict[str, Any]:
    """Run a whole capture through the API and return the creation body."""
    created = create_session(env, **body)
    token = created["client_token"]
    capture_all(env, token, back_png)
    response = env.client.post("/capture/v1/submit", headers=bearer(token))
    assert response.status_code == 202, response.text
    wait_completed(env, token)
    return created
