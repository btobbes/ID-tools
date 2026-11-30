"""Compare OCR-readable front fields with fields decoded from a PDF417 symbol."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Collection, Mapping

from aamva_pdf417.aamva import AamvaError, parse_payload
from aamva_pdf417.iin import ISSUERS, Issuer, jurisdiction_for_iin

OCR_REVIEW_THRESHOLD = 40.0
_LEGACY_HEADER = re.compile(
    r"^@\n(?P<record_separator>\x1c)\r(?P<file_type>AAMVA)"
    r"(?P<iin>\d{6})(?P<aamva_version>\d{2})(?P<jurisdiction_version>\d{2})"
    r"(?P<subfile_type>DL|ID)(?P<offset>\d{4})(?P<length>\d{4})",
    re.DOTALL,
)
_ELEMENT = re.compile(r"^([A-Z]{3})(.*)$")
_DATE_ELEMENTS = {"DBA": "expiration_date", "DBB": "date_of_birth", "DBD": "issue_date"}
_FIELD_ELEMENTS = {
    "license_number": ("DAQ",),
    "street": ("DAG",),
    "city": ("DAI",),
    "state": ("DAJ",),
    "postal_code": ("DAK",),
    "sex": ("DBC",),
    "height": ("DAU",),
    "eye_color": ("DAY",),
    "hair_color": ("DAZ",),
    "weight": ("DAW",),
}
_STATE_CODES = {
    issuer.name.casefold(): issuer.abbreviation.upper()
    for issuer in ISSUERS
    if issuer.country == "USA" and issuer.abbreviation
}
_STATE_CODES.update({code.casefold(): code for code in _STATE_CODES.values()})
# A mandatory element with no value is encoded as NONE; some issuers use UNAVL.
_EMPTY_VALUES = {"NONE", "UNAVL", "UNAVAILABLE"}
# Eye and hair colours are encoded with ANSI D-20 codes; fronts may print words.
_COLOUR_CODES = {
    "BLACK": "BLK",
    "BLUE": "BLU",
    "BROWN": "BRO",
    "GRAY": "GRY",
    "GREY": "GRY",
    "GREEN": "GRN",
    "HAZEL": "HAZ",
    "MAROON": "MAR",
    "PINK": "PNK",
    "DICHROMATIC": "DIC",
    "UNKNOWN": "UNK",
    "BALD": "BAL",
    "BLOND": "BLN",
    "BLONDE": "BLN",
    "RED": "RED",
    "SANDY": "SDY",
    "WHITE": "WHI",
}


@dataclass(frozen=True)
class BarcodeSnapshot:
    """Fields recovered from a barcode, with format warnings kept separate."""

    iin: str | None
    file_type: str | None
    elements: tuple[tuple[str, str], ...]
    warnings: tuple[str, ...]
    standard_format: bool

    @property
    def issuer(self) -> Issuer | None:
        return jurisdiction_for_iin(self.iin) if self.iin is not None else None


@dataclass(frozen=True)
class FieldComparison:
    field: str
    front: str | None
    barcode: str | None
    status: str
    front_confidence: float | None = None


@dataclass(frozen=True)
class ComparisonReport:
    comparisons: tuple[FieldComparison, ...]
    warnings: tuple[str, ...]


def inspect_barcode_payload(payload: str | bytes) -> BarcodeSnapshot:
    """Read comparable fields without relaxing ``parse_payload`` validation.

    A narrowly recognized older/non-standard header can still be inspected,
    but it is reported as non-standard and is never rewritten or accepted by
    the standards parser.
    """
    try:
        record = parse_payload(payload)
    except AamvaError as strict_error:
        text = _payload_text(payload)
        match = _LEGACY_HEADER.match(text)
        if match is None:
            raise strict_error
        return _inspect_legacy_payload(text, match)

    return BarcodeSnapshot(
        iin=record.header.iin,
        file_type=record.header.file_type,
        elements=record.elements,
        warnings=record.warnings,
        standard_format=True,
    )


def compare_front_fields(
    front_fields: Mapping[str, str],
    barcode: BarcodeSnapshot,
    front_confidences: Mapping[str, float] | None = None,
    contested_fields: Collection[str] = (),
) -> ComparisonReport:
    """Compare fields using conservative, field-specific normalization.

    ``contested_fields`` names front fields whose OCR passes disagreed. A
    mismatch on one of them is reported as ``low_confidence`` for review,
    because the OCR value is not reliable enough to call the card wrong. A
    contested field is never upgraded to ``match``.
    """
    barcode_fields = _canonical_barcode_fields(barcode)
    confidences = front_confidences or {}
    comparisons: list[FieldComparison] = []
    for field in (
        "license_number",
        "full_name",
        "date_of_birth",
        "expiration_date",
        "issue_date",
        "street",
        "city",
        "state",
        "postal_code",
        "sex",
        "height",
        "eye_color",
        "hair_color",
        "weight",
    ):
        front = _clean(front_fields.get(field))
        back = _clean(barcode_fields.get(field))
        confidence = confidences.get(field)
        status = _comparison_status(field, front, back)
        if (
            status != "unavailable"
            and confidence is not None
            and confidence < OCR_REVIEW_THRESHOLD
        ):
            status = "low_confidence"
        if status == "mismatch" and field in contested_fields:
            status = "low_confidence"
        comparisons.append(
            FieldComparison(field, front, back, status, confidence)
        )

    issuer = barcode.issuer
    front_state = _clean(front_fields.get("state"))
    if issuer is not None and issuer.abbreviation and front_state:
        issuer_state = issuer.abbreviation
        confidence = confidences.get("state")
        status = _comparison_status("state", front_state, issuer_state)
        if (
            status != "unavailable"
            and confidence is not None
            and confidence < OCR_REVIEW_THRESHOLD
        ):
            status = "low_confidence"
        comparisons.append(
            FieldComparison(
                "issuer_state",
                front_state,
                issuer_state,
                status,
                confidence,
            )
        )

    warnings = list(barcode.warnings)
    for field in contested_fields:
        warnings.append(
            f"OCR passes disagreed on {field}; review the image"
        )
    for field, confidence in confidences.items():
        if confidence < OCR_REVIEW_THRESHOLD:
            warnings.append(
                f"OCR confidence for {field} is low ({confidence:.1f}); review the image"
            )
    elements = dict(barcode.elements)
    if issuer is not None and issuer.abbreviation:
        address_state = _clean(elements.get("DAJ"))
        if address_state and _normalize("state", address_state) != _normalize(
            "state", issuer.abbreviation
        ) and not any(
            warning.startswith(f"IIN {barcode.iin}") and "DAJ" in warning
            for warning in warnings
        ):
            warnings.append(
                f"IIN {barcode.iin} identifies {issuer.name} ({issuer.abbreviation}), "
                f"but barcode DAJ is {address_state}"
            )
    # Canadian issuers encode dates as CCYYMMDD, which is correct for them.
    us_dates = issuer is None or issuer.country != "Canada"
    for element_id in _DATE_ELEMENTS:
        value = elements.get(element_id, "")
        if us_dates and _is_year_first_date(value):
            warnings.append(
                f"{element_id} is encoded as YYYYMMDD; the AAMVA date format is MMDDCCYY"
            )
    return ComparisonReport(tuple(comparisons), tuple(dict.fromkeys(warnings)))


def _inspect_legacy_payload(text: str, match: re.Match[str]) -> BarcodeSnapshot:
    iin = match.group("iin")
    file_type = match.group("file_type")
    offset = int(match.group("offset"))
    length = int(match.group("length"))
    warnings = [
        f"non-standard barcode header: file type is {file_type!r}, expected 'ANSI '",
        "non-standard barcode header: standard 2-digit subfile-entry count is absent",
    ]
    record_separator = match.group("record_separator")
    if record_separator != "\x1e":
        warnings.append(
            f"non-standard record separator: 0x{ord(record_separator):02X}, expected 0x1E"
        )
    if offset + length > len(text):
        warnings.append(
            f"DL designator points at bytes {offset}:{offset + length}, "
            f"outside the {len(text)}-byte payload"
        )
    if offset > len(text):
        body = ""
    else:
        body = text[offset : min(offset + length, len(text))]
    elements: list[tuple[str, str]] = []
    for line in body.split("\n"):
        line = line.rstrip("\r")
        if not line:
            continue
        element_match = _ELEMENT.match(line)
        if element_match is None:
            warnings.append(f"could not parse barcode data line {line!r}")
            continue
        elements.append((element_match.group(1), element_match.group(2)))
    if not elements:
        raise AamvaError("non-standard barcode header found, but no data elements were recoverable")
    return BarcodeSnapshot(
        iin=iin,
        file_type=file_type,
        elements=tuple(elements),
        warnings=tuple(warnings),
        standard_format=False,
    )


def _canonical_barcode_fields(barcode: BarcodeSnapshot) -> dict[str, str]:
    elements = {
        element_id: value
        for element_id, value in barcode.elements
        if value.strip().upper() not in _EMPTY_VALUES
    }
    fields = {
        field: elements[element_ids[0]]
        for field, element_ids in _FIELD_ELEMENTS.items()
        if elements.get(element_ids[0])
    }
    for element_id, field in _DATE_ELEMENTS.items():
        if elements.get(element_id):
            fields[field] = elements[element_id]
    if elements.get("DAA"):
        fields["full_name"] = _daa_display_order(elements["DAA"])
    else:
        name_parts = [
            elements[element_id]
            for element_id in ("DAC", "DAD", "DCS")
            if elements.get(element_id)
        ]
        if name_parts:
            fields["full_name"] = " ".join(name_parts)
    return fields


def _comparison_status(field: str, front: str | None, back: str | None) -> str:
    if not front or not back:
        return "unavailable"
    normalized_front = _normalize(field, front)
    normalized_back = _normalize(field, back)
    if normalized_front == normalized_back:
        return "match"
    if field == "street":
        if _missing_one_leading_digit(normalized_front, normalized_back):
            return "partial_match"
    if field == "full_name" and _omits_middle_names(front, back):
        return "partial_match"
    if field == "city" and _is_partial_word_sequence(front, back):
        return "partial_match"
    if field == "postal_code":
        if normalized_front[:5] == normalized_back[:5] and len(normalized_front) >= 5:
            return "partial_match"
    if field == "license_number":
        if _missing_one_leading_letter(normalized_front, normalized_back):
            return "partial_match"
        if _differs_only_by_ocr_lookalikes(normalized_front, normalized_back):
            return "partial_match"
    return "mismatch"


def _normalize(field: str, value: str) -> str:
    if field in _DATE_ELEMENTS.values():
        return _normalize_date(value)
    if field == "state":
        return _STATE_CODES.get(value.strip().casefold(), _compact(value))
    if field == "height":
        match = re.search(r"(\d)\s*['’°]\s*[- ]?\s*(\d{1,2})", value)
        if match:
            return str(int(match.group(1)) * 12 + int(match.group(2)))
        match = re.fullmatch(r"([3-8])(\d{2})", value.strip())
        if match and int(match.group(2)) <= 11:
            return str(int(match.group(1)) * 12 + int(match.group(2)))
        match = re.search(r"(\d{2,3})\s*(?:IN|INCH|INCHES)?", value, re.IGNORECASE)
        if match:
            return str(int(match.group(1)))
    if field == "sex":
        normalized = _compact(value)
        return {
            "1": "M",
            "M": "M",
            "MALE": "M",
            "MASCULINO": "M",
            "HOMBRE": "M",
            "MANNLICH": "M",
            "2": "F",
            "F": "F",
            "FEMALE": "F",
            "FEMENINO": "F",
            "MUJER": "F",
            "WEIBLICH": "F",
            "9": "X",
            "X": "X",
        }.get(normalized, normalized)
    if field == "weight":
        match = re.search(r"\d+", value)
        if match:
            return str(int(match.group(0)))
    if field in ("eye_color", "hair_color"):
        compact = _compact(value)
        return _COLOUR_CODES.get(compact, compact)
    if field == "postal_code":
        digits = re.sub(r"\D", "", value)
        if len(digits) == 9 and digits[5:] == "0000":
            # 0000 in the +4 positions means no +4 code was recorded.
            return digits[:5]
        if len(digits) == 9:
            return f"{digits[:5]}-{digits[5:]}"
        if len(digits) == 5:
            return digits
    return _compact(value)


def _normalize_date(value: str) -> str:
    stripped = value.strip()
    iso_match = re.fullmatch(r"(\d{4})[./-](\d{1,2})[./-](\d{1,2})", stripped)
    if iso_match:
        year, month, day = (int(part) for part in iso_match.groups())
    else:
        dotted_match = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", stripped)
        if dotted_match:
            day, month, year = (int(part) for part in dotted_match.groups())
        else:
            separated_match = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", stripped)
            if separated_match:
                month, day, year = (int(part) for part in separated_match.groups())
            else:
                compact_match = re.fullmatch(r"\d{8}", re.sub(r"\D", "", stripped))
                if compact_match is None:
                    return _compact(value)
                digits = compact_match.group(0)
                if digits[:2] in {"19", "20"}:
                    year, month, day = int(digits[:4]), int(digits[4:6]), int(digits[6:8])
                else:
                    month, day, year = int(digits[:2]), int(digits[2:4]), int(digits[4:8])
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        # Not a calendar date (an OCR misread such as 49/12/2020): compare the digits.
        return re.sub(r"\D", "", stripped)


def _is_year_first_date(value: str) -> bool:
    stripped = value.strip()
    if re.fullmatch(r"\d{4}[./-]\d{1,2}[./-]\d{1,2}", stripped):
        return True
    digits = re.sub(r"\D", "", value)
    return len(digits) == 8 and digits[:2] in {"19", "20"}


def _missing_one_leading_letter(front: str, back: str) -> bool:
    return (
        len(front) == len(back) + 1
        and front[0].isalpha()
        and front[1:] == back
    ) or (
        len(back) == len(front) + 1
        and back[0].isalpha()
        and back[1:] == front
    )


_OCR_LOOKALIKE_GROUPS = ("0ODQ", "1ILT", "2Z", "5S", "6G", "8B")
_MAX_LOOKALIKE_DIFFERENCES = 2


def _differs_only_by_ocr_lookalikes(front: str, back: str) -> bool:
    """True when OCR could plausibly have misread one value as the other.

    Both values must be the same length and differ in at most two
    positions, each a pair of characters OCR commonly confuses, such as
    ``T`` and ``1``. The caller reports this for review, not as a match.
    """
    if len(front) != len(back):
        return False
    differences = [
        (a, b) for a, b in zip(front.upper(), back.upper()) if a != b
    ]
    if not 0 < len(differences) <= _MAX_LOOKALIKE_DIFFERENCES:
        return False
    return all(
        any(a in group and b in group for group in _OCR_LOOKALIKE_GROUPS)
        for a, b in differences
    )


def _missing_one_leading_digit(front: str, back: str) -> bool:
    if len(front) == len(back) + 1 and front[0].isdigit():
        return front[1:] == back
    if len(back) == len(front) + 1 and back[0].isdigit():
        return back[1:] == front
    return False


def _is_partial_word_sequence(front: str, back: str) -> bool:
    front_words, back_words = (
        re.sub(r"[^A-Z0-9 ]", " ", value.upper()).split()
        for value in (front, back)
    )
    shorter, longer = sorted((front_words, back_words), key=len)
    if not shorter or len("".join(shorter)) < 4:
        return False
    return any(
        longer[index : index + len(shorter)] == shorter
        for index in range(len(longer) - len(shorter) + 1)
    )


def _daa_display_order(value: str) -> str:
    """Reorder a comma-separated DAA name (LAST,FIRST,MIDDLE) as printed."""
    if "," not in value:
        return value
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if len(parts) < 2:
        return " ".join(parts)
    return " ".join(parts[1:] + parts[:1])


def _omits_middle_names(front: str, back: str) -> bool:
    """True when one name drops middle words but keeps the first and last."""
    front_words, back_words = (_compact_words(value) for value in (front, back))
    shorter, longer = sorted((front_words, back_words), key=len)
    if len(shorter) < 2 or len(shorter) == len(longer):
        return False
    if shorter[0] != longer[0] or shorter[-1] != longer[-1]:
        return False
    remaining = iter(longer[1:-1])
    return all(word in remaining for word in shorter[1:-1])


def _compact_words(value: str) -> list[str]:
    return re.sub(r"[^A-Z0-9 ]", " ", value.upper()).split()


def _compact(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


def _payload_text(payload: str | bytes) -> str:
    return payload.decode("iso-8859-1") if isinstance(payload, bytes) else payload
