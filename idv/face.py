"""Face detection, face matching and the head-turn liveness measurement.

Models are OpenCV Zoo's YuNet detector and SFace recogniser, run through
OpenCV's own DNN module. ``python -m idv fetch-models`` downloads them.
"""

from __future__ import annotations

import hashlib
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

MODEL_DIR = Path(__file__).parent / "models"
_ZOO = "https://github.com/opencv/opencv_zoo/raw/main/models"
MODELS = {
    "face_detection_yunet_2023mar.onnx": (
        f"{_ZOO}/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    "face_recognition_sface_2021dec.onnx": (
        f"{_ZOO}/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
}
_DETECT_LONG_EDGE = 960
# |turn| is the nose offset from the eye midpoint as a fraction of the
# distance between the eyes. A frontal face sits near 0.
TURN_FRONTAL_MAX = 0.18
TURN_REQUIRED_MIN = 0.28

_lock = threading.Lock()
_detector: cv2.FaceDetectorYN | None = None
_recognizer: cv2.FaceRecognizerSF | None = None


class FaceModelError(RuntimeError):
    """The model files are missing or do not match the pinned checksums."""


@dataclass(frozen=True)
class Face:
    box: tuple[int, int, int, int]  # left, top, width, height in image pixels
    score: float
    landmarks: tuple[tuple[float, float], ...]  # eye, eye, nose, mouth, mouth
    raw: np.ndarray

    @property
    def area(self) -> int:
        return self.box[2] * self.box[3]

    @property
    def turn(self) -> float:
        """Signed head turn. Positive means the person turned to their own left.

        In an unmirrored photo the subject's left is on the right of the
        picture, and the nose tip moves further than the eyes when the head
        rotates, so the nose shifts right of the eye midpoint. A flat photo
        rotated in front of the camera keeps the nose centred, which is why
        this is useful against a held-up print.
        """
        (ax, ay), (bx, by), (nx, _ny) = self.landmarks[:3]
        eye_distance = float(np.hypot(bx - ax, by - ay))
        if eye_distance < 1:
            return 0.0
        return float((nx - (ax + bx) / 2) / eye_distance)


def fetch_models(force: bool = False) -> list[Path]:
    """Download the two model files and verify their SHA-256."""
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, (url, digest) in MODELS.items():
        path = MODEL_DIR / name
        if force or not path.is_file():
            with urllib.request.urlopen(url, timeout=120) as response:  # noqa: S310
                path.write_bytes(response.read())
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != digest:
            path.unlink()
            raise FaceModelError(f"{name} checksum {actual} does not match {digest}")
        paths.append(path)
    return paths


def models_available() -> bool:
    return all((MODEL_DIR / name).is_file() for name in MODELS)


def _load() -> tuple[cv2.FaceDetectorYN, cv2.FaceRecognizerSF]:
    global _detector, _recognizer
    if _detector is None or _recognizer is None:
        if not models_available():
            raise FaceModelError(
                "face models are missing; run `python -m idv fetch-models`"
            )
        names = list(MODELS)
        _detector = cv2.FaceDetectorYN.create(
            str(MODEL_DIR / names[0]), "", (320, 320), 0.7, 0.3, 5000
        )
        _recognizer = cv2.FaceRecognizerSF.create(str(MODEL_DIR / names[1]), "")
    return _detector, _recognizer


def detect_faces(image: np.ndarray) -> list[Face]:
    """Return faces in a BGR image, largest first."""
    height, width = image.shape[:2]
    scale = min(1.0, _DETECT_LONG_EDGE / max(height, width))
    small = (
        cv2.resize(image, (round(width * scale), round(height * scale)), interpolation=cv2.INTER_AREA)
        if scale < 1.0
        else image
    )
    with _lock:
        detector, _ = _load()
        detector.setInputSize((small.shape[1], small.shape[0]))
        _, found = detector.detect(small)
    faces: list[Face] = []
    for row in found if found is not None else []:
        full = row.astype(np.float32).copy()
        full[:14] /= scale
        left, top, face_width, face_height = (int(round(v)) for v in full[:4])
        landmarks = tuple(
            (float(full[4 + 2 * i]), float(full[5 + 2 * i])) for i in range(5)
        )
        faces.append(
            Face((left, top, face_width, face_height), float(full[14]), landmarks, full)
        )
    faces.sort(key=lambda face: face.area, reverse=True)
    return faces


def embed(image: np.ndarray, face: Face) -> tuple[np.ndarray, np.ndarray]:
    """Return the aligned 112x112 crop and its SFace feature vector."""
    with _lock:
        _, recognizer = _load()
        aligned = recognizer.alignCrop(image, face.raw)
        feature = recognizer.feature(aligned).copy()
    return aligned, feature


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity of two SFace features, in [-1, 1]."""
    a = a.reshape(-1).astype(np.float64)
    b = b.reshape(-1).astype(np.float64)
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(a @ b / denominator) if denominator else 0.0


def display_crop(image: np.ndarray, face: Face, margin: float = 0.35) -> np.ndarray:
    """A loose crop around the face for a reviewer to look at."""
    left, top, width, height = face.box
    pad_x, pad_y = int(width * margin), int(height * margin)
    y0, y1 = max(0, top - pad_y), min(image.shape[0], top + height + pad_y)
    x0, x1 = max(0, left - pad_x), min(image.shape[1], left + width + pad_x)
    return image[y0:y1, x0:x1].copy()
