"""Find, read and validate ICAO 9303 machine readable zones (MRZ).

US passports (TD3), passport cards (TD1) and Enhanced Driver's Licenses carry an
MRZ. Most US licences do not, so ``find_mrz_lines`` and ``read_mrz`` return
``None`` when nothing MRZ-like is present instead of raising.

Field positions follow ICAO Doc 9303 part 4 (TD3), part 5 (TD1) and part 6 (TD2).
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps

__all__ = [
    "MrzError",
    "MrzResult",
    "check_digit",
    "find_mrz_lines",
    "parse_mrz",
    "read_mrz",
]

FILLER = "<"
_WEIGHTS = (7, 3, 1)
_MRZ_CHARS = re.compile(r"[^A-Z0-9<]")

# (number of lines, line length) for each format.
_SHAPES: dict[str, tuple[int, int]] = {"TD1": (3, 30), "TD2": (2, 36), "TD3": (2, 44)}

# Conservative OCR confusions, applied only where the format fixes the character class.
_TO_DIGIT = str.maketrans("OQDILZSBG", "001112586")
_TO_ALPHA = str.maketrans("01258", "OIZSB")

# Spans per format: (line index, start, end) using Python slice offsets.
_Span = tuple[int, int, int]
_NUMERIC_SPANS: dict[str, tuple[_Span, ...]] = {
    # TD1: line 1 position 15 is a check digit, or "<" for a long document number.
    "TD1": ((0, 14, 15), (1, 0, 7), (1, 8, 15), (1, 29, 30)),
    "TD2": ((1, 9, 10), (1, 13, 20), (1, 21, 28), (1, 35, 36)),
    "TD3": ((1, 9, 10), (1, 13, 20), (1, 21, 28), (1, 42, 44)),
}
_ALPHA_SPANS: dict[str, tuple[_Span, ...]] = {
    "TD1": ((0, 0, 5), (1, 7, 8), (1, 15, 18), (2, 0, 30)),
    "TD2": ((0, 0, 36), (1, 10, 13), (1, 20, 21)),
    "TD3": ((0, 0, 44), (1, 10, 13), (1, 20, 21)),
}

_TESSERACT_FALLBACK = "/opt/homebrew/bin/tesseract"
_TESSERACT_CONFIG = (
    "--psm 6 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789<"
)


class MrzError(ValueError):
    """Raised when input does not have the shape of an MRZ."""


@dataclass(frozen=True)
class MrzResult:
    format: str
    lines: tuple[str, ...]
    document_code: str
    issuing_state: str
    surname: str
    given_names: str
    document_number: str
    nationality: str
    date_of_birth: str | None
    sex: str
    expiration_date: str | None
    optional_data: str
    check_digits: dict[str, bool]

    @property
    def valid(self) -> bool:
        return all(self.check_digits.values())


def _char_value(char: str) -> int:
    if char.isdigit():
        return int(char)
    if "A" <= char <= "Z":
        return ord(char) - ord("A") + 10
    if char == FILLER:
        return 0
    raise MrzError(f"character {char!r} is not allowed in an MRZ")


def check_digit(data: str) -> str:
    """ICAO 9303 check digit: weights 7-3-1, "<" = 0, A=10 .. Z=35, sum mod 10."""
    total = sum(_char_value(c) * _WEIGHTS[i % 3] for i, c in enumerate(data))
    return str(total % 10)


def _check(data: str, digit: str) -> bool:
    """A "<" check character is accepted only for an all-filler (empty) field."""
    if digit == FILLER:
        return set(data) <= {FILLER}
    return check_digit(data) == digit


def _repair(lines: list[str], fmt: str) -> list[str]:
    """Fix OCR letter/digit swaps by position only; check digits play no part."""
    chars = [list(line) for line in lines]
    for spans, table in ((_NUMERIC_SPANS[fmt], _TO_DIGIT), (_ALPHA_SPANS[fmt], _TO_ALPHA)):
        for line, start, end in spans:
            for i in range(start, end):
                chars[line][i] = chars[line][i].translate(table)
    return ["".join(c) for c in chars]


def _yymmdd(field: str) -> tuple[int, int, int] | None:
    if not (len(field) == 6 and field.isdigit()):
        return None
    return int(field[:2]), int(field[2:4]), int(field[4:])


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _birth_date(field: str, today: date) -> str | None:
    """Two-digit year in today's century, minus 100 years if that is in the future."""
    parts = _yymmdd(field)
    if parts is None:
        return None
    yy, month, day = parts
    year = today.year - today.year % 100 + yy
    if (year, month, day) > (today.year, today.month, today.day):
        year -= 100
    parsed = _safe_date(year, month, day)
    return parsed.isoformat() if parsed else None


