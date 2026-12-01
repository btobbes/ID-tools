"""Local OCR helpers for printed fields on the front of an ID.

The picture is read by the engine ``aamva_pdf417.ocr_engine`` selects
(RapidOCR when installed, else Tesseract); the field extraction below is the
same for both.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from datetime import date

from PIL import Image, ImageFilter, ImageOps

from aamva_pdf417 import ocr_engine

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
    r"\b(?:"
    r"[0-9OQ]{1,2}[./-][0-9OQ]{1,2}[./-][0-9OQ]{2,4}"
    r"|[0-9OQ]{4}[./-][0-9OQ]{1,2}[./-][0-9OQ]{1,2}"
    r"|[0-9OQ]{6}"
    r"|[0-9OQ]{8}"
    r")\b"
)


class OcrError(Exception):
    """The OCR engine could not read the image."""


@dataclass(frozen=True)
class FrontOcrResult:
    fields: dict[str, str]
    confidences: dict[str, float]
    raw_text: str
    warnings: tuple[str, ...]
    contested: tuple[str, ...] = ()


@dataclass(frozen=True)
class _OcrLine:
    text: str
    confidence: float
    top: int


def _image_to_data(engine: str, region: Image.Image, psm: int) -> dict[str, list[object]]:
    """One OCR pass over a region, as Tesseract's word table."""
    if engine == "rapidocr":
        return ocr_engine.boxes_to_data(ocr_engine.read_boxes(region))
    return pytesseract.image_to_data(
        region,
        config=f"--oem 3 --psm {psm}",
        output_type=Output.DICT,
    )


def _ocr_failure(path: Path, exc: Exception) -> OcrError:
    if type(exc).__name__ == "TesseractNotFoundError":
        return OcrError("front OCR requires the Tesseract executable; install tesseract-ocr")
    return OcrError(f"failed to OCR {path}: {exc}")


