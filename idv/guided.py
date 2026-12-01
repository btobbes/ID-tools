"""Barcode-guided reading of the card front.

The labelled-field OCR in ``aamva_pdf417.front_ocr`` has to find a label and
the value next to it, which fails on busy card backgrounds. When the barcode
already says what should be printed, a simpler question works much better:
does that value appear anywhere in the text read off the front?

This can only confirm. A value that is found upgrades an ``unavailable``
comparison to ``match``; a value that is not found proves nothing, and a
labelled mismatch is never overridden.
"""

from __future__ import annotations

import re
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from aamva_pdf417 import ocr_engine

# Characters Tesseract swaps on card fonts, folded to one representative.
_FOLD = str.maketrans({
    "O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "|": "1", "!": "1",
    "T": "1", "S": "5", "B": "8", "Z": "2", "G": "6",
})
_TARGET_LONG_EDGE = 1800


def front_text_views(image_path: str | Path) -> list[str]:
    """OCR the whole front a few ways and return the raw text of each pass."""
    try:
        engine = ocr_engine.resolve()
    except ocr_engine.OcrEngineError:
        return []
    image = cv2.imread(str(image_path))
    if image is None:
        return []
    if engine == "rapidocr":
        # The darkest channel turns coloured ink dark, as below.
        darkest = cv2.cvtColor(image.min(axis=2).astype(np.uint8), cv2.COLOR_GRAY2BGR)
        texts = []
        for view in (image, darkest):
            try:
                texts.append(ocr_engine.boxes_to_text(ocr_engine.read_boxes(view)))
            except Exception:  # noqa: BLE001 - a failed pass only loses a confirmation
                continue
        return texts
    try:
        import pytesseract
    except ImportError:
        return []
    scale = _TARGET_LONG_EDGE / max(image.shape[:2])
    if scale > 1.05 or scale < 0.6:
        image = cv2.resize(image, None, fx=scale, fy=scale,
                           interpolation=cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    # The darkest channel turns coloured ink (red dates and numbers) dark.
    darkest = image.min(axis=2).astype(np.uint8)
    texts = []
    for view, mode in ((gray, 6), (gray, 11), (darkest, 6)):
        try:
            texts.append(pytesseract.image_to_string(Image.fromarray(view),
                                                     config=f"--psm {mode}"))
        except (pytesseract.TesseractError, pytesseract.TesseractNotFoundError, OSError):
            continue
    return texts


def _squash(text: str) -> str:
    return re.sub(r"[^A-Z0-9/|!-]", "", text.upper())


def same_after_folding(a: str, b: str) -> bool:
    """True when two values differ only by characters OCR swaps on card fonts."""
    return _squash(a).translate(_FOLD) == _squash(b).translate(_FOLD) != ""


def _contains(haystacks: list[str], needle: str, *, fold: bool) -> bool:
    needle = _squash(needle)
    if len(needle) < 3:
        return False
    if fold:
        needle = needle.translate(_FOLD)
    for hay in haystacks:
        hay = _squash(hay)
        if (hay.translate(_FOLD) if fold else hay).find(needle) >= 0:
            return True
    return False


def _word_present(name: str, words: set[str]) -> bool:
    """A printed word equals the name, or is the name behind a short label.

    Cards print labels such as LN and FN hard against the value, so OCR often
    returns LNTHOMAS. A plain substring test would also find ANN in JOANNA.
    """
    return any(
        word == name or (word.endswith(name) and len(word) - len(name) <= 2)
        for word in words
    )


def _date_forms(mmddyyyy: str) -> list[str]:
    if not re.fullmatch(r"\d{8}", mmddyyyy):
        return []
    month, day, year = mmddyyyy[:2], mmddyyyy[2:4], mmddyyyy[4:]
    return [f"{month}/{day}/{year}", f"{month}-{day}-{year}", f"{month}{day}{year}"]


def confirm_on_front(texts: list[str], barcode_fields: dict[str, str]) -> dict[str, bool]:
    """Say which barcode values were found in the front text.

    ``barcode_fields`` holds ``license_number``, ``date_of_birth``,
    ``expiration_date``, ``issue_date`` (dates as encoded, MMDDCCYY) and
    ``last_name`` / ``first_name`` and ``city``. Missing or empty values are
    skipped.
    """
    found: dict[str, bool] = {}
    if not texts:
        return found
    number = barcode_fields.get("license_number") or ""
    if number:
        found["license_number"] = _contains(texts, number, fold=True)
    for field in ("date_of_birth", "expiration_date", "issue_date"):
        forms = _date_forms(barcode_fields.get(field) or "")
        if forms:
            found[field] = any(_contains(texts, form, fold=True) for form in forms)
    names = [barcode_fields.get("last_name") or "", barcode_fields.get("first_name") or ""]
    names = [name for name in names if len(_squash(name)) >= 3]
    if names:
        words = {word for text in texts for word in re.findall(r"[A-Z]+", text.upper())}
        found["full_name"] = all(
            all(_word_present(part, words) for part in re.findall(r"[A-Z]+", name.upper()))
            for name in names
        )
    city = [word for word in re.findall(r"[A-Z]+", (barcode_fields.get("city") or "").upper())]
    if city and sum(map(len, city)) >= 4:
        words = {word for text in texts for word in re.findall(r"[A-Z]+", text.upper())}
        found["city"] = all(word in words for word in city)
    return found
