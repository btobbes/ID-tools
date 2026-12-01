"""Which OCR engine reads printed card text, and the RapidOCR adapter.

Two engines are supported:

- ``rapidocr``: PP-OCR detection and recognition models run locally through
  ONNX Runtime. The models ship inside the ``rapidocr`` wheel, so nothing is
  downloaded at run time and no image leaves the machine. It reads card
  fronts far better than Tesseract on busy backgrounds.
- ``tesseract``: the original engine, kept as the fallback when ``rapidocr``
  is not installed.

``IDV_OCR_ENGINE`` picks one (``rapidocr``, ``tesseract`` or ``auto``). The
default, ``auto``, uses RapidOCR when it is importable.

RapidOCR returns one box per run of text. ``boxes_to_data`` turns those into
the word table Tesseract's ``image_to_data`` produces (rows of words with a
position and a confidence), so the field extraction in ``front_ocr`` does not
care which engine read the picture.
"""

from __future__ import annotations

import importlib.util
import logging
import math
import os
import threading
from dataclasses import dataclass

import numpy as np
from PIL import Image

ENGINES = ("rapidocr", "tesseract")

_lock = threading.Lock()
_rapid = None


class OcrEngineError(RuntimeError):
    """The requested OCR engine is unknown or not installed."""


@dataclass(frozen=True)
class TextBox:
    """One run of text. Coordinates are image pixels; ``slope`` is rise over run."""

    text: str
    score: float  # 0 to 1
    left: float
    top: float
    right: float
    bottom: float
    slope: float = 0.0

    @property
    def height(self) -> float:
        return self.bottom - self.top


def rapidocr_available() -> bool:
    return importlib.util.find_spec("rapidocr") is not None


def resolve(engine: str | None = None) -> str:
    """Return the engine to use: the argument, else ``IDV_OCR_ENGINE``, else auto."""
    name = (engine or os.environ.get("IDV_OCR_ENGINE") or "auto").strip().lower()
    if name == "auto":
        return "rapidocr" if rapidocr_available() else "tesseract"
    if name not in ENGINES:
        raise OcrEngineError(f"unknown OCR engine {name!r}; use one of {', '.join(ENGINES)}")
    if name == "rapidocr" and not rapidocr_available():
        raise OcrEngineError("the rapidocr package is not installed; see requirements-ocr.txt")
    return name


def _engine():
    global _rapid
    if _rapid is None:
        from rapidocr import RapidOCR

        params: dict[str, object] = {"Global.log_level": "warning"}
        # ONNX Runtime takes every core by default. Several worker processes
        # doing that at once run far slower than one; IDV_OCR_THREADS caps it.
        threads = os.environ.get("IDV_OCR_THREADS", "").strip()
        if threads.isdigit() and int(threads) > 0:
            params["EngineConfig.onnxruntime.intra_op_num_threads"] = int(threads)
        _rapid = RapidOCR(params=params)
        logging.getLogger("RapidOCR").setLevel(logging.WARNING)
    return _rapid


def read_boxes(image: Image.Image | np.ndarray) -> list[TextBox]:
    """Run RapidOCR on a PIL image (RGB) or an OpenCV array (BGR or grey)."""
    if isinstance(image, Image.Image):
        array = np.asarray(image.convert("RGB"))[:, :, ::-1]
    else:
        array = image
    array = np.ascontiguousarray(array)
    # One ONNX session is shared; the pipeline calls this from worker threads.
    with _lock:
        result = _engine()(array)
    if result is None or result.boxes is None or result.txts is None:
        return []
    boxes = []
    for quad, text, score in zip(result.boxes, result.txts, result.scores):
        text = str(text).strip()
        if not text:
            continue
        points = np.asarray(quad, dtype=float).reshape(-1, 2)
        xs, ys = points[:, 0], points[:, 1]
        run = points[1][0] - points[0][0]
        slope = (points[1][1] - points[0][1]) / run if abs(run) > 1 else 0.0
        boxes.append(TextBox(text, float(score), float(xs.min()), float(ys.min()),
                             float(xs.max()), float(ys.max()), float(slope)))
    return boxes


