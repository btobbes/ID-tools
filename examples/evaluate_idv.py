"""Measure the front/barcode cross-check and face matcher on the IDNet paired set.

Usage: python examples/evaluate_idv.py /path/to/idnet-paired [--limit N]

The paired set (see examples/build_idnet_paired_set.py on the
brendan/idnet-paired-set branch) has, per synthetic California card, a genuine
front, a front with replaced text, and generated backs. This reports:

- how often a genuine front + its barcode passes the cross-check
- how often a text-replaced front is caught
- the SFace similarity between portraits of different cards, which is the
  impostor distribution the face-match threshold has to sit above

It cannot measure genuine face-match scores: the set has no selfies.
"""

from __future__ import annotations

import argparse
import itertools
import sys
import tempfile
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from idv import face  # noqa: E402
from idv.aamva_rules import validate_payload  # noqa: E402
from idv.pipeline import _consistency, _front_ocr  # noqa: E402
from idv.store import Store  # noqa: E402


def cross_check(store: Store, front: Path, payload: str) -> dict:
    session, _ = store.create_session(reference_id=None, metadata={}, redirect_url=None,
                                      webhook_url=None, ttl_hours=1)
    store.save_image(session["id"], "front", front.read_bytes(), front.suffix)
    checks: list[dict] = []
    report = validate_payload(payload)
    ocr = _front_ocr(store, session["id"], checks)
    if ocr is not None:
        _consistency(store, session["id"], report, ocr, checks)
    return next((c for c in checks if c["id"] == "front_barcode_match"),
                {"status": "error", "impact": "review", "data": {}})


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    cards = sorted(path for path in args.dataset.glob("*/*") if path.is_dir())
    if args.limit:
        cards = cards[: args.limit]
    store = Store(Path(tempfile.mkdtemp()))
    outcomes = {"genuine": Counter(), "text_replaced": Counter()}
    features = []
    for card in cards:
        payload = (card / "payload.txt").read_bytes().decode("iso-8859-1")
        for label in outcomes:
            result = cross_check(store, card / f"front_{label}.png", payload)
            outcome = ("pass" if result["status"] == "pass" else result["impact"])
            outcomes[label][outcome] += 1
            if label == "genuine" and outcome != "pass":
                print(f"  genuine not passed: {card.name} {result['data']}")
            if label == "text_replaced" and outcome != "decline":
                print(f"  replaced text not declined ({outcome}): {card.name} "
                      f"{result['data'].get('mismatched')}")
        image = cv2.imread(str(card / "front_genuine.png"))
        faces = face.detect_faces(image)
        if faces:
            features.append(face.embed(image, faces[0])[1])

    print(f"\ncards: {len(cards)}")
    for label, counter in outcomes.items():
        print(f"{label:14s} pass={counter['pass']} review={counter['review']} "
              f"decline={counter['decline']}")
    scores = np.array([face.similarity(a, b) for a, b in itertools.combinations(features, 2)])
    print(f"\nimpostor portrait pairs: {len(scores)}")
    print("similarity percentiles 50/90/99/max: "
          + " / ".join(f"{np.percentile(scores, q):.3f}" for q in (50, 90, 99, 100)))
    for threshold in (0.25, 0.30, 0.363, 0.40, 0.45, 0.50):
        print(f"  false match rate at {threshold:.3f}: {(scores >= threshold).mean():.4f}")


if __name__ == "__main__":
    main()
