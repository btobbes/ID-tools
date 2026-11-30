"""Fill a running IDV server with sessions built from the IDNet paired set.

Usage:
    python examples/seed_demo_sessions.py /path/to/idnet-paired \
        --base-url http://localhost:8000 --api-key sk_test_... [--count 6]

It drives the same HTTP API the capture app uses, so the admin portal has
something to review without a phone. The set has no selfies, so the "selfie"
is an enlarged crop of a card portrait: the same card for a matching case, a
different card for a mismatch. The head is never turned, so every session
fails the liveness challenge. That is expected for this synthetic data.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from idv import face  # noqa: E402

SCENARIOS = (
    ("genuine", "front_genuine.png", "back_mild.jpg", 0),
    ("altered-front", "front_text_replaced.png", "back_clean.png", 0),
    ("wrong-selfie", "front_genuine.png", "back_moderate.jpg", 7),
    ("unreadable-barcode", "front_genuine.png", "back_hard.jpg", 0),
)


def selfie_from(front: Path) -> bytes:
    image = cv2.imread(str(front))
    crop = face.display_crop(image, face.detect_faces(image)[0], margin=0.6)
    crop = cv2.resize(crop, None, fx=5, fy=5, interpolation=cv2.INTER_LANCZOS4)
    return cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--api-key", required=True)
    parser.add_argument("--count", type=int, default=6)
    args = parser.parse_args()
    cards = sorted(path for path in args.dataset.glob("*/*") if path.is_dir())
    client = httpx.Client(base_url=args.base_url, timeout=120)
    key = {"Authorization": f"Bearer {args.api_key}"}

    for index in range(args.count):
        label, front, back, offset = SCENARIOS[index % len(SCENARIOS)]
        card = cards[index % len(cards)]
        other = cards[(index + offset) % len(cards)]
        session = client.post("/v1/sessions", headers=key,
                              json={"reference_id": f"seed-{label}-{index}"}).json()
        token = {"Authorization": f"Bearer {session['client_token']}"}
        client.post("/capture/v1/consent", headers=token, json={"accepted": True})
        selfie = selfie_from(other / "front_genuine.png")
        uploads = (("front", (card / front).read_bytes(), front),
                   ("back", (card / back).read_bytes(), back),
                   ("selfie", selfie, "selfie.jpg"), ("selfie_turn", selfie, "selfie.jpg"))
        for kind, data, name in uploads:
            while True:
                reply = client.post(f"/capture/v1/images/{kind}", headers=token,
                                    files={"file": (name, data)},
                                    data={"source": "camera"}).json()
                if reply["accepted"]:
                    break
        client.post("/capture/v1/submit", headers=token)
        while client.get("/capture/v1/status", headers=token).json()["status"] != "completed":
            time.sleep(0.5)
        result = client.get(f"/v1/sessions/{session['id']}", headers=key).json()
        print(f"{session['id']}  {label:20s} {result['decision']}")


if __name__ == "__main__":
    main()