def read_front_details(image_path: str | Path, *, engine: str | None = None) -> FrontOcrResult:
    """Read likely front-side fields locally.

    ``engine`` is ``rapidocr`` or ``tesseract``; left out, ``IDV_OCR_ENGINE``
    decides, and by default RapidOCR is used when it is installed.
    """
    try:
        engine = ocr_engine.resolve(engine)
    except ocr_engine.OcrEngineError as exc:
        raise OcrError(str(exc)) from exc
    if engine == "tesseract" and pytesseract is None:
        raise OcrError(
            "front OCR requires pytesseract; install project requirements"
        ) from _IMPORT_ERROR
    path = Path(image_path)
    if not path.is_file():
        raise OcrError(f"front image not found: {path}")
    if path.suffix.casefold() == ".pdf":
        try:
            from aamva_pdf417.document import render_pdf_pages
        except OSError as exc:
            raise OcrError(str(exc)) from exc
        with TemporaryDirectory() as temporary:
            pages = render_pdf_pages(path, temporary, dpi=300)
            candidates: list[FrontOcrResult] = []
            for page in pages:
                try:
                    candidates.append(read_front_details(page, engine=engine))
                except OcrError:
                    continue
            if not candidates:
                raise OcrError(f"failed to OCR PDF: {path}")
            return max(
                candidates,
                key=lambda result: (
                    len(result.fields),
                    sum(result.confidences.values()),
                ),
            )
    try:
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            if max(image.size) < 2200:
                image = image.resize(
                    (image.width * 2, image.height * 2),
                    Image.Resampling.LANCZOS,
                )
            regions = [image]
            if image.width / image.height > 2.3:
                midpoint = image.width // 2
                regions = [
                    image.crop((0, 0, midpoint, image.height)),
                    image.crop((midpoint, 0, image.width, image.height)),
                ]
            elif engine == "tesseract":
                # Crops help Tesseract's page segmentation. RapidOCR finds
                # each run of text itself, so it reads the whole picture.
                regions.extend(
                    [
                        image.crop(
                            (
                                int(image.width * 0.08),
                                int(image.height * 0.18),
                                int(image.width * 0.92),
                                int(image.height * 0.98),
                            )
                        ),
                        image.crop(
                            (
                                int(image.width * 0.12),
                                int(image.height * 0.42),
                                int(image.width * 0.88),
                                int(image.height * 0.98),
                            )
                        ),
                    ]
                )
                if image.height / image.width > 1.3:
                    regions.append(
                        image.crop(
                            (
                                int(image.width * 0.04),
                                int(image.height * 0.04),
                                int(image.width * 0.96),
                                int(image.height * 0.57),
                            )
                        )
                    )
            if image.width / image.height <= 2.3:
                regions[1:1] = _enhanced_views(image)
            candidates = []
            for region in regions:
                data = _image_to_data(engine, region, 6)
                lines = _group_lines(data)
                fields, confidences = _extract_fields(lines)
                candidates.append((region, data, fields, confidences, lines))
            if engine == "tesseract" and image.height / image.width > 1.3:
                region = regions[-1]
                data = _image_to_data(engine, region, 11)
                lines = _group_lines(data)
                fields, confidences = _extract_fields(lines)
                candidates.append((region, data, fields, confidences, lines))
            region, data, fields, confidences, lines = max(
                candidates,
                key=lambda result: _front_field_score(result[2], result[3]),
            )
            if "date_of_birth" not in fields:
                date_result = _read_dob_from_label_region(region, data, engine)
                if date_result is not None:
                    fields["date_of_birth"], confidences["date_of_birth"] = date_result
    except Exception as exc:
        raise _ocr_failure(path, exc) from exc

    required = ("full_name", "license_number", "date_of_birth", "expiration_date")
    if engine == "tesseract" and not all(field in fields for field in required):
        try:
            fallback = _image_to_data(engine, region, 11)
            fallback_lines = _group_lines(fallback)
            fallback_fields, fallback_confidences = _extract_fields(fallback_lines)
            for key, value in fallback_fields.items():
                if key not in fields:
                    fields[key] = value
                    confidences[key] = fallback_confidences[key]
        except Exception as exc:
            raise _ocr_failure(path, exc) from exc
    missing = [field for field in required if field not in fields]
    warnings = []
    if missing:
        warnings.append("OCR could not confidently locate: " + ", ".join(missing))
    readings = [(fields, confidences)] + [
        (candidate_fields, candidate_confidences)
        for _, _, candidate_fields, candidate_confidences, _ in candidates
        if candidate_fields is not fields
    ]
    fields, confidences, contested = _vote_on_fields(readings)
    # A pass that found only one half of a name leaves its working key behind.
    for key in [key for key in fields if key.startswith("_")]:
        fields.pop(key)
        confidences.pop(key, None)
    missing = [field for field in required if field not in fields]
    warnings = []
    if missing:
        warnings.append("OCR could not confidently locate: " + ", ".join(missing))
    return FrontOcrResult(
        fields=fields,
        confidences=confidences,
        raw_text="\n".join(line.text for line in lines),
        warnings=tuple(warnings),
        contested=contested,
    )


_DATE_FIELDS = ("date_of_birth", "expiration_date", "issue_date")


def _enhanced_views(image: Image.Image) -> list[Image.Image]:
    """Two more looks at the same picture, for a second opinion per field.

    One raises contrast and sharpens. The other smooths noise at a smaller
    size. A character that is misread tends to be misread differently in
    each, which is what ``_vote_on_fields`` relies on.
    """
    gray = ImageOps.grayscale(image)
    sharpened = ImageOps.autocontrast(gray, cutoff=1).filter(
        ImageFilter.UnsharpMask(radius=2, percent=150, threshold=3)
    )
    smoothed = ImageOps.autocontrast(
        gray.filter(ImageFilter.MedianFilter(3)).resize(
            (max(1, round(image.width * 0.75)), max(1, round(image.height * 0.75))),
            Image.Resampling.LANCZOS,
        ),
        cutoff=1,
    )
    return [sharpened.convert("RGB"), smoothed.convert("RGB")]