def group_rows(boxes: list[TextBox]) -> list[list[TextBox]]:
    """Group boxes into printed rows, top to bottom, each row left to right.

    A card prints a label and its value as separate runs on one line ("3 DOB"
    and "08/08/1967"), and the extraction needs them together. Two boxes share
    a row when their vertical spans overlap by at least half the shorter one.
    A photographed card is rarely level, so the common slope of the boxes is
    taken out first; otherwise a row would drift into its neighbour across the
    width of the card.
    """
    if not boxes:
        return []
    widths = [box.right - box.left for box in boxes]
    order = sorted(range(len(boxes)), key=lambda index: boxes[index].slope)
    # Width-weighted median slope: long runs measure the tilt best.
    half, running, slope = sum(widths) / 2, 0.0, 0.0
    for index in order:
        running += widths[index]
        if running >= half:
            slope = boxes[index].slope
            break
    if abs(slope) > math.tan(math.radians(20)):
        slope = 0.0  # not a tilt; a sideways card is the caller's problem

    def span(box: TextBox) -> tuple[float, float]:
        shift = slope * (box.left + box.right) / 2
        height = box.height - abs(slope) * (box.right - box.left)
        middle = (box.top + box.bottom) / 2 - shift
        height = max(height, box.height * 0.5, 1.0)
        return middle - height / 2, middle + height / 2

    spans = [span(box) for box in boxes]
    # Text printed up the side of a card comes back as one tall, narrow box
    # that overlaps every row beside it. It is a row of its own.
    typical = sorted(box.height for box in boxes)[len(boxes) // 2]
    sideways = {
        index for index, box in enumerate(boxes)
        if box.height > 1.5 * (box.right - box.left) and box.height > 2.5 * typical
    }
    rows: list[dict] = []
    for index in sorted(range(len(boxes)), key=lambda i: (spans[i][0] + spans[i][1]) / 2):
        top, bottom = spans[index]
        if index in sideways:
            rows.append({"top": top, "bottom": bottom, "members": [index], "alone": True})
            continue
        best, best_overlap = None, 0.0
        for row in rows:
            if row.get("alone"):
                continue
            overlap = min(bottom, row["bottom"]) - max(top, row["top"])
            shorter = min(bottom - top, row["bottom"] - row["top"])
            if overlap >= 0.5 * shorter and overlap > best_overlap:
                best, best_overlap = row, overlap
        if best is None:
            rows.append({"top": top, "bottom": bottom, "members": [index]})
        else:
            best["members"].append(index)
            # The tallest member defines the row, so a small label beside a
            # large value does not shrink it.
            if bottom - top > best["bottom"] - best["top"]:
                best["top"], best["bottom"] = top, bottom
    rows.sort(key=lambda row: (row["top"] + row["bottom"]) / 2)
    return [
        [boxes[index] for index in sorted(row["members"], key=lambda i: boxes[i].left)]
        for row in rows
    ]


def boxes_to_data(boxes: list[TextBox]) -> dict[str, list[object]]:
    """Lay the boxes out as Tesseract's ``image_to_data`` dictionary.

    Each whitespace-separated word of a box becomes one entry. A word's
    horizontal position is its share of the box by character count, which is
    close enough for the crops ``front_ocr`` cuts around a label.
    """
    data: dict[str, list[object]] = {key: [] for key in (
        "text", "conf", "block_num", "par_num", "line_num", "left", "top", "width", "height")}
    for line_number, row in enumerate(group_rows(boxes), start=1):
        for box in row:
            words = box.text.split()
            total = sum(len(word) for word in words) + len(words) - 1
            cursor = 0
            for word in words:
                left = box.left + (box.right - box.left) * cursor / max(total, 1)
                width = (box.right - box.left) * len(word) / max(total, 1)
                cursor += len(word) + 1
                data["text"].append(word)
                data["conf"].append(round(box.score * 100, 1))
                data["block_num"].append(1)
                data["par_num"].append(1)
                data["line_num"].append(line_number)
                data["left"].append(int(left))
                data["top"].append(int(box.top))
                data["width"].append(max(1, int(width)))
                data["height"].append(max(1, int(box.height)))
    return data


def boxes_to_text(boxes: list[TextBox]) -> str:
    """The text of the boxes, one printed row per line."""
    return "\n".join(" ".join(box.text for box in row) for row in group_rows(boxes))
