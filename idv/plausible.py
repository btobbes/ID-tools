"""Decide whether a labelled OCR read is a real value or a misplaced fragment.

The front OCR finds a field by its label and takes the text next to it. On a
layout it has not seen, that text is often a neighbouring label or a scrap
("om", "End", "DD", "Name Date of birth"). Comparing such a scrap with the
barcode produces a "mismatch" that says nothing about the card, and two of
them used to decline a genuine document.

``screen`` looks only at mismatched and low-confidence rows and answers:

- ``"unavailable"``: the read cannot be a value of this field, so the field
  counts as not read. The barcode-guided search then gets a chance to find the
  barcode's value elsewhere on the front.
- ``"partial_match"``: the read is a piece of the barcode's value (a number or
  city cut short by the crop).
- ``None``: the read is a plausible value, so the row stands. A front that was
  edited to show a different, real-looking value stays a mismatch.

This never turns a mismatch into a match.
"""

from __future__ import annotations

import re
from datetime import date

from aamva_pdf417.comparison import _COLOUR_CODES, _STATE_CODES

_COLOURS = set(_COLOUR_CODES) | set(_COLOUR_CODES.values())
_SEX = {"M", "F", "X", "MALE", "FEMALE", "1", "2", "9"}
# Words printed as labels on US licences. A "name" made only of these is a label.
_LABEL_WORDS = {
    "NAME", "DATE", "OF", "BIRTH", "DOB", "SEX", "HGT", "HEIGHT", "WGT", "WEIGHT", "EYES",
    "EYE", "HAIR", "CLASS", "EXP", "EXPIRES", "ISS", "ISSUED", "DL", "LIC", "LICENSE",
    "DRIVER", "DRIVERS", "NO", "NUMBER", "ADDRESS", "END", "ENDORSEMENTS", "REST",
    "RESTRICTIONS", "DONOR", "ORGAN", "VETERAN", "DD", "ID", "CARD", "IDENTIFICATION",
    "USA", "FN", "LN", "MN", "CUSTOMER", "SIGNATURE", "REAL", "NONE",
}
_DATE = re.compile(r"(\d{1,4})[./-](\d{1,2})[./-](\d{1,4})")


def _alnum(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def _is_date(value: str) -> bool:
    match = _DATE.fullmatch(value.strip())
    if match is None:
        digits = re.sub(r"\D", "", value)
        if len(digits) != 8:
            return False
        parts = ((digits[4:], digits[:2], digits[2:4]), (digits[:4], digits[4:6], digits[6:]))
    else:
        a, b, c = match.groups()
        parts = ((c, a, b), (a, b, c), (c, b, a))
    for year, month, day in parts:
        try:
            if 1900 <= int(year) <= 2100:
                date(int(year), int(month), int(day))
                return True
        except ValueError:
            continue
    return False


def _name_words(value: str) -> list[str]:
    """The words of a name read, or nothing when every word is a card label.

    Label words are only discounted when the whole read is labels: CARD, REAL
    and DRIVER are also surnames.
    """
    words = re.findall(r"[A-Z]+", value.upper())
    return [] if all(word in _LABEL_WORDS for word in words) else words


def _near_label(word: str) -> bool:
    """A label word, or one OCR slip away from one (EVES for EYES)."""
    if word in _LABEL_WORDS:
        return True
    return len(word) >= 3 and any(
        len(label) == len(word) and sum(a != b for a, b in zip(label, word)) == 1
        for label in _LABEL_WORDS
    )


def _contaminated(text: str, barcode: str) -> bool:
    """Part of the barcode's value, plus scraps that are not a value at all.

    "LASHONDA s Eves" against LASHONDA HILL: the first name was read, then
    the crop ran into the next label. Every extra token has to be a scrap (a
    label word, one or two letters, or not upper case). A front edited to
    LASHONDA SMITH has a real extra word, so it is not contaminated and the
    mismatch stands.
    """
    theirs = set(re.findall(r"[A-Z]+", barcode.upper()))
    tokens = re.findall(r"[A-Za-z]+", text)
    hits = [token for token in tokens if token.upper() in theirs and len(token) >= 3]
    extras = [token for token in tokens if token.upper() not in theirs]
    return bool(hits) and bool(extras) and all(
        len(token) <= 2 or not token.isupper() or _near_label(token.upper())
        for token in extras
    )


def screen(field: str, front: str | None, barcode: str | None) -> str | None:
    """Return a replacement status for a doubtful row, or None to keep it."""
    if not front or not barcode:
        return None
    text = front.strip()
    upper = text.upper()

    if field in {"eye_color", "hair_color"}:
        return None if _alnum(upper) in _COLOURS else "unavailable"
    if field in {"state", "issuer_state"}:
        return None if upper.casefold() in _STATE_CODES else "unavailable"
    if field == "sex":
        return None if _alnum(upper) in _SEX else "unavailable"
    if field in {"date_of_birth", "expiration_date", "issue_date"}:
        return None if _is_date(text) else "unavailable"
    if field == "weight":
        digits = re.sub(r"\D", "", text)
        return None if digits and 50 <= int(digits) <= 700 else "unavailable"
    if field == "postal_code":
        return None if len(re.sub(r"\D", "", text)) >= 5 else "unavailable"

    if field == "full_name":
        if _contaminated(text, barcode):
            return "unavailable"
        words = _name_words(upper)
        real = [word for word in words if len(word) >= 2]
        letters = sum(len(word) for word in real)
        # Lower-case scraps come from background print; names are upper case.
        mostly_upper = sum(ch.isupper() for ch in text) >= 0.6 * max(1, sum(
            ch.isalpha() for ch in text))
        if len(real) < 2 or letters < 5 or max(map(len, real)) < 3 or not mostly_upper:
            return "unavailable"
        return None

    if field == "license_number":
        mine, theirs = _alnum(upper), _alnum(barcode)
        if len(mine) < 4:
            return "unavailable"
        # Every US licence number format carries digits; a read with none is a
        # name or a label that sat next to the number.
        if not any(ch.isdigit() for ch in mine) and sum(ch.isdigit() for ch in theirs) >= 3:
            return "unavailable"
        if len(mine) >= 5 and mine != theirs and (theirs.startswith(mine)
                                                  or theirs.endswith(mine)):
            return "partial_match"
        return None

    if field == "city":
        if _contaminated(text, barcode):
            return "unavailable"
        theirs = re.findall(r"[A-Z]+", barcode.upper())
        words = [word for word in re.findall(r"[A-Z]+", upper) if len(word) >= 3]
        if not words:
            return "unavailable"
        # A piece of one of the barcode's words (HASSEE of TALLAHASSEE) is a cut
        # read. A whole shared word (ANGELES) can belong to a different city.
        if any(len(word) >= 4 and word != other and word in other
               for word in words for other in theirs):
            return "partial_match"
        return None

    if field == "street":
        mine, theirs = _alnum(upper), _alnum(barcode)
        if len(theirs) >= 6 and mine != theirs and mine.endswith(theirs):
            return "partial_match"  # the whole street, with scraps read before it
        if len(mine) >= 6 and re.match(r"\d", mine) and theirs.startswith(mine) and mine != theirs:
            return "partial_match"  # the street cut short (a unit or suffix lost)
        return None

    return None