def _expiry_date(field: str, today: date) -> str | None:
    """Two-digit year mapped into the window [today - 40 years, today + 60 years].

    In 2026 that reads 00-86 as 2000-2086 and 87-99 as 1987-1999. Documents are
    issued for at most about ten years, so the wide future margin is only for
    unusual long-validity documents; the past margin keeps old expired documents
    in the previous century.
    """
    parts = _yymmdd(field)
    if parts is None:
        return None
    yy, month, day = parts
    year = today.year - today.year % 100 + yy
    if year > today.year + 60:
        year -= 100
    elif year < today.year - 40:
        year += 100
    parsed = _safe_date(year, month, day)
    return parsed.isoformat() if parsed else None


# OCR often reads the "<" filler at the end of the name field as "K". A
# trailing run of filler-separated K's with three or more K's in it is filler:
# a real name ends in a letter run, and an initial K is a single K.
_TRAILING_K_FILLER = re.compile(r"(?:<+K+)+<*$")


def _split_name(field: str) -> tuple[str, str]:
    run = _TRAILING_K_FILLER.search(field)
    if run and run.group().count("K") >= 3:
        field = field[: run.start()]
    surname, _, given = field.partition("<<")
    return _clean_name(surname), _clean_name(given)


def _clean_name(part: str) -> str:
    return " ".join(part.replace(FILLER, " ").split())


def _sex(char: str) -> str:
    return "X" if char == FILLER else char


def _strip(field: str) -> str:
    return field.strip(FILLER)


def _detect_format(lines: Sequence[str]) -> str:
    lengths = tuple(len(line) for line in lines)
    for fmt, (count, length) in _SHAPES.items():
        if lengths == (length,) * count:
            return fmt
    raise MrzError(
        f"expected 3x30 (TD1), 2x36 (TD2) or 2x44 (TD3) characters, got lengths {lengths}"
    )


def parse_mrz(lines: Sequence[str], today: date | None = None) -> MrzResult:
    """Parse 2 or 3 MRZ lines, repair OCR swaps by position, and verify check digits.

    ``today`` anchors the two-digit year rules (defaults to ``date.today()``).
    Raises ``MrzError`` if the lines do not have a TD1, TD2 or TD3 shape.
    """
    if isinstance(lines, str):
        raise MrzError("pass a sequence of lines, not a single string")
    cleaned = [re.sub(r"\s", "", line).upper() for line in lines]
    fmt = _detect_format(cleaned)
    for line in cleaned:
        if bad := _MRZ_CHARS.search(line):
            raise MrzError(f"character {bad.group()!r} is not allowed in an MRZ")
    repaired = _repair(cleaned, fmt)
    today = today or date.today()
    if fmt == "TD1":
        return _parse_td1(repaired, today)
    return _parse_td2_td3(repaired, fmt, today)


def _parse_td1(lines: list[str], today: date) -> MrzResult:
    l1, l2, l3 = lines
    number, number_check, optional_1 = l1[5:14], l1[14], l1[15:30]
    if number_check == FILLER and optional_1[0] != FILLER:
        # Long document number (ICAO 9303-5 note j): the number continues into the
        # optional data and its check digit is the last character before the filler.
        extension = optional_1.split(FILLER, 1)[0]
        number += extension[:-1]
        number_check = extension[-1]
        optional_1 = optional_1[len(extension) :]
    surname, given = _split_name(l3)
    optional = " ".join(part for part in (_strip(optional_1), _strip(l2[18:29])) if part)
    return MrzResult(
        format="TD1",
        lines=tuple(lines),
        document_code=_strip(l1[0:2]),
        issuing_state=_strip(l1[2:5]),
        surname=surname,
        given_names=given,
        document_number=_strip(number),
        nationality=_strip(l2[15:18]),
        date_of_birth=_birth_date(l2[0:6], today),
        sex=_sex(l2[7]),
        expiration_date=_expiry_date(l2[8:14], today),
        optional_data=optional,
        check_digits={
            "document_number": _check(number, number_check),
            "date_of_birth": _check(l2[0:6], l2[6]),
            "expiration_date": _check(l2[8:14], l2[14]),
            "composite": _check(l1[5:30] + l2[0:7] + l2[8:15] + l2[18:29], l2[29]),
        },
    )


def _parse_td2_td3(lines: list[str], fmt: str, today: date) -> MrzResult:
    l1, l2 = lines
    # TD3 line 2 ends with optional data (28-41), its check digit (42) and the
    # composite (43); TD2 has optional data 28-34 and the composite at 35.
    optional_end = 42 if fmt == "TD3" else 35
    composite_at = len(l2) - 1
    surname, given = _split_name(l1[5:])
    checks = {
        "document_number": _check(l2[0:9], l2[9]),
        "date_of_birth": _check(l2[13:19], l2[19]),
        "expiration_date": _check(l2[21:27], l2[27]),
        "composite": _check(l2[0:10] + l2[13:20] + l2[21:composite_at], l2[composite_at]),
    }
    if fmt == "TD3":
        checks["optional_data"] = _check(l2[28:42], l2[42])
    return MrzResult(
        format=fmt,
        lines=tuple(lines),
        document_code=_strip(l1[0:2]),
        issuing_state=_strip(l1[2:5]),
        surname=surname,
        given_names=given,
        document_number=_strip(l2[0:9]),
        nationality=_strip(l2[10:13]),
        date_of_birth=_birth_date(l2[13:19], today),
        sex=_sex(l2[20]),
        expiration_date=_expiry_date(l2[21:27], today),
        optional_data=_strip(l2[28:optional_end]),
        check_digits=checks,
    )


