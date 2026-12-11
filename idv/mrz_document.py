"""Checks for documents whose machine-readable data is an MRZ, not a PDF417.

Passports and most non-US identity cards carry an ICAO 9303 machine readable
zone and no AAMVA barcode. For those, "barcode could not be read" is not a
finding: there is no barcode to read. The MRZ takes the barcode's place as
the encoded record, and the printed page is checked against it.

The printed check works the way ``idv.guided`` does: OCR the whole page and
look for the MRZ values in that text, in any of the date layouts passports
use (``04 MAY/MAI 1995``, ``01.08.1995``, ``15 05 1975``, ``23 APR /APR 56``).

What it can conclude:

- The MRZ date of birth and surname are printed: ``pass``.
- The MRZ date of birth is not printed, and the page carries a full date that
  is neither the expiry nor a plausible issue date: ``fail``. That is a
  printed date of birth that disagrees with the MRZ, the signature of an
  edited date.
- Anything else (OCR found too little, the surname is in another script):
  ``warn``. Not finding a value proves nothing on its own.

This does not authenticate a document. A forger who edits the MRZ and the
printed page together, with valid check digits, passes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

# Documents whose machine-readable record is the MRZ. A US enhanced licence
# also carries a TD1 MRZ (issuing state USA, code I/ID) but it still has a
# PDF417, so it is not one of these.
_MONTHS = {
    "JAN": 1, "FEB": 2, "FEV": 2, "FÉV": 2, "MAR": 3, "MRZ": 3, "APR": 4, "AVR": 4,
    "MAY": 5, "MAI": 5, "JUN": 6, "JUIN": 6, "JUL": 7, "JUIL": 7, "AUG": 8, "AOU": 8,
    "AOÛ": 8, "SEP": 9, "SEPT": 9, "OCT": 10, "OKT": 10, "NOV": 11, "DEC": 12, "DÉC": 12,
    "DEZ": 12,
}
_NUMERIC = re.compile(r"(?<!\d)(\d{2})[\s./-]?(\d{2})[\s./-]?((?:19|20)\d{2})(?!\d)")
# "04 MAY/MAI 1995", "23 APR /APR 56", "15 8/AUG 1988", "20 JUIL/ JUL 30"
_NAMED = re.compile(
    r"(?<!\d)(\d{1,2})\s*((?:[A-ZÀ-Ý0-9]{1,5}\s*/\s*)*[A-ZÀ-Ý]{3,5})\.?\s*(\d{4}|\d{2})(?!\d)"
)
# Validity periods seen on passports and ID cards: whole years, issued on the
# expiry's day or the day after it.
_VALIDITY_YEARS = range(1, 13)


@dataclass(frozen=True)
class PrintedCheck:
    status: str  # pass, fail or warn
    detail: str
    data: dict = field(default_factory=dict)


def is_mrz_document(mrz: dict) -> bool:
    """True for a passport, or an ID/visa whose issuer is not the United States."""
    if not mrz.get("present") or not mrz.get("check_digits_valid"):
        return False
    fields = mrz.get("fields") or {}
    lines = mrz.get("lines") or []
    code = (lines[0][:1] if lines else "") or ""
    if code == "P":
        return True
    return (fields.get("issuing_state") or "").upper() not in {"", "USA"}


def printed_dates(texts: list[str]) -> set[tuple[int, int, int]]:
    """Every (day, month, two-digit year) that reads as a full date in the text."""
    found: set[tuple[int, int, int]] = set()
    for text in texts:
        upper = text.upper()
        for day, month, year in _NUMERIC.findall(upper):
            _add(found, int(day), int(month), int(year))
        for day, months, year in _NAMED.findall(upper):
            month = _month_number(months)
            if month:
                _add(found, int(day), month, int(year))
    return found


def _add(found: set, day: int, month: int, year: int) -> None:
    if 1 <= day <= 31 and 1 <= month <= 12:
        found.add((day, month, year % 100))


def _month_number(token: str) -> int | None:
    for part in re.split(r"[\s/]+", token):
        part = part.strip(".")
        for size in (4, 3):
            if part[:size] in _MONTHS:
                return _MONTHS[part[:size]]
    return None


def _key(iso: str | None) -> tuple[int, int, int] | None:
    if not iso:
        return None
    year, month, day = (int(x) for x in iso.split("-"))
    return day, month, year % 100


def _issue_dates(expiry: str | None) -> set[tuple[int, int, int]]:
    """Dates a document with this expiry is plausibly issued on."""
    if not expiry:
        return set()
    year, month, day = (int(x) for x in expiry.split("-"))
    out = set()
    for years in _VALIDITY_YEARS:
        try:
            issued = date(year - years, month, day)
        except ValueError:
            continue
        for shift in (0, 1):
            moved = date.fromordinal(issued.toordinal() + shift)
            out.add((moved.day, moved.month, moved.year % 100))
    return out


def _squash(text: str) -> str:
    return re.sub(r"[^A-Z]", "", text.upper())


def check_printed(fields: dict, texts: list[str]) -> PrintedCheck:
    dates = printed_dates(texts)
    born, expires = _key(fields.get("date_of_birth")), _key(fields.get("expiration_date"))
    surname = _squash(fields.get("surname") or "")
    page = _squash(" ".join(texts))
    surname_found = bool(surname) and surname in page
    explained = {d for d in (born, expires) if d} | _issue_dates(fields.get("expiration_date"))
    unexplained = sorted(d for d in dates if d not in explained)
    data = {
        "printed_dates": len(dates),
        "date_of_birth_printed": born in dates if born else None,
        "expiry_printed": expires in dates if expires else None,
        "surname_printed": surname_found,
        "unexplained_dates": len(unexplained),
    }
    if born and born in dates and surname_found:
        return PrintedCheck("pass", "The MRZ date of birth and surname are printed on the "
                            "document.", data)
    if born and born not in dates and unexplained:
        return PrintedCheck(
            "fail",
            "The date of birth in the MRZ is not printed on the document, and the page "
            "shows a date that is neither the expiry nor a plausible issue date. The "
            "printed date of birth disagrees with the MRZ.", data)
    missing = [name for name, ok in (("date of birth", born in dates if born else False),
                                     ("surname", surname_found)) if not ok]
    return PrintedCheck(
        "warn", f"Could not confirm on the printed page: {', '.join(missing)}. This is "
        "often OCR on a busy background or a name in another script.", data)
