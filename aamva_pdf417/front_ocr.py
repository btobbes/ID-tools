"""Local OCR helpers for printed fields on the front of an ID."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

try:
    import pytesseract
    from pytesseract import Output
except ImportError as exc:
    pytesseract = None
    Output = None
    _IMPORT_ERROR: ImportError | None = exc
else:
    _IMPORT_ERROR = None

_DATE = re.compile(
    r"\b[0-9OQ]{1,2}[/-](?:[0-9OQ]{1,2}[/-][0-9OQ]{2,4}|[0-9OQ]{6})\b"
)


class OcrError(Exception):
    """The OCR engine could not read the image."""


@dataclass(frozen=True)
class FrontOcrResult:
    fields: dict[str, str]
    confidences: dict[str, float]
    raw_text: str
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class _OcrLine:
    text: str
    confidence: float
    top: int


def read_front_details(image_path: str | Path) -> FrontOcrResult:
    """Read likely front-side fields locally with Tesseract OCR."""
    if pytesseract is None:
        raise OcrError(
            "front OCR requires pytesseract; install project requirements"
        ) from _IMPORT_ERROR
    path = Path(image_path)
    if not path.is_file():
        raise OcrError(f"front image not found: {path}")
    try:
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            if max(image.size) < 2200:
                image = image.resize(
                    (image.width * 2, image.height * 2),
                    Image.Resampling.LANCZOS,
                )
            data = pytesseract.image_to_data(
                image,
                config="--oem 3 --psm 6",
                output_type=Output.DICT,
            )
    except pytesseract.TesseractNotFoundError as exc:
        raise OcrError(
            "front OCR requires the Tesseract executable; install tesseract-ocr"
        ) from exc
    except Exception as exc:
        raise OcrError(f"failed to OCR {path}: {exc}") from exc

    lines = _group_lines(data)
    fields, confidences = _extract_fields(lines)
    required = ("full_name", "license_number", "date_of_birth", "expiration_date")
    missing = [field for field in required if field not in fields]
    warnings = []
    if missing:
        warnings.append("OCR could not confidently locate: " + ", ".join(missing))
    return FrontOcrResult(
        fields=fields,
        confidences=confidences,
        raw_text="\n".join(line.text for line in lines),
        warnings=tuple(warnings),
    )


def _group_lines(data: dict[str, list[object]]) -> list[_OcrLine]:
    words: dict[tuple[int, int, int], list[tuple[str, float, int]]] = {}
    for index, value in enumerate(data["text"]):
        text = str(value).strip()
        if not text:
            continue
        try:
            confidence = float(data["conf"][index])
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < 0:
            continue
        key = (
            int(data["block_num"][index]),
            int(data["par_num"][index]),
            int(data["line_num"][index]),
        )
        words.setdefault(key, []).append(
            (text, confidence, int(data["top"][index]))
        )
    return [
        _OcrLine(
            " ".join(word for word, _, _ in tokens),
            sum(confidence for _, confidence, _ in tokens) / len(tokens),
            min(top for _, _, top in tokens),
        )
        for tokens in words.values()
    ]


def _extract_fields(lines: list[_OcrLine]) -> tuple[dict[str, str], dict[str, float]]:
    fields: dict[str, str] = {}
    confidences: dict[str, float] = {}

    def add(key: str, value: str, confidence: float) -> None:
        value = " ".join(value.strip(" :#.,").split())
        if value and key not in fields:
            fields[key] = value
            confidences[key] = round(confidence, 1)

    date_candidates: list[tuple[str, float]] = []
    for index, line in enumerate(lines):
        text = line.text
        date_candidates.extend(
            (_clean_date(match.group(0)), line.confidence)
            for match in _DATE.finditer(text)
        )
        match = re.search(
            r"\b(?:DLN|DL\s*(?:NO|#)|LICENSE\s*(?:NO|NUMBER|#))\b\s*[:#]?\s*"
            r"([A-Z0-9-]{6,})",
            text,
            re.IGNORECASE,
        )
        if match:
            add("license_number", match.group(1), line.confidence)

        match = re.search(r"\b1\s+([A-Z][A-Z' -]+)$", text, re.IGNORECASE)
        if match:
            add("_family_name", match.group(1), line.confidence)
        match = re.search(r"\b2\s+([A-Z][A-Z' -]+)$", text, re.IGNORECASE)
        if match:
            add("_given_name", match.group(1), line.confidence)

        if "date_of_birth" not in fields and re.search(
            r"\bDOB\b|\bBIRTH\b", text, re.IGNORECASE
        ):
            match = _DATE.search(text)
            if match:
                add("date_of_birth", match.group(0), line.confidence)

        match = re.search(r"\b(?:EXP|EXE|EXPIRES?)\b", text, re.IGNORECASE)
        if match and "expiration_date" not in fields:
            date_match = _DATE.search(text, match.end())
            if date_match:
                add("expiration_date", _clean_date(date_match.group(0)), line.confidence)
                following_date = _DATE.search(text, date_match.end())
                if following_date:
                    add(
                        "issue_date",
                        _clean_date(following_date.group(0)),
                        line.confidence,
                    )

        match = re.search(r"\b(?:ISS|ISSUED|ISSUE|4A)\b", text, re.IGNORECASE)
        if match and "issue_date" not in fields:
            date_match = _DATE.search(text, match.end())
            if date_match:
                add("issue_date", _clean_date(date_match.group(0)), line.confidence)
            elif index + 1 < len(lines):
                next_date = _DATE.search(lines[index + 1].text)
                if next_date:
                    add(
                        "issue_date",
                        _clean_date(next_date.group(0)),
                        min(line.confidence, lines[index + 1].confidence),
                    )

        match = re.search(r"\bSEX\b\s*[:#]?\s*([A-Z])\b", text, re.IGNORECASE)
        if match:
            add("sex", match.group(1), line.confidence)

        match = re.search(r"\bEYES?\b\s*[:#]?\s*([A-Z]{2,3})\b", text, re.IGNORECASE)
        if match:
            add("eye_color", match.group(1), line.confidence)
        match = re.search(r"\bHAIR\b\s*[:#]?\s*([A-Z]{2,3})\b", text, re.IGNORECASE)
        if match:
            add("hair_color", match.group(1), line.confidence)

        match = re.search(r"\bHGT\b\s*[:.]?\s*(.+)$", text, re.IGNORECASE)
        if match:
            height = re.search(
                r"\d\s*['’]\s*[- ]?\s*\d{1,2}\s*\"?",
                match.group(1),
            )
            if height:
                add("height", height.group(0), line.confidence)

        address_match = re.search(
            r"\b([A-Z]{2})\s+(\d{5}(?:[- ]?\d{4})?)\b", text, re.IGNORECASE
        )
        if address_match:
            add("state", address_match.group(1), line.confidence)
            add("postal_code", address_match.group(2), line.confidence)
            city = text[: address_match.start()].strip(" ,")
            city = re.sub(r"^[^A-Z0-9]+", "", city, flags=re.IGNORECASE)
            city = re.sub(r"^\s*\d+\s+", "", city)
            if city:
                add("city", city, line.confidence)

        street_match = re.search(r"\b(?:8\s+)?(\d{1,6}\s+.+)$", text)
        if "street" not in fields and street_match:
            street = street_match.group(1).strip(" =|_")
            if re.search(
                r"\b(?:ST|STREET|AVE|AVENUE|RD|ROAD|DR|DRIVE|BLVD|LANE|LN|WAY)\b",
                street,
                re.IGNORECASE,
            ):
                add("street", street, line.confidence)

    if "_given_name" in fields and "_family_name" in fields:
        fields["full_name"] = f"{fields.pop('_given_name')} {fields.pop('_family_name')}"
        confidences["full_name"] = min(
            confidences.pop("_given_name"),
            confidences.pop("_family_name"),
        )
    if "date_of_birth" not in fields:
        for value, confidence in date_candidates:
            add("date_of_birth", value, min(confidence, 35.0))
    return fields, confidences


def _clean_date(value: str) -> str:
    cleaned = re.sub(r"[OQ]", "0", value.upper())
    if cleaned.count("/") + cleaned.count("-") == 1:
        digits = re.sub(r"\D", "", cleaned)
        if len(digits) == 8:
            return f"{digits[:2]}/{digits[2:4]}/{digits[4:]}"
    return cleaned
