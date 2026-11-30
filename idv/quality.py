"""Fast checks run on each uploaded photo before it is accepted.

These decide whether to ask the user for a retake while they still have the
card in their hand. They are deliberately cheap; the full analysis runs after
the session is submitted.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_UPLOAD_BYTES = 12 * 1024 * 1024
MIN_LONG_EDGE = 600
_ANALYSIS_LONG_EDGE = 1000
# Variance of the Laplacian on a 1000px-long-edge grayscale copy. Calibrated on
# the IDNet paired set: decodable card photos score well above this.
BLUR_MIN_SHARPNESS = 35.0
DARK_MAX_MEAN = 55.0
BRIGHT_MIN_MEAN = 242.0

MESSAGES = {
    "unreadable_image": "We couldn't open that photo. Please take it again.",
    "too_small": "The photo is too small. Move closer so the subject fills the frame.",
    "too_blurry": "The photo is blurry. Hold steady and let the camera focus.",
    "too_dark": "The photo is too dark. Find better light.",
    "too_bright": "The photo is washed out. Move away from direct light.",
    "glare": "There is glare on the card. Tilt it slightly to remove reflections.",
    "no_face": "We couldn't find a face. Make sure it is fully in view and well lit.",
    "multiple_faces": "More than one face is in view. Make sure only you are in the photo.",
    "face_too_small": "Move closer so your face fills the oval.",
    "barcode_not_found": (
        "We couldn't read the barcode. Fill the frame with the back of the card, "
        "keep it flat and avoid glare."
    ),
    "head_not_turned": "Turn your head further in the direction shown, then take the photo.",
    "head_not_straight": "Look straight at the camera.",
}


class ImageRejected(ValueError):
    """The upload is not an image we can store at all."""


@dataclass
class Prepared:
    data: bytes  # re-encoded, upright, metadata stripped
    suffix: str  # ".jpg" or ".png"
    bgr: np.ndarray
    width: int
    height: int
    metrics: dict[str, float] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)


def issue(code: str) -> dict[str, str]:
    return {"code": code, "message": MESSAGES[code]}


def prepare_image(raw: bytes) -> Prepared:
    """Decode, turn upright, strip metadata and measure basic quality.

    Re-encoding drops EXIF, which can carry GPS coordinates the product has no
    reason to keep. PNG stays PNG so a lossless barcode image is not degraded.
    """
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ImageRejected("file is larger than 12 MB")
    try:
        with Image.open(io.BytesIO(raw)) as opened:
            is_png = opened.format == "PNG"
            if opened.format not in {"JPEG", "PNG", "MPO"}:
                raise ImageRejected("only JPEG and PNG are accepted")
            upright = ImageOps.exif_transpose(opened).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ImageRejected("not a readable image") from exc

    buffer = io.BytesIO()
    if is_png:
        upright.save(buffer, "PNG", optimize=False)
    else:
        upright.save(buffer, "JPEG", quality=95, subsampling=0)
    bgr = cv2.cvtColor(np.asarray(upright), cv2.COLOR_RGB2BGR)
    prepared = Prepared(
        data=buffer.getvalue(),
        suffix=".png" if is_png else ".jpg",
        bgr=bgr,
        width=upright.width,
        height=upright.height,
    )
    prepared.metrics = measure(bgr)
    prepared.issues = quality_issues(prepared)
    return prepared


def measure(bgr: np.ndarray) -> dict[str, float]:
    height, width = bgr.shape[:2]
    scale = _ANALYSIS_LONG_EDGE / max(height, width)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    if scale < 1.0:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    # Measure the middle of the frame: that is where the subject is, and a
    # sharp background must not rescue a blurred card.
    h, w = gray.shape
    centre = gray[h // 6 : h - h // 6, w // 6 : w - w // 6]
    return {
        "sharpness": round(float(cv2.Laplacian(centre, cv2.CV_64F).var()), 1),
        "brightness": round(float(gray.mean()), 1),
        "saturated_fraction": round(float((gray >= 252).mean()), 4),
    }


def quality_issues(prepared: Prepared) -> list[str]:
    issues: list[str] = []
    if max(prepared.width, prepared.height) < MIN_LONG_EDGE:
        issues.append("too_small")
    if prepared.metrics["sharpness"] < BLUR_MIN_SHARPNESS:
        issues.append("too_blurry")
    if prepared.metrics["brightness"] < DARK_MAX_MEAN:
        issues.append("too_dark")
    elif prepared.metrics["brightness"] > BRIGHT_MIN_MEAN:
        issues.append("too_bright")
    return issues


def encode_jpeg(bgr: np.ndarray, quality: int = 92) -> bytes:
    ok, encoded = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("could not encode image")
    return encoded.tobytes()