def _normalise_line(raw: str) -> str:
    text = raw.upper().replace("«", FILLER).replace("‹", FILLER)
    text = re.sub(r"\s", "", text)
    return _MRZ_CHARS.sub("", text)


def _fit(line: str, length: int) -> str:
    return line[:length].ljust(length, FILLER)


# First line must open with a plausible document code and a 3-character state.
_FIRST_LINE = re.compile(r"^[ACIPV][A-Z0-9<][A-Z<]{3}")


def find_mrz_lines(text: str) -> tuple[str, ...] | None:
    """Pull 2 or 3 consecutive MRZ-like lines out of noisy OCR text.

    Every line in the window must be within 2 characters of the same format
    length (30, 36 or 44); such lines are padded with "<" or trimmed at the end.
    The window must contain "<<" and its first line must begin like an MRZ
    (document code then issuing state), which rejects ordinary address blocks.
    When several windows qualify, the lowest one on the page wins, since the
    MRZ is printed at the bottom of the document.
    """
    lines = [line for line in (_normalise_line(raw) for raw in text.splitlines()) if line]
    candidates: list[tuple[int, tuple[str, ...]]] = []
    for count, length in _SHAPES.values():
        for start in range(len(lines) - count + 1):
            window = lines[start : start + count]
            if not all(abs(len(line) - length) <= 2 for line in window):
                continue
            fitted = tuple(_fit(line, length) for line in window)
            if any("<<" in line for line in fitted) and _FIRST_LINE.match(fitted[0]):
                candidates.append((start, fitted))
    return max(candidates)[1] if candidates else None


def mrz_from_texts(texts: Sequence[str], today: date | None = None) -> MrzResult | None:
    """Parse an MRZ out of text another OCR engine already read.

    Returns the first candidate whose check digits all pass, else ``None``:
    a second engine is only trusted when its read is self-consistent.
    """
    for text in texts:
        lines = find_mrz_lines(text)
        if not lines:
            continue
        try:
            result = parse_mrz(lines, today=today)
        except MrzError:
            continue
        if result.valid:
            return result
    return None


def _ocr_variants(image: Image.Image) -> Iterator[Image.Image]:
    """Full image and bottom 45%, each as-is and as an enhanced 2x upscale."""
    width, height = image.size
    bottom = image.crop((0, int(height * 0.55), width, height))
    for region in (image, bottom):
        yield region
        gray = ImageOps.grayscale(region)
        big = gray.resize((gray.width * 2, gray.height * 2), Image.Resampling.LANCZOS)
        yield ImageOps.autocontrast(big).filter(
            ImageFilter.UnsharpMask(radius=2, percent=80, threshold=3)
        )


def read_mrz(image_path: str | Path, today: date | None = None) -> MrzResult | None:
    """OCR an image, find an MRZ and parse it.

    Returns the first candidate whose check digits all pass, otherwise the
    candidate with the most passing check digits, or ``None`` when nothing
    MRZ-like is found or Tesseract is unavailable. Rotations are tried only if
    the upright pass finds no MRZ at all.
    """
    try:
        import pytesseract
    except ImportError:
        return None

    if shutil.which(pytesseract.pytesseract.tesseract_cmd) is None:
        if not Path(_TESSERACT_FALLBACK).exists():
            return None
        pytesseract.pytesseract.tesseract_cmd = _TESSERACT_FALLBACK

    with Image.open(image_path) as opened:
        image = ImageOps.exif_transpose(opened).convert("RGB")

    best: MrzResult | None = None
    for angle in (0, 90, 180, 270):
        if angle and best is not None:
            break
        rotated = image.rotate(angle, expand=True) if angle else image
        for variant in _ocr_variants(rotated):
            try:
                text = pytesseract.image_to_string(variant, lang="eng", config=_TESSERACT_CONFIG)
            except pytesseract.TesseractNotFoundError:
                return None
            lines = find_mrz_lines(text)
            if lines is None:
                continue
            result = parse_mrz(lines, today=today)
            if result.valid:
                return result
            if best is None or _passed(result) > _passed(best):
                best = result
    return best


def _passed(result: MrzResult) -> int:
    return sum(result.check_digits.values())