def _vote_on_fields(
    readings: list[tuple[dict[str, str], dict[str, float]]],
) -> tuple[dict[str, str], dict[str, float], tuple[str, ...]]:
    """Pick each field's value by vote and list the fields that disagreed.

    The value read most often wins; ties go to the higher confidence. A date
    that is not a real calendar date loses to one that is. A field is
    contested when the passes produced more than one distinct value, or when
    the only date read is not a real date. Contested fields are for review:
    the comparison reports them as ``low_confidence``, never as a mismatch.
    """
    fields: dict[str, str] = {}
    confidences: dict[str, float] = {}
    contested: list[str] = []
    keys = dict.fromkeys(key for reading, _ in readings for key in reading)
    for key in keys:
        votes: dict[str, list[tuple[str, float]]] = {}
        for reading, reading_confidences in readings:
            if key in reading:
                compact = re.sub(r"[^A-Z0-9]", "", reading[key].upper())
                votes.setdefault(compact, []).append(
                    (reading[key], reading_confidences.get(key, 0.0))
                )
        if key in _DATE_FIELDS:
            plausible = {
                compact: seen
                for compact, seen in votes.items()
                if _is_plausible_date(seen[0][0])
            }
            if not plausible:
                contested.append(key)
            elif len(plausible) < len(votes):
                votes = plausible
        winner = max(
            votes.values(),
            key=lambda seen: (len(seen), max(score for _, score in seen)),
        )
        fields[key], confidences[key] = max(winner, key=lambda item: item[1])
        if len(votes) > 1 and key not in contested and not key.startswith("_"):
            contested.append(key)
    return fields, confidences, tuple(contested)


def _is_plausible_date(value: str) -> bool:
    stripped = value.strip()
    iso_match = re.fullmatch(r"(\d{4})[./-](\d{1,2})[./-](\d{1,2})", stripped)
    if iso_match:
        year, month, day = (int(part) for part in iso_match.groups())
        try:
            parsed = date(year, month, day)
        except ValueError:
            return False
        return 1900 <= parsed.year <= 2100
    dotted_match = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", stripped)
    if dotted_match:
        day, month, year = (int(part) for part in dotted_match.groups())
        try:
            parsed = date(year, month, day)
        except ValueError:
            return False
        return 1900 <= parsed.year <= 2100
    digits = re.sub(r"\D", "", _clean_date(value))
    if len(digits) != 8:
        return True
    for year, month, day in (
        (int(digits[4:]), int(digits[:2]), int(digits[2:4])),
        (int(digits[:4]), int(digits[4:6]), int(digits[6:])),
    ):
        try:
            parsed = date(year, month, day)
        except ValueError:
            continue
        if 1900 <= parsed.year <= 2100:
            return True
    return False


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


def _front_field_score(
    fields: dict[str, str],
    confidences: dict[str, float],
) -> tuple[int, float]:
    front_fields = {
        "full_name",
        "license_number",
        "date_of_birth",
        "expiration_date",
        "issue_date",
        "street",
        "city",
        "state",
        "postal_code",
        "sex",
        "height",
        "weight",
        "eye_color",
        "hair_color",
    }
    return (
        len(front_fields.intersection(fields)),
        sum(confidences.get(field, 0.0) for field in front_fields.intersection(fields)),
    )


def _read_dob_from_label_region(
    image: Image.Image,
    data: dict[str, list[object]],
    engine: str = "tesseract",
) -> tuple[str, float] | None:
    for index, value in enumerate(data["text"]):
        if not re.fullmatch(r"(?:3)?DOB|BIRTH", str(value).strip(), re.IGNORECASE):
            continue
        left = int(data["left"][index])
        top = int(data["top"][index])
        width = int(data["width"][index])
        height = int(data["height"][index])
        crop = image.crop(
            (
                max(0, left - int(width * 1.5)),
                max(0, top - height),
                image.width,
                min(image.height, top + height * 5),
            )
        )
        crop = crop.resize(
            (crop.width * 2, crop.height * 2),
            Image.Resampling.LANCZOS,
        )
        date_data = _image_to_data(engine, crop, 6)
        candidates: list[tuple[str, float]] = []
        for token, confidence in zip(date_data["text"], date_data["conf"]):
            match = _DATE.search(str(token))
            if match:
                try:
                    score = float(confidence)
                except (TypeError, ValueError):
                    score = 0.0
                if score >= 0:
                    candidates.append((_clean_date(match.group(0)), score))
        if candidates:
            return max(candidates, key=lambda candidate: candidate[1])
        return None
    return None


def _extract_fields(lines: list[_OcrLine]) -> tuple[dict[str, str], dict[str, float]]:
    fields: dict[str, str] = {}
    confidences: dict[str, float] = {}

    def add(key: str, value: str, confidence: float) -> None:
        value = " ".join(value.strip(" :#.,").split())
        if value and key not in fields:
            fields[key] = value
            confidences[key] = round(confidence, 1)

    for index, line in enumerate(lines):
        text = line.text
        match = re.search(
            r"\b(?:DOCUMENT\s*(?:NO|NUMBER|#)|"
            r"ID\s*(?:NO|NUMBER|#)|DOCUMENTO\s*(?:NO|NUMERO|NÚMERO)|"
            r"CURP|AADHAAR|AADHAR|LICENCE|LICENSE)\b"
            r"[^A-Z0-9]*([A-Z0-9-]{6,})",
            text,
            re.IGNORECASE,
        )
        if match:
            add("license_number", match.group(1), line.confidence)
        match = re.search(
            r"\b(?:DLN|DL\s*N?[O0]|DL\s*(?:NO|#)|LICENSE\s*(?:NO|NUMBER|#)|"
            r"4[dD]\s+NUMBER)\b"
            r"[^A-Z0-9]*"
            r"([A-Z0-9-]{6,})",
            text,
            re.IGNORECASE,
        )
        if match:
            add("license_number", match.group(1), line.confidence)
        if "license_number" not in fields:
            match = re.search(
                r"\b(?:4[dD]\s*)?(?:DL\s*(?:NO|N0|N[O0])\.?|DLN)\b"
                r"[^A-Z0-9]*([A-Z0-9-]{8,})",
                text,
                re.IGNORECASE,
            )
            if match:
                add("license_number", match.group(1), line.confidence)
        if "license_number" not in fields and re.search(
            r"(?:\b(?:DL|D[Ll]|NNO|N0|NO)\b|piN)",
            text,
            re.IGNORECASE,
        ):
            match = re.search(r"\b([A-Z0-9]{8,})\b", text)
            if match:
                add("license_number", match.group(1), line.confidence)

        match = re.search(r"\b1\s*[.):#-]?\s*([A-Z][A-Z' -]+)$", text, re.IGNORECASE)
        if match:
            add("_family_name", match.group(1), line.confidence)
        match = re.search(r"\b2\s*[.):#-]?\s*([A-Z][A-Z' -]+)$", text, re.IGNORECASE)
        if match:
            add("_given_name", match.group(1), line.confidence)
        match = re.search(
            r"\b(?:FULL\s*NAME|NAME)\b\s*[:#]?\s*([A-Z][A-Z' .-]+)$",
            text,
            re.IGNORECASE,
        )
        if match:
            add("full_name", match.group(1), line.confidence)
        match = re.search(
            r"\b(?:SURNAME|FAMILY\s*NAME|LAST\s*NAME|NACHNAME|APELLIDO\s+PATERNO)"
            r"\b\s*[:#]?\s*([A-Z][A-Z' -]+)$",
            text,
            re.IGNORECASE,
        )
        if match:
            add("_family_name", match.group(1), line.confidence)
        match = re.search(
            r"\b(?:GIVEN\s*NAME|FIRST\s*NAME|FORENAME|VORNAME|NOMBRE)"
            r"\b\s*[:#]?\s*([A-Z][A-Z' -]+)$",
            text,
            re.IGNORECASE,
        )
        if match:
            add("_given_name", match.group(1), line.confidence)

        dob_label = re.search(
            r"(?:^|[\s#])(?:3\s*)?(?:DOB|D0B|[P0]0B|BIRTH|"
            r"DATE\s+OF\s+BIRTH|GEBURTSDATUM|FECHA\s+DE\s+NACIMIENTO)\b",
            text,
            re.IGNORECASE,
        )
        if "date_of_birth" not in fields and dob_label:
            # The value follows its label. A row can hold another date first
            # ("4a ISS 08/04/2024 3 DOB 04/24/1999"); only when nothing
            # follows the label is an earlier date on the row taken.
            match = _DATE.search(text, dob_label.end()) or _DATE.search(text)
            if match:
                add("date_of_birth", match.group(0), line.confidence)
        elif "date_of_birth" not in fields:
            dob_label = re.search(r"\b3DOB\b", text, re.IGNORECASE)
            if dob_label:
                match = _DATE.search(text, dob_label.end())
                if match:
                    add("date_of_birth", _clean_date(match.group(0)), line.confidence)

        match = re.search(
            r"\b(?:EXP|EXE|EXPIRES?|EXPIR(?:Y|ED)|VALID\s+(?:UNTIL|THRU)|"
            r"GÜLTIG\s+BIS|GULTIG\s+BIS|VENCIMIENTO)\b",
            text,
            re.IGNORECASE,
        )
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
            elif index + 1 < len(lines):
                dates = _DATE.findall(lines[index + 1].text)
                if len(dates) >= 1:
                    add(
                        "expiration_date",
                        _clean_date(dates[-1]),
                        min(line.confidence, lines[index + 1].confidence),
                    )
                if len(dates) >= 2:
                    add(
                        "issue_date",
                        _clean_date(dates[0]),
                        min(line.confidence, lines[index + 1].confidence),
                    )

        match = re.search(
            r"\b(?:ISS|ISSUED|ISSUE|4A(?:ISS)?)\b",
            text,
            re.IGNORECASE,
        )
        if match and "issue_date" not in fields:
            issue_text = re.split(
                r"\b(?:4B|EXP|EXE|EXPIRES?)\b",
                text[match.end() :],
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0]
            date_match = _DATE.search(issue_text)
            if date_match:
                add("issue_date", _clean_date(date_match.group(0)), line.confidence)
            elif index + 1 < len(lines):
                next_text = lines[index + 1].text
                next_date = _DATE.search(next_text)
                if next_date and not re.search(
                    r"\b(?:4B|EXP|EXE|EXPIRES?)\b",
                    next_text,
                    re.IGNORECASE,
                ):
                    add(
                        "issue_date",
                        _clean_date(next_date.group(0)),
                        min(line.confidence, lines[index + 1].confidence),
                    )

        match = re.search(
            r"\b(?:SEX|GENDER|SEXO)\b\s*[:#]?\s*"
            r"(MALE|FEMALE|MASCULINO|FEMENINO|WEIBLICH|M[A-FX]?|F[A-FX]?|X)\b",
            text,
            re.IGNORECASE,
        )
        if match is None:
            match = re.search(
                r"\b[1Il]5\s*SEX\s*[:#]?\s*([MFX])\b",
                text,
                re.IGNORECASE,
            )
        if match:
            sex = match.group(1).upper()
            if sex in {"MALE", "MASCULINO", "MANNLICH", "HOMBRE"}:
                sex = "M"
            elif sex in {"FEMALE", "FEMENINO", "WEIBLICH", "MUJER"}:
                sex = "F"
            add("sex", sex, line.confidence)

        match = re.search(r"\bEYES?\b\s*[:#]?\s*([A-Z]{2,3})\b", text, re.IGNORECASE)
        if match:
            add("eye_color", match.group(1), line.confidence)
        match = re.search(r"\bHAIR\b\s*[:#]?\s*([A-Z]{2,3})\b", text, re.IGNORECASE)
        if match:
            add("hair_color", match.group(1), line.confidence)

        match = re.search(r"\b(?:HGT|H[TG][T]? )\b\s*[:.]?\s*(.+)$", text, re.IGNORECASE)
        if match:
            height = re.search(
                r"\d\s*['’°]\s*[- ]?\s*\d{1,2}\s*\"?",
                match.group(1),
            )
            if height:
                add("height", height.group(0), line.confidence)
        match = re.search(r"\bWGT\b\s*[:.]?\s*(\d{2,3})\s*(?:lb|lbs)?", text, re.IGNORECASE)
        if match:
            add("weight", match.group(1), line.confidence)
        if index + 1 < len(lines):
            next_text = lines[index + 1].text
            next_confidence = min(line.confidence, lines[index + 1].confidence)
            if "sex" not in fields and re.search(
                r"\b[1Il]5\s*SEX\b",
                text,
                re.IGNORECASE,
            ):
                match = re.search(r"^[^A-Z0-9]*([MFX])\b", next_text, re.IGNORECASE)
                if match:
                    add("sex", match.group(1), next_confidence)
            if "height" not in fields and re.search(
                r"\b[1Il]6\s*(?:HGT|[HTG]{2,3})\b",
                text,
                re.IGNORECASE,
            ):
                match = re.search(
                    r"\d\s*['’°]\s*[- ]?\s*\d{1,2}\s*\"?",
                    next_text,
                )
                if match:
                    add("height", match.group(0), next_confidence)
            if "weight" not in fields and re.search(
                r"\b[1Il]7\s*(?:WGT|W[EG][TG])\b",
                text,
                re.IGNORECASE,
            ):
                weight_match = re.search(
                    r"\d\s*['’°]\s*[- ]?\s*\d{1,2}\s*\"?",
                    next_text,
                )
                value_start = weight_match.end() if weight_match else 0
                match = re.search(
                    r"\b(\d{2,3})\s*(?:lb|lbs)?",
                    next_text[value_start:],
                    re.IGNORECASE,
                )
                if match:
                    add("weight", match.group(1), next_confidence)
            if "eye_color" not in fields and re.search(
                r"\b[1Il]8\s*S?\s*EYES?\b",
                text,
                re.IGNORECASE,
            ):
                matches = re.findall(r"\b([A-Z]{3})\b", next_text, re.IGNORECASE)
                if matches:
                    add("eye_color", matches[-1], next_confidence)

        address_match = re.search(
            r"\b([A-Z]{2})\s+(\d{5}(?:[- ]?\d{4})?)\b", text, re.IGNORECASE
        )
        if address_match:
            add("state", address_match.group(1), line.confidence)
            add("postal_code", address_match.group(2), line.confidence)
            city = text[: address_match.start()].strip(" ,")
            city = re.sub(r"^[A-Z]\s+", "", city, count=1, flags=re.IGNORECASE)
            if re.fullmatch(r"[A-Z][A-Z' -]*", city.strip(), re.IGNORECASE):
                city = city.strip()
                add("city", city, line.confidence)

        street_match = re.search(r"\b(?:8\s+)?(\d{1,6}\s+.+)$", text)
        if "street" not in fields and street_match:
            street = street_match.group(1).strip(" =|_-\u2014.,'")
            street_suffix = re.search(
                r"\b(?:STREET|ST\.?|AVENUE|AVE\.?|ROAD|RD\.?|DRIVE|DR\.?|"
                r"BOULEVARD|BLVD\.?|LANE|LN\.?|WAY)\b",
                street,
                re.IGNORECASE,
            )
            if street_suffix:
                street = street[: street_suffix.end()].strip(" .")
            if re.search(
                r"\b(?:ST|STREET|AVE|AVENUE|RD|ROAD|DR|DRIVE|BLVD|BOULEVARD|LANE|LN|WAY)\b",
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
    return fields, confidences


def _clean_date(value: str) -> str:
    cleaned = re.sub(r"[OQ]", "0", value.upper())
    if cleaned.count("/") + cleaned.count("-") == 1:
        digits = re.sub(r"\D", "", cleaned)
        if len(digits) == 8:
            return f"{digits[:2]}/{digits[2:4]}/{digits[4:]}"
    return cleaned
