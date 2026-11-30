"""Shape and encoding screen for US driver's licence / ID card numbers.

What it does
------------
``check_license_number`` normalises a licence number, checks it against the
shapes the issuing jurisdiction is known to use, and, for jurisdictions whose
numbers encode the holder's name or birth date, recomputes those parts from the
name, date of birth and sex read from the card.

A pass is a NEGATIVE SCREEN ONLY. The formats and the encoding formulas are
public (they are reproduced below), so a forger can build a number that passes.
A pass means "nothing obviously wrong", never "issued by the state". A failure
is a review flag, not proof of fraud: states change formats, reissue numbers,
randomise numbers, and the reverse-engineered formulas are not published by any
state. Only the issuing state's record settles a number.

Sourcing (research date 30 November 2026)
-----------------------------------------
Shapes are the union of these sources. Each state block in ``STATE_PATTERNS``
names the ones that support it; a pattern supported by only one source has
"(single source)" in its description, and a state supported by only one source
has a ``# single source`` comment.

* NTSI: the NTSI state format table (ntsi.com/drivers-license-format; direct
  fetch returned HTTP 403), read through two mirrors that cite it: the
  adambullmer/USDLRegex ``regex.json`` ("valid as of 2016-04-16") and the
  ``driver-license-validator`` npm package v3.1.1 (2022) ``dist/regex/us-dl.js``.
  Counted as ONE source because both mirrors copy NTSI.
* StarPoint: StarPoint Screening, "Driver's License Format by State"
  (starpointscreening.com blog, served from d2satxoanp2lvd.cloudfront.net,
  "Updated 07/30/2026").
* Skyhigh: Skyhigh Security DLP data identifier "U.S. Driver's License Numbers"
  (success.skyhighsecurity.com, published 11 June 2026). Some of its example
  numbers do not match its own text (e.g. its Georgia and North Carolina
  examples), so it is used for shapes, not examples.
* Morse: Stephen P. Morse's licence calculator (stevemorse.org/dl/dl.js and
  dltables.js), which credits Alan De Smet. All encoding tables below are copied
  from dltables.js. Morse is the only source for the FL/IL/WI/MI/MN/MD/NJ/WA
  encodings; no state publishes them.
* State or news pages for format changes: FLHSMV press release of 19 July 2024
  (at least four random digits from 31 July 2024); Maryland MVA "MD ID" pages
  ("begins with MD and includes 13 characters"); KOMO News on Washington's
  "WDL" + nine random characters from 4 September 2018; Corra Group's Guam
  records page (1 letter + 14 digits).
* Workspace research: research_notes/CDL verification/05_state_lookups_and_
  number_formats.md and licence_number_checks.py (Soundex variant, FL/IL/WI,
  MI/MN, NJ and KY logic and caveats), reused here.

Coverage: 50 states, DC, Guam and Puerto Rico (Puerto Rico is single source).
No format could be sourced for the US Virgin Islands, American Samoa or the
Northern Mariana Islands, so those return ``known_state=False``.

Normalisation: upper-case, and whitespace, hyphens and asterisks removed.
Washington's legacy numbers pad the surname with ``*``; the asterisks are
removed for the shape check, but the raw number is still used for the
Washington check digit when it is 12 characters long.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

__all__ = [
    "EncodedCheck",
    "LicenseFormatResult",
    "STATE_PATTERNS",
    "check_license_number",
    "normalise_number",
    "soundex",
]


@dataclass(frozen=True)
class EncodedCheck:
    name: str  # e.g. "soundex_surname", "birth_year", "birth_month_day_sex"
    expected: str | None  # value computed from the card's name/DOB/sex
    actual: str  # value read from the licence number
    ok: bool | None  # None = could not evaluate (missing input or stood down)


@dataclass(frozen=True)
class LicenseFormatResult:
    state: str
    number: str  # normalised: upper-case, spaces/hyphens/asterisks removed
    known_state: bool  # False when we have no patterns for the state
    shape_ok: bool | None  # None when state unknown
    matched_pattern: str | None  # human-readable description
    encoded_checks: tuple[EncodedCheck, ...]  # empty unless the state encodes name/DOB
    notes: tuple[str, ...]  # caveats the reviewer should see


# ---------------------------------------------------------------------------
# Shapes. Regexes are matched with re.fullmatch against the normalised number.
# ---------------------------------------------------------------------------

STATE_PATTERNS: dict[str, tuple[tuple[str, str], ...]] = {
    # NTSI (1-8); StarPoint (7 or 8); Skyhigh (7).
    "AL": ((r"\d{1,8}", "1-8 digits"),),
    # NTSI (1-7); StarPoint (7); Skyhigh (7).
    "AK": ((r"\d{1,7}", "1-7 digits"),),
    # NTSI (1 letter + 1-8, 2 letters + 2-5, 9 digits; the npm mirror says 1 letter + 8-9);
    # StarPoint (1 letter + 8); Skyhigh (9 digits, or 1 letter + 8).
    "AZ": (
        (r"[A-Z]\d{1,8}", "1 letter + 1-8 digits"),
        (r"[A-Z]\d{9}", "1 letter + 9 digits (single source: NTSI npm mirror)"),
        (r"[A-Z]{2}\d{2,5}", "2 letters + 2-5 digits (single source: NTSI)"),
        (r"\d{9}", "9 digits"),
    ),
    # NTSI (4-9); StarPoint (9); Skyhigh (9, "always begins with 9").
    "AR": ((r"\d{4,9}", "4-9 digits"),),
    # NTSI; StarPoint; Skyhigh (all: 1 letter + 7 digits).
    "CA": ((r"[A-Z]\d{7}", "1 letter + 7 digits"),),
    # NTSI (9; 1 letter + 3-6; 2 letters + 2-5); StarPoint (9); Skyhigh (9).
    "CO": (
        (r"\d{9}", "9 digits"),
        (r"[A-Z]\d{3,6}", "1 letter + 3-6 digits (single source: NTSI)"),
        (r"[A-Z]{2}\d{2,5}", "2 letters + 2-5 digits (single source: NTSI)"),
    ),
    # NTSI; StarPoint; Skyhigh (all: 9 digits).
    "CT": ((r"\d{9}", "9 digits"),),
    # NTSI (1-7); StarPoint (1-7); Skyhigh (7).
    "DE": ((r"\d{1,7}", "1-7 digits"),),
    # NTSI (7 or 9); StarPoint (7-9); Skyhigh (7). 8 digits is StarPoint only.
    "DC": (
        (r"\d{7}", "7 digits"),
        (r"\d{9}", "9 digits"),
        (r"\d{8}", "8 digits (single source: StarPoint)"),
    ),
    # NTSI; StarPoint; Skyhigh (all: 1 letter + 12 digits). FLHSMV 19 Jul 2024:
    # "format will remain the same" but at least four digits random from 31 Jul 2024.
    "FL": ((r"[A-Z]\d{12}", "1 letter + 12 digits"),),
    # NTSI (7-9); StarPoint (9); Skyhigh (9).
    "GA": ((r"\d{7,9}", "7-9 digits"),),
    # NTSI (1 letter + 8, or 9 digits); StarPoint (H + 8); Skyhigh (1 letter + 8).
    "HI": (
        (r"[A-Z]\d{8}", "1 letter + 8 digits"),
        (r"\d{9}", "9 digits (single source: NTSI)"),
    ),
    # NTSI (2 letters + 6 digits + 1 letter, or 9 digits); StarPoint; Skyhigh.
    "ID": (
        (r"[A-Z]{2}\d{6}[A-Z]", "2 letters + 6 digits + 1 letter"),
        (r"\d{9}", "9 digits (single source: NTSI)"),
    ),
    # NTSI (1 letter + 11-12); StarPoint (1 letter + 11); Skyhigh (1 letter + 11).
    "IL": (
        (r"[A-Z]\d{11}", "1 letter + 11 digits"),
        (r"[A-Z]\d{12}", "1 letter + 12 digits (single source: NTSI; extra digit unexplained)"),
    ),
    # NTSI (1 letter + 9, or 9-10 digits); StarPoint (10); Skyhigh (10).
    "IN": (
        (r"\d{10}", "10 digits"),
        (r"\d{9}", "9 digits (single source: NTSI)"),
        (r"[A-Z]\d{9}", "1 letter + 9 digits (single source: NTSI)"),
    ),
    # NTSI (9, or 3 digits + 2 letters + 4 digits); StarPoint (3+2+4); Skyhigh (both).
    "IA": (
        (r"\d{9}", "9 digits"),
        (r"\d{3}[A-Z]{2}\d{4}", "3 digits + 2 letters + 4 digits"),
    ),
    # NTSI (letter-digit-letter-digit-letter; 1 letter + 8; 9 digits);
    # StarPoint (K + 8); Skyhigh (1 letter + 8).
    "KS": (
        (r"[A-Z]\d{8}", "1 letter + 8 digits"),
        (r"[A-Z]\d[A-Z]\d[A-Z]", "letter, digit, letter, digit, letter (single source: NTSI)"),
        (r"\d{9}", "9 digits (single source: NTSI)"),
    ),
    # NTSI (1 letter + 8-9, or 9 digits); StarPoint (1 letter + 8); Skyhigh (1 letter + 8).
    "KY": (
        (r"[A-Z]\d{8}", "1 letter + 8 digits"),
        (r"[A-Z]\d{9}", "1 letter + 9 digits (single source: NTSI)"),
        (r"\d{9}", "9 digits (single source: NTSI)"),
    ),
    # NTSI (1-9); StarPoint (9); Skyhigh (9).
    "LA": ((r"\d{1,9}", "1-9 digits"),),
    # NTSI (7-8, or 7 digits + 1 letter); StarPoint (7); Skyhigh (7).
    "ME": (
        (r"\d{7}", "7 digits"),
        (r"\d{8}", "8 digits (single source: NTSI)"),
        (r"\d{7}[A-Z]", "7 digits + 1 letter (single source: NTSI)"),
    ),
    # NTSI (1 letter + 12); StarPoint (1 letter + 12, or MD + 11 digits); Skyhigh (1 letter + 12);
    # MVA: MD ID "begins with MD and includes 13 characters", randomly generated (MVA example
    # MD12345678900 is numeric; an insurer blog says letters, so any alphanumeric is accepted).
    "MD": (
        (r"[A-Z]\d{12}", "1 letter + 12 digits (legacy Soundex)"),
        (r"MD[A-Z0-9]{11}", "MD + 11 characters (MD ID, random)"),
    ),
    # NTSI (1 letter + 8, 2 letters + 7, 9 digits); StarPoint (S + 8, SA + 7, 9);
    # Skyhigh (1 letter + 9, example S999888801).
    "MA": (
        (r"[A-Z]\d{8}", "1 letter + 8 digits"),
        (r"[A-Z]{2}\d{7}", "2 letters + 7 digits"),
        (r"\d{9}", "9 digits"),
        (r"[A-Z]\d{9}", "1 letter + 9 digits (single source: Skyhigh)"),
    ),
    # NTSI (1 letter + 10 or 12); StarPoint (1 letter + 12); Skyhigh (1 letter + 12).
    "MI": (
        (r"[A-Z]\d{12}", "1 letter + 12 digits"),
        (r"[A-Z]\d{10}", "1 letter + 10 digits (single source: NTSI; meaning undocumented)"),
    ),
    # NTSI; StarPoint; Skyhigh (all: 1 letter + 12 digits).
    "MN": ((r"[A-Z]\d{12}", "1 letter + 12 digits"),),
    # NTSI; StarPoint; Skyhigh (all: 9 digits).
    "MS": ((r"\d{9}", "9 digits"),),
    # NTSI (six shapes); StarPoint (1 letter + 9); Skyhigh (1 letter + 9).
    "MO": (
        (r"[A-Z]\d{9}", "1 letter + 9 digits"),
        (r"[A-Z]\d{5,8}", "1 letter + 5-8 digits (single source: NTSI)"),
        (r"[A-Z]\d{6}R", "1 letter + 6 digits + R (single source: NTSI)"),
        (r"\d{8}[A-Z]{2}", "8 digits + 2 letters (single source: NTSI)"),
        (r"\d{9}[A-Z]", "9 digits + 1 letter (single source: NTSI)"),
        (r"\d{9}", "9 digits (single source: NTSI)"),
        (r"\d{3}[A-Z]\d{6}", "3 digits + 1 letter + 6 digits (single source: NTSI)"),
    ),
    # NTSI (1 letter + 8; 13; 9; 14); StarPoint (13 characters or 9); Skyhigh (9 or 13, and
    # the 13-digit birth-date layout; older numbers were the SSN or SSN + 0000).
    "MT": (
        # Current shape. Not in NTSI/StarPoint/Skyhigh; seen on a Montana CDL
        # number recorded in 2026 and described as the current format in
        # reports/CDL verification.md.
        (r"[A-Z]{3}\d{10}", "3 letters + 10 digits (current; single source)"),
        (r"\d{9}", "9 digits"),
        (r"\d{13}", "13 digits (legacy, encodes birth date)"),
        (r"[A-Z]\d{8}", "1 letter + 8 digits (single source: NTSI)"),
        (r"\d{14}", "14 digits (single source: NTSI)"),
    ),
    # NTSI (1 letter + 6-8; the 2016 regex.json mirror also has 1-7 digits);
    # StarPoint (1 letter + 8); Skyhigh (1 letter + 8).
    "NE": (
        (r"[A-Z]\d{6,8}", "1 letter + 6-8 digits"),
        (r"\d{1,7}", "1-7 digits (single source: NTSI 2016 mirror)"),
    ),
    # NTSI (9, 10, 12, X + 8); StarPoint (9, 10, 12); Skyhigh (10).
    "NV": (
        (r"\d{9,10}", "9-10 digits"),
        (r"\d{12}", "12 digits"),
        (r"X\d{8}", "X + 8 digits (single source: NTSI)"),
    ),
    # NTSI (2 digits + 3 letters + 5 digits; 3 letters + 8 digits); StarPoint (NHL + 8, or
    # 2 + 3 letters + 5); Skyhigh and Morse (legacy 10-character birth-date/name layout).
    "NH": (
        (r"\d{2}[A-Z]{3}\d{5}", "2 digits + 3 letters + 5 digits (legacy, encodes name/DOB)"),
        (r"[A-Z]{3}\d{8}", "3 letters + 8 digits (e.g. NHL + 8)"),
    ),
    # NTSI; StarPoint; Skyhigh; Morse (all: 1 letter + 14 digits).
    "NJ": ((r"[A-Z]\d{14}", "1 letter + 14 digits"),),
    # NTSI (8-9); StarPoint (9); Skyhigh (9).
    "NM": ((r"\d{8,9}", "8-9 digits"),),
    # NTSI (1 letter + 7, 1 letter + 18, 8, 9, 16 digits, 8 letters); StarPoint (9); Skyhigh (9).
    "NY": (
        (r"\d{9}", "9 digits"),
        (r"[A-Z]\d{7}", "1 letter + 7 digits (single source: NTSI)"),
        (r"[A-Z]\d{18}", "1 letter + 18 digits (single source: NTSI; legacy)"),
        (r"\d{8}", "8 digits (single source: NTSI)"),
        (r"\d{16}", "16 digits (single source: NTSI)"),
        (r"[A-Z]{8}", "8 letters (single source: NTSI)"),
    ),
    # NTSI (1-12); StarPoint (12); Skyhigh (12).
    "NC": ((r"\d{1,12}", "1-12 digits"),),
    # NTSI (3 letters + 6 digits, or 9 digits); StarPoint (same); Skyhigh (3 letters of
    # surname + 2-digit birth year + 4 digits).
    "ND": (
        (r"[A-Z]{3}\d{6}", "3 letters + 6 digits"),
        (r"\d{9}", "9 digits"),
    ),
    # NTSI (1 letter + 4-8, 2 letters + 3-7, 8 digits); StarPoint (2 letters + 6);
    # Skyhigh (2 letters + 6).
    "OH": (
        (r"[A-Z]{2}\d{3,7}", "2 letters + 3-7 digits"),
        (r"[A-Z]\d{4,8}", "1 letter + 4-8 digits (single source: NTSI)"),
        (r"\d{8}", "8 digits (single source: NTSI)"),
    ),
    # NTSI (1 letter + 9, or 9 digits); StarPoint (same); Skyhigh (1 letter + 9).
    "OK": (
        (r"[A-Z]\d{9}", "1 letter + 9 digits"),
        (r"\d{9}", "9 digits"),
    ),
    # NTSI (1-9 digits, A or B + 6 digits); StarPoint (1 letter + 6 or 7); Skyhigh (7 digits).
    # Sources disagree on which letters; the union (any letter) is accepted.
    "OR": (
        (r"\d{1,9}", "1-9 digits"),
        (r"[A-Z]\d{6}", "1 letter + 6 digits"),
        (r"[A-Z]\d{7}", "1 letter + 7 digits (single source: StarPoint)"),
    ),
    # NTSI; StarPoint; Skyhigh (all: 8 digits).
    "PA": ((r"\d{8}", "8 digits"),),
    # NTSI (7-8, or 1 letter + 6); StarPoint (7 or 8); Skyhigh (7).
    "RI": (
        (r"\d{7,8}", "7-8 digits"),
        (r"[A-Z]\d{6}", "1 letter + 6 digits (single source: NTSI)"),
    ),
    # NTSI (5-11); StarPoint (6-11); Skyhigh (9).
    "SC": ((r"\d{5,11}", "5-11 digits"),),
    # NTSI (6-10, or 12); StarPoint (8); Skyhigh (8).
    "SD": (
        (r"\d{6,10}", "6-10 digits"),
        (r"\d{12}", "12 digits (single source: NTSI)"),
    ),
    # NTSI (7-9); StarPoint (9); Skyhigh (8 or 9).
    "TN": ((r"\d{7,9}", "7-9 digits"),),
    # NTSI (7-8); StarPoint (8); Skyhigh (8).
    "TX": ((r"\d{7,8}", "7-8 digits"),),
    # NTSI (4-10); StarPoint (7-10); Skyhigh (9).
    "UT": ((r"\d{4,10}", "4-10 digits"),),
    # NTSI; StarPoint; Skyhigh (all: 8 digits, or 7 digits + A).
    "VT": (
        (r"\d{8}", "8 digits"),
        (r"\d{7}A", "7 digits + A"),
    ),
    # NTSI (1 letter + 8-11, or 9 digits); StarPoint (1 letter + 8); Skyhigh (1 letter + 8).
    "VA": (
        (r"[A-Z]\d{8}", "1 letter + 8 digits"),
        (r"[A-Z]\d{9,11}", "1 letter + 9-11 digits (single source: NTSI)"),
        (r"\d{9}", "9 digits (single source: NTSI)"),
    ),
    # New: KOMO News (from 4 Sep 2018, "WDL" + nine random letters/digits); StarPoint (WDL + 9).
    # Legacy: NTSI (1-7 letters then letters/digits/* to 12 characters); Skyhigh; Morse.
    # With asterisks removed the legacy number is 5-12 characters.
    "WA": (
        (r"WDL[A-Z0-9]{9}", "WDL + 9 letters/digits (from Sept 2018)"),
        (r"(?=[A-Z0-9]{5,12}$)[A-Z]{1,7}[A-Z0-9]{4,11}", "legacy name-based (12 characters with * padding)"),
    ),
    # NTSI (7 digits, or 1-2 letters + 5-6 digits); StarPoint (same); Skyhigh (7, or 1 letter + 6).
    "WV": (
        (r"\d{7}", "7 digits"),
        (r"[A-Z]{1,2}\d{5,6}", "1-2 letters + 5-6 digits"),
    ),
    # NTSI; StarPoint; Skyhigh; Morse (all: 1 letter + 13 digits).
    "WI": ((r"[A-Z]\d{13}", "1 letter + 13 digits"),),
    # NTSI (9-10); StarPoint (9); Skyhigh (9).
    "WY": (
        (r"\d{9}", "9 digits"),
        (r"\d{10}", "10 digits (single source: NTSI)"),
    ),
    # NTSI (1 letter + 14); Corra Group Guam records page (1 alphabetic + 14 numeric).
    "GU": ((r"[A-Z]\d{14}", "1 letter + 14 digits"),),
    # single source: NTSI only (5-7 or 9 digits). No PR government page found.
    "PR": (
        (r"\d{5,7}", "5-7 digits (single source: NTSI)"),
        (r"\d{9}", "9 digits (single source: NTSI)"),
    ),
}

_SINGLE_SOURCE_STATES = frozenset({"PR"})

_COMPILED = {st: tuple((re.compile(rx), desc) for rx, desc in pats) for st, pats in STATE_PATTERNS.items()}

# Dates after which a state's NEWLY ASSIGNED numbers stop following the encoding.
_FL_RANDOM_FROM = date(2024, 7, 31)  # FLHSMV press release, 19 July 2024
_MN_STOPPED = date(2004, 1, 1)  # workspace research notes say 2004; Morse says "pre 2005"
_WA_WDL_FROM = date(2018, 9, 4)  # KOMO News


# ---------------------------------------------------------------------------
# Soundex (Morse "strict" American Soundex, as in licence_number_checks.py)
# ---------------------------------------------------------------------------

_SOUNDEX_CODES = {c: d for d, cs in {"1": "BFPV", "2": "CGJKQSXZ", "3": "DT", "4": "L", "5": "MN", "6": "R"}.items() for c in cs}


def _letters(value: str | None) -> str:
    return re.sub(r"[^A-Z]", "", (value or "").upper())


def soundex(name: str | None) -> str | None:
    """American Soundex, the variant Morse's licence calculator uses.

    H and W do not separate two letters with the same code; vowels and Y do;
    the first letter's own code suppresses an identical following code
    (Pfister -> P236). Non-letters are dropped (O'Brien -> OBRIEN). Whether every
    state handles surname prefixes (Van, De, Mc) or H/W exactly this way is not
    documented by any state.
    """
    s = _letters(name)
    if not s:
        return None
    out, prev = s[0], _SOUNDEX_CODES.get(s[0], "")
    for ch in s[1:]:
        if ch in "HW":
            continue
        d = _SOUNDEX_CODES.get(ch, "")
        if d and d != prev:
            out += d
        prev = d
    return (out + "000")[:4]


def _valid_soundex(code: str) -> bool:
    """Morse's ValidSoundex: letter + three digits 0-6, no non-zero after a zero."""
    if not re.fullmatch(r"[A-Z][0-6]{3}", code):
        return False
    return not re.search(r"0[1-6]", code[1:])


# ---------------------------------------------------------------------------
# Encoding tables, copied from Morse's dltables.js
# ---------------------------------------------------------------------------

# FL / IL / WI first-name codes (exact full first name), else first-initial codes.
_FLILWI_FIRST_NAMES = {
    "ALBERT": 20, "ALICE": 20, "ANN": 40, "ANNA": 40, "ANNE": 40, "ANNIE": 40, "ARTHUR": 40,
    "BERNARD": 80, "BETTE": 80, "BETTIE": 80, "BETTY": 80, "CARL": 120, "CATHERINE": 120,
    "CHARLES": 140, "CLARA": 140, "DONALD": 180, "DORTHY": 180, "EDWARD": 220, "ELIZABETH": 220,
    "FLORENCE": 260, "FRANK": 260, "GEORGE": 300, "GRACE": 300, "HAROLD": 340, "HARRIET": 340,
    "HARRY": 360, "HAZEL": 360, "HELEN": 380, "HENRY": 380, "JAMES": 440, "JANE": 440,
    "JAYNE": 440, "JEAN": 460, "JOHN": 460, "JOAN": 480, "JOSEPH": 480, "MARGARET": 560,
    "MARTIN": 560, "MARVIN": 580, "MARY": 580, "MELVIN": 600, "MILDRED": 600, "PATRICIA": 680,
    "PAUL": 680, "RICHARD": 740, "RUBY": 740, "ROBERT": 760, "RUTH": 760, "THELMA": 820,
    "THOMAS": 820, "WALTER": 900, "WANDA": 900, "WILLIAM": 920, "WILMA": 920,
}
_FLILWI_FIRST_INITIAL = dict(zip(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    (0, 60, 100, 160, 200, 240, 280, 320, 400, 420, 500, 520, 540, 620, 640, 660, 700, 720, 780,
     800, 840, 860, 880, 940, 960, 980),
))
_FLILWI_MIDDLE_INITIAL = dict(zip(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 14, 15, 15, 16, 17, 18, 18, 18, 19, 19, 19, 19),
))


def _parse_table(text: str) -> dict[str, str]:
    return dict(item.split(":") for item in text.split())


# MD / MI / MN first- and middle-name prefix codes (longest matching prefix wins).
_MDMIMN_NAME_PREFIX = _parse_table("""
a:027 aa:028 ab:029 ac:030 ad:031 ae:032 af:033 ag:034 ah:035 ai:036 aj:037 ak:038 al:039
ala:040 alb:041 alc:042 ald:043 ale:044 alf:045 alg:046 alh:047 ali:048 alj:049 alk:050 all:051
alm:052 aln:053 alo:054 alp:055 alq:056 alr:057 als:058 alt:059 alu:060 alv:061 alw:062 alx:063
aly:064 alz:065 am:066 an:067 ao:068 ap:069 aq:070 ar:071 as:072 at:073 au:074 av:075 aw:076
ax:077 ay:078 az:079 b:080 ba:081 bb:082 bc:083 bd:084 be:085 bf:086 bg:087 bh:088 bi:089 bj:090
bk:091 bl:092 bm:093 bn:094 bo:095 bp:096 bq:097 br:098 bs:099 bt:100 bu:101 bv:102 bw:103
bx:104 by:105 bz:106 c:107 ca:108 cb:109 cc:110 cd:111 ce:112 cf:113 cg:114 ch:115 ci:116 cj:117
ck:118 cl:119 cm:120 cn:121 co:122 cp:123 cq:124 cr:125 cs:126 ct:127 cu:128 cv:129 cw:130
cx:131 cy:132 cz:133 d:134 da:135 db:136 dc:137 dd:138 de:139 df:140 dg:141 dh:142 di:143 dj:144
dk:145 dl:146 dm:147 dn:148 do:149 dp:150 dq:151 dr:152 ds:153 dt:154 du:155 dv:156 dw:157
dx:158 dy:159 dz:160 e:161 ea:162 eb:163 ec:164 ed:165 eda:166 edb:167 edc:168 edd:169 ede:170
edf:171 edg:172 edh:173 edi:174 edj:175 edk:176 edl:177 edm:178 edn:179 edo:180 edp:181 edq:182
edr:183 eds:184 edt:185 edu:186 edv:187 edw:188 edward:189 edx:190 edy:191 edz:192 ee:193 ef:194
eg:195 eh:196 ei:197 ej:198 ek:199 el:200 ela:201 elb:202 elc:203 eld:204 ele:205 elf:206
elg:207 elh:208 eli:209 elizabeth:210 elj:211 elk:212 ell:213 ellen:214 elm:215 eln:216 elo:217
elp:218 elq:219 elr:220 els:221 elt:222 elu:223 elv:224 elw:225 elx:226 ely:227 elz:228 em:229
en:230 eo:231 ep:232 eq:233 er:234 es:235 et:236 eu:237 ev:238 ew:239 ex:240 ey:241 ez:242 f:243
fa:244 fb:245 fc:246 fd:247 fe:248 ff:249 fg:250 fh:251 fi:252 fj:253 fk:254 fl:255 fm:256
fn:257 fo:258 fp:259 fq:260 fr:261 fs:262 ft:263 fu:264 fv:265 fw:266 fx:267 fy:268 fz:269 g:270
ga:271 gb:272 gc:273 gd:274 ge:275 gf:276 gg:277 gh:278 gi:279 gj:280 gk:281 gl:282 gm:283
gn:284 go:285 gp:286 gq:287 gr:288 gs:289 gt:290 gu:291 gv:292 gw:293 gx:294 gy:295 gz:296 h:297
ha:298 hb:299 hc:300 hd:301 he:302 henry:303 hf:304 hg:305 hh:306 hi:307 hj:308 hk:309 hl:310
hm:311 hn:312 ho:313 hp:314 hq:315 hr:316 hs:317 ht:318 hu:319 hv:320 hw:321 hx:322 hy:323
hz:324 i:325 ia:326 ib:327 ic:328 id:329 ie:330 if:331 ig:332 ih:333 ii:334 ij:335 ik:336 il:337
im:338 in:339 io:340 ip:341 iq:342 ir:343 is:344 it:345 iu:346 iv:347 iw:348 ix:349 iy:350
iz:351 j:352 ja:353 jaa:354 jab:355 jac:356 jad:357 jae:358 jaf:359 jag:360 jah:361 jai:362
jaj:363 jak:364 jal:365 jam:366 james:367 jan:368 jao:369 jap:370 jaq:371 jar:372 jas:373
jat:374 jau:375 jav:376 jaw:377 jax:378 jay:379 jaz:380 jb:381 jc:382 jd:383 je:384 jea:385
jeb:386 jec:387 jed:388 jee:389 jef:390 jeg:391 jeh:392 jei:393 jej:394 jek:395 jel:396 jem:397
jen:398 jeo:399 jep:400 jeq:401 jer:402 jes:403 jet:404 jeu:405 jev:406 jew:407 jex:408 jey:409
jez:410 jf:411 jg:412 jh:413 ji:414 jj:415 jk:416 jl:417 jm:418 jn:419 jo:420 joa:421 job:422
joc:423 jod:424 joe:425 jof:426 jog:427 joh:428 john:429 joi:430 joj:431 jok:432 jol:433 jom:434
jon:435 joo:436 jop:437 joq:438 jor:439 jos:440 joseph:441 jot:442 jou:443 jov:444 jow:445
jox:446 joy:447 joz:448 jp:449 jq:450 jr:451 js:452 jt:453 ju:454 jv:455 jw:456 jx:457 jy:458
jz:459 k:460 ka:461 kb:462 kc:463 kd:464 ke:465 kf:466 kg:467 kh:468 ki:469 kj:470 kk:471 kl:472
km:473 kn:474 ko:475 kp:476 kq:477 kr:478 ks:479 kt:480 ku:481 kv:482 kw:483 kx:484 ky:485
kz:486 l:487 la:488 lb:489 lc:490 ld:491 le:492 lea:493 leb:494 lec:495 led:496 lee:497 lef:498
leg:499 leh:500 lei:501 lej:502 lek:503 lel:504 lem:505 len:506 leo:507 lep:508 leq:509 ler:510
les:511 let:512 leu:513 lev:514 lew:515 lex:516 ley:517 lez:518 lf:519 lg:520 lh:521 li:522
lj:523 lk:524 ll:525 lm:526 ln:527 lo:528 loa:529 lob:530 loc:531 lod:532 loe:533 lof:534
log:535 loh:536 loi:537 loj:538 lok:539 lol:540 lom:541 lon:542 loo:543 lop:544 loq:545 lor:546
los:547 lot:548 lou:549 lov:550 low:551 lox:552 loy:553 loz:554 lp:555 lq:556 lr:557 ls:558
lt:559 lu:560 lv:561 lw:562 lx:563 ly:564 lz:565 m:566 ma:567 maa:568 mab:569 mac:570 mad:571
mae:572 maf:573 mag:574 mah:575 mai:576 maj:577 mak:578 mal:579 mam:580 man:581 mao:582 map:583
maq:584 mar:585 margaret:586 mary:587 mas:588 mat:589 mau:590 mav:591 maw:592 max:593 may:594
maz:595 mb:596 mc:597 md:598 me:599 mf:600 mg:601 mh:602 mi:603 mj:604 mk:605 ml:606 mm:607
mn:608 mo:609 mp:610 mq:611 mr:612 ms:613 mt:614 mu:615 mv:616 mw:617 mx:618 my:619 mz:620 n:621
na:622 nb:623 nc:624 nd:625 ne:626 nf:627 ng:628 nh:629 ni:630 nj:631 nk:632 nl:633 nm:634
nn:635 no:636 np:637 nq:638 nr:639 ns:640 nt:641 nu:642 nv:643 nw:644 nx:645 ny:646 nz:647 o:648
oa:649 ob:650 oc:651 od:652 oe:653 of:654 og:655 oh:656 oi:657 oj:658 ok:659 ol:660 om:661
on:662 oo:663 op:664 oq:665 or:666 os:667 ot:668 ou:669 ov:670 ow:671 ox:672 oy:673 oz:674 p:675
pa:676 pb:677 pc:678 pd:679 pe:680 pf:681 pg:682 ph:683 pi:684 pj:685 pk:686 pl:687 pm:688
pn:689 po:690 pp:691 pq:692 pr:693 ps:694 pt:695 pu:696 pv:697 pw:698 px:699 py:700 pz:701 q:702
qa:703 qb:704 qc:705 qd:706 qe:707 qf:708 qg:709 qh:710 qi:711 qj:712 qk:713 ql:714 qm:715
qn:716 qo:717 qp:718 qq:719 qr:720 qs:721 qt:722 qu:723 qv:724 qw:725 qx:726 qy:727 qz:728 r:729
ra:730 rb:731 rc:732 rd:733 re:734 rf:735 rg:736 rh:737 ri:738 rj:739 rk:740 rl:741 rm:742
rn:743 ro:744 robert:745 rp:746 rq:747 rr:748 rs:749 rt:750 ru:751 rv:752 rw:753 rx:754 ry:755
rz:756 s:757 sa:758 sb:759 sc:760 sd:761 se:762 sf:763 sg:764 sh:765 si:766 sj:767 sk:768 sl:769
sm:770 sn:771 so:772 sp:773 sq:774 sr:775 ss:776 st:777 su:778 sv:779 sw:780 sx:781 sy:782
sz:783 t:784 ta:785 tb:786 tc:787 td:788 te:789 tf:790 tg:791 th:792 ti:793 tj:794 tk:795 tl:796
tm:797 tn:798 to:799 tp:800 tq:801 tr:802 ts:803 tt:804 tu:805 tv:806 tw:807 tx:808 ty:809
tz:810 u:811 ua:812 ub:813 uc:814 ud:815 ue:816 uf:817 ug:818 uh:819 ui:820 uj:821 uk:822 ul:823
um:824 un:825 uo:826 up:827 uq:828 ur:829 us:830 ut:831 uu:832 uv:833 uw:834 ux:835 uy:836
uz:837 v:838 va:839 vb:840 vc:841 vd:842 ve:843 vf:844 vg:845 vh:846 vi:847 vj:848 vk:849 vl:850
vm:851 vn:852 vo:853 vp:854 vq:855 vr:856 vs:857 vt:858 vu:859 vv:860 vw:861 vx:862 vy:863
vz:864 w:865 wa:866 wb:867 wc:868 wd:869 we:870 wf:871 wg:872 wh:873 wi:874 wia:875 wib:876
wic:877 wid:878 wie:879 wif:880 wig:881 wih:882 wii:883 wij:884 wik:885 wil:886 william:887
wim:888 win:889 wio:890 wip:891 wiq:892 wir:893 wis:894 wit:895 wiu:896 wiv:897 wiw:898 wix:899
wiy:900 wiz:901 wj:902 wk:903 wl:904 wm:905 wn:906 wo:907 wp:908 wq:909 wr:910 ws:911 wt:912
wu:913 wv:914 ww:915 wx:916 wy:917 wz:918 x:919 xa:920 xb:921 xc:922 xd:923 xe:924 xf:925 xg:926
xh:927 xi:928 xj:929 xk:930 xl:931 xm:932 xn:933 xo:934 xp:935 xq:936 xr:937 xs:938 xt:939
xu:940 xv:941 xw:942 xx:943 xy:944 xz:945 y:946 ya:947 yb:948 yc:949 yd:950 ye:951 yf:952 yg:953
yh:954 yi:955 yj:956 yk:957 yl:958 ym:959 yn:960 yo:961 yp:962 yq:963 yr:964 ys:965 yt:966
yu:967 yv:968 yw:969 yx:970 yy:971 yz:972 z:973 za:974 zb:975 zc:976 zd:977 ze:978 zf:979 zg:980
zh:981 zi:982 zj:983 zk:984 zl:985 zm:986 zn:987 zo:988 zp:989 zq:990 zr:991 zs:992 zt:993
zu:994 zv:995 zw:996 zx:997 zy:998 zz:999
""")
_MDMIMN_PREFIX_MAXLEN = max(len(k) for k in _MDMIMN_NAME_PREFIX)
# MD / MI / MN: no middle name and first name not fully coded -> code of first unused letter.
_MDMIMN_UNUSED_LETTER = {chr(ord("a") + i): f"{i + 1:03d}" for i in range(26)}
# MD / MI / MN month+day codes, key mmdd (dd 00 = day unknown).
_MDMIMN_DOB = _parse_table("""
0100:001 0101:002 0102:007 0103:010 0104:012 0105:017 0106:020 0107:022 0108:025 0109:027
0110:030 0111:032 0112:035 0113:037 0114:040 0115:042 0116:045 0117:047 0118:050 0119:052
0120:055 0121:057 0122:060 0123:062 0124:065 0125:067 0126:070 0127:072 0128:075 0129:077
0130:080 0131:082 0200:085 0201:086 0202:088 0203:091 0204:093 0205:096 0206:098 0207:101
0208:103 0209:106 0210:108 0211:111 0212:113 0213:116 0214:118 0215:121 0216:123 0217:126
0218:128 0219:131 0220:133 0221:136 0222:138 0223:141 0224:143 0225:146 0226:148 0227:151
0228:153 0229:156 0300:158 0301:159 0302:162 0303:164 0304:167 0305:169 0306:172 0307:174
0308:177 0309:182 0310:184 0311:187 0312:189 0313:192 0314:194 0315:197 0316:199 0317:202
0318:204 0319:207 0320:227 0321:229 0322:232 0323:234 0324:237 0325:239 0326:242 0327:244
0328:247 0329:249 0330:252 0331:254 0400:257 0401:258 0402:260 0403:263 0404:265 0405:268
0406:270 0407:273 0408:275 0409:278 0410:280 0411:283 0412:285 0413:288 0414:290 0415:293
0416:295 0417:298 0418:300 0419:303 0420:305 0421:308 0422:310 0423:313 0424:315 0425:318
0426:320 0427:323 0428:325 0429:328 0430:330 0500:333 0501:334 0502:336 0503:339 0504:341
0505:344 0506:346 0507:349 0508:351 0509:354 0510:356 0511:359 0512:361 0513:364 0514:366
0515:369 0516:371 0517:374 0518:376 0519:379 0520:381 0521:384 0522:386 0523:389 0524:391
0525:394 0526:396 0527:399 0528:401 0529:404 0530:406 0531:409 0600:411 0601:412 0602:415
0603:417 0604:420 0605:422 0606:425 0607:427 0608:430 0609:432 0610:435 0611:437 0612:440
0613:442 0614:445 0615:447 0616:450 0617:452 0618:467 0619:470 0620:472 0621:475 0622:477
0623:480 0624:482 0625:497 0626:500 0627:502 0628:505 0629:507 0630:517 0700:520 0701:521
0702:523 0703:526 0704:528 0705:534 0706:537 0707:539 0708:542 0709:544 0710:547 0711:549
0712:552 0713:554 0714:557 0715:559 0716:562 0717:564 0718:567 0719:569 0720:572 0721:574
0722:577 0723:579 0724:582 0725:584 0726:587 0727:589 0728:592 0729:594 0730:597 0731:599
0800:602 0801:603 0802:605 0803:608 0804:610 0805:613 0806:615 0807:618 0808:620 0809:623
0810:625 0811:628 0812:630 0813:633 0814:635 0815:638 0816:640 0817:643 0818:645 0819:648
0820:650 0821:653 0822:655 0823:658 0824:660 0825:663 0826:665 0827:668 0828:670 0829:673
0830:675 0831:678 0900:680 0901:681 0902:684 0903:686 0904:689 0905:691 0906:694 0907:696
0908:699 0909:701 0910:704 0911:706 0912:709 0913:711 0914:714 0915:716 0916:719 0917:721
0918:724 0919:726 0920:729 0921:731 0922:734 0923:736 0924:739 0925:741 0926:744 0927:746
0928:749 0929:751 0930:754 1000:756 1001:757 1002:760 1003:762 1004:765 1005:767 1006:770
1007:772 1008:775 1009:777 1010:780 1011:782 1012:785 1013:787 1014:790 1015:792 1016:797
1017:800 1018:802 1019:807 1020:810 1021:812 1022:815 1023:817 1024:820 1025:822 1026:825
1027:827 1028:830 1029:832 1030:835 1031:837 1100:840 1101:841 1102:843 1103:846 1104:848
1105:851 1106:853 1107:856 1108:858 1109:861 1110:863 1111:866 1112:868 1113:871 1114:873
1115:876 1116:878 1117:881 1118:883 1119:886 1120:888 1121:891 1122:893 1123:896 1124:898
1125:901 1126:903 1127:906 1128:908 1129:911 1130:913 1200:916 1201:917 1202:919 1203:922
1204:924 1205:927 1206:929 1207:932 1208:934 1209:937 1210:939 1211:942 1212:944 1213:947
1214:949 1215:952 1216:954 1217:957 1218:959 1219:962 1220:964 1221:967 1222:969 1223:972
1224:974 1225:977 1226:983 1227:985 1228:990 1229:993 1230:995 1231:998
""")

# NJ first-name codes: PARTIAL table (Morse lists only names he had examples for).
_NJ_FIRST_NAMES = _parse_table("""
AARON:000 ABIR:004 ABRAHAM:005 ADRIAN:011 ALAN:015 ALBERTO:017 ALEXANDER:019 ALLEN:027
ANDREW:042 ANDY:043 ANGELA:043 ANNA:047 ANNETTE:050 ANTHONY:053 ARIEL:058 BARBARA:073
BERNICE:085 BESMIR:088 BHARAT:093 BONNIE:094 BRIAN:096 BYRON:104 CAMDEN:109 CAROL:113
CATHERINE:115 CHAD:120 CHARLES:120 CHAYA:122 CHOO:124 CHRISTINA:124 CHRISTOPHER:124 CLAIRE:126
CLYDE:133 COLLEEN:134 CYNTHIA:144 DANIEL:153 DARREN:156 DAVID:156 DAWN:157 DEBORAH:158
DENISE:162 DENNIS:163 DIANE:167 DINAH:169 DOMINIC:172 DONALD:173 DONNA:174 DOROTHY:178
DUSTIN:184 DYLAN:185 EDMOND:190 EDWARD:192 EDWIN:193 EILEEN:197 ELIZABETH:212 EMILY:224 ERIC:232
ESTHER:239 EVA:250 FRANKLIN:267 GABRIEL:270 GARY:274 GENEVA:276 GERARD:279 GINA:288 GLENN:292
GORDON:297 GUSTAVO:308 HARRY:316 HAZEL:319 HEATHER:320 HYOSOON:353 IRA:364 ISHA:374 ISMAEL:375
IVONNE:378 JACK:380 JACLYN:381 JAMES:383 JANET:384 JASON:388 JAY:390 JAZMINE:392 JEANNE:392
JEFFREY:393 JENNIFER:395 JEROME:396 JERYL:400 JESSICA:400 JOANNE:402 JOHN:407 JONATHAN:409
JORDAN:410 JOSEPH:410 JOSHUA:411 JOYCE:414 JUAN:415 JUDITH:417 JULIAN:420 JUNG:422 KALPANA:424
KAMINI:424 KAREN:424 KARL:424 KATHERINE:427 KATHLEEN:427 KAYLEE:429 KENNETH:431 KEISHIA:432
KEVIN:433 KIERAN:434 KIMBERLY:435 KRISTIE:437 KRISTINA:437 KYLE:438 LAUREN:443 LANA:456
LEVARN:465 LI:467 LIAM:467 LILI:469 LOIS:481 LOREN:484 LORRAINE:487 LUCIE:490 LYNN:500
MACKENZ:503 MAHESH:509 MAIASIA:510 MARCI:517 MARGARET:518 MARIA:519 MARISA:519 MARK:521 MARY:527
MASSIMO:528 MATTHEW:529 MAURICE:531 MEDORA:537 MEGHAN:537 MICHAEL:544 MILAGROS:547 MILDRED:547
MISHEL:549 NANCY:557 NEELA:584 NICHOLAS:590 NICOLE:591 NIDHI:591 NILABEN:592 NIRMAL:594 NOAH:594
PATRICE:617 PATRICK:617 PETER:625 PHYLLIS:629 PIETRO:630 POOJA:632 RANDOLPH:640 RASHMI:642
RAYMOND:643 REBECCA:645 RENA:647 RICHARD:655 RITESH:658 ROBERT:658 ROBIN:659 ROGER:664
ROLANDA:665 RONALD:668 ROSINA:672 RUTH:681 RYAN:682 SANKET:691 SAPAN:691 SARA:691 SCHUYLER:693
SEAN:695 SHARON:703 SHAYNE:704 SHELLEY:705 SMITA:717 SONAK:718 STEPHEN:722 SUSAN:727 TAMMY:732
TERRENCE:733 TERRY:733 THEODORE:738 THOMAS:740 TIMOTHY:742 VALERIE:761 VELON:763 VICTORIA:767
VITO:772 WARREN:778 WILLIAM:785 WILSON:785 WOONGHI:788 XAVIER:788 YASSER:789 YESENIA:789
YOOJUNG:790 YVETTE:790 YVONNE:790
""")
_NJ_MIDDLE_INITIAL = {"": "00"} | dict(zip(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    ("61", "62", "63", "64", "65", "66", "67", "68", "69", "71", "72", "73", "74", "75", "76",
     "77", "78", "79", "82", "83", "84", "85", "86", "87", "88", "89"),
))

# WA legacy month codes (table 1, alternate table 2 for duplicates) and day codes.
_WA_MONTH1 = "BCDJKLMNOPQR"
_WA_MONTH2 = "STU123456789"
_WA_DAY = "ABCDEFGHZSJKLMNWPQR0123456789TU"  # index 0 = day 1


def _wa_value(ch: str) -> int:
    if ch.isdigit():
        return int(ch)
    if ch == "*":
        return 4
    if "A" <= ch <= "I":
        return ord(ch) - ord("A") + 1
    if "J" <= ch <= "R":
        return ord(ch) - ord("J") + 1
    if "S" <= ch <= "Z":
        return ord(ch) - ord("S") + 2
    raise ValueError(ch)


def _wa_check_digits(core11: str) -> set[str]:
    """Accepted check digits for an 11-character WA core (check digit removed).

    Morse adds values at even 0-based positions, subtracts odd ones, and takes
    JavaScript ``% 10``, which is negative for a negative sum. How DOL treats a
    negative sum is undocumented, so both ``sum mod 10`` and ``|sum| mod 10`` are
    accepted.
    """
    total = sum(_wa_value(c) if i % 2 == 0 else -_wa_value(c) for i, c in enumerate(core11))
    return {str(total % 10), str(abs(total) % 10)}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def normalise_number(number: str) -> str:
    """Upper-case and remove whitespace, hyphens and asterisks."""
    return re.sub(r"[\s\-*]", "", (number or "").upper())


def _norm_sex(sex: str | None) -> str | None:
    if sex is None:
        return None
    s = sex.strip().upper()
    if s in ("M", "MALE", "1"):  # AAMVA DBC: 1 = male, 2 = female
        return "M"
    if s in ("F", "FEMALE", "2"):
        return "F"
    return None


def _yy(d: date) -> str:
    return f"{d.year % 100:02d}"


def _check(name: str, expected: str | None, actual: str) -> EncodedCheck:
    return EncodedCheck(name, expected, actual, None if expected is None else expected == actual)


def _first_name_code_flilwi(first: str) -> int:
    f = _letters(first)
    if not f:
        return 0
    return _FLILWI_FIRST_NAMES.get(f, _FLILWI_FIRST_INITIAL[f[0]])


def _date_code(d: date, sex: str, mult: int, female_add: int) -> int:
    return (d.month - 1) * mult + d.day + (female_add if sex == "F" else 0)


def _decode_date_code(code: int, mult: int, female_add: int) -> list[tuple[str, int, int]]:
    out = []
    for sex, off in (("M", 0), ("F", female_add)):
        v = code - off
        if v <= 0:
            continue
        month, day = (v - 1) // mult + 1, (v - 1) % mult + 1
        if 1 <= month <= 12 and 1 <= day <= 31:
            out.append((sex, month, day))
    return out


# ---------------------------------------------------------------------------
# Per-state encoded checks. Each returns (checks, notes).
# ---------------------------------------------------------------------------

def _soundex_checks(n: str, last_name: str | None) -> list[EncodedCheck]:
    actual = n[:4]
    checks = [EncodedCheck("soundex_valid", "letter + 3 digits 0-6", actual, _valid_soundex(actual))]
    checks.append(_check("soundex_surname", soundex(last_name), actual))
    return checks


def _flilwi(state, n, last_name, first_name, middle_name, dob, sex, issue_date):
    notes: list[str] = []
    mult, female_add = (31, 600) if state == "IL" else (40, 500)
    checks = _soundex_checks(n, last_name)

    fff = n[4:7]
    if first_name is None:
        checks.append(EncodedCheck("first_middle_code", None, fff, None))
    elif middle_name is None:
        # Middle-initial code is 0-19 and first-name codes are multiples of 20,
        # so the first-name part can be checked on its own.
        actual_first = int(fff) - int(fff) % 20
        checks.append(_check("first_name_code", f"{_first_name_code_flilwi(first_name):03d}", f"{actual_first:03d}"))
        notes.append("Middle name not supplied, so only the first-name part of digits 5-7 was checked.")
    else:
        m = _letters(middle_name)
        code = _first_name_code_flilwi(first_name) + (_FLILWI_MIDDLE_INITIAL[m[0]] if m else 0)
        checks.append(_check("first_middle_code", f"{code:03d}", fff))

    yy, ddd = n[7:9], n[9:12]
    checks.append(_check("birth_year", _yy(dob) if dob else None, yy))
    decodable = bool(_decode_date_code(int(ddd), mult, female_add))
    checks.append(EncodedCheck("date_code_valid", "decodes to a month/day", ddd, decodable))
    sx = _norm_sex(sex)
    if dob is None:
        checks.append(EncodedCheck("birth_month_day_sex", None, ddd, None))
    elif sx is None:
        options = {f"{_date_code(dob, s, mult, female_add):03d}" for s in ("M", "F")}
        checks.append(EncodedCheck("birth_month_day_sex", " or ".join(sorted(options)), ddd, ddd in options))
        notes.append("Sex not supplied, so the date code was accepted for either sex.")
    else:
        checks.append(_check("birth_month_day_sex", f"{_date_code(dob, sx, mult, female_add):03d}", ddd))

    if state == "FL":
        notes.append("Florida's 13th character is not encoded (meaning undocumented); it is not checked.")
        if issue_date is not None and issue_date >= _FL_RANDOM_FROM:
            checks = [EncodedCheck(c.name, c.expected, c.actual, None) for c in checks]
            notes.append(
                "Florida cards issued on or after 31 July 2024 carry a new number with at least four "
                "randomly generated digits (FLHSMV, 19 July 2024), so the encoded checks stand down."
            )
        elif any(c.ok is False for c in checks):
            notes.append(
                "Florida has issued numbers with at least four random digits since 31 July 2024 on every "
                "new, renewed or replaced card; if the card was issued on or after that date this mismatch "
                "is expected. Review flag only."
            )
    elif state == "IL":
        if len(n) == 13:
            notes.append("Illinois 1 letter + 12 digit variant: the extra digit is unexplained; positions 1-12 were checked as the 11-digit layout.")
        if any(c.ok is False for c in checks):
            notes.append("Illinois encoding is reverse-engineered (Morse/De Smet), not published by the state. Review flag only.")
    elif state == "WI":
        notes.append("Wisconsin's last two digits are not encoded (meaning undocumented); they are not checked.")
        if any(c.ok is False for c in checks):
            notes.append("Wisconsin encoding is reverse-engineered (Morse/De Smet), not published by the state. Review flag only.")
    return checks, notes


def _mdmimn_name_code(name: str) -> tuple[str, bool, str]:
    """Return (code, fully_coded, first_unused_letter) using the longest matching prefix."""
    f = _letters(name).lower()
    for length in range(min(len(f), _MDMIMN_PREFIX_MAXLEN), 0, -1):
        code = _MDMIMN_NAME_PREFIX.get(f[:length])
        if code is not None:
            return code, length == len(f), (f[length] if length < len(f) else "")
    return "000", False, ""


def _mdmimn(state, n, last_name, first_name, middle_name, dob, sex, issue_date):
    notes: list[str] = []
    if state == "MI" and n[1:4] == "900":
        notes.append(
            "Michigan 900-series number (letter + 900...): 900 is not a possible Soundex code, so this series "
            "is not name-encoded. Its origin is unexplained in the sources; encoded checks were not run."
        )
        return [EncodedCheck("soundex_surname", None, n[:4], None)], notes

    checks = _soundex_checks(n, last_name)
    fff, mmm, ddd = n[4:7], n[7:10], n[10:13]
    if first_name is None:
        checks.append(EncodedCheck("first_name_code", None, fff, None))
        checks.append(EncodedCheck("middle_name_code", None, mmm, None))
    else:
        code, fully, unused = _mdmimn_name_code(first_name)
        checks.append(_check("first_name_code", code, fff))
        if middle_name is None:
            checks.append(EncodedCheck("middle_name_code", None, mmm, None))
            notes.append("Middle name not supplied, so digits 8-10 were not checked.")
        elif _letters(middle_name):
            checks.append(_check("middle_name_code", _mdmimn_name_code(middle_name)[0], mmm))
        else:
            expected = "000" if fully else _MDMIMN_UNUSED_LETTER.get(unused, "000")
            checks.append(_check("middle_name_code", expected, mmm))
    checks.append(_check("birth_month_day", _MDMIMN_DOB.get(f"{dob.month:02d}{dob.day:02d}") if dob else None, ddd))
    notes.append(f"{state} numbers do not encode birth year or sex.")

    failed = any(c.ok is False for c in checks)
    if state == "MN":
        if issue_date is not None and issue_date >= _MN_STOPPED and failed:
            checks = [c if c.ok is not False else EncodedCheck(c.name, c.expected, c.actual, None) for c in checks]
            notes.append(
                "Minnesota stopped encoding new numbers around 2004 (research notes; Morse labels the scheme "
                "'pre 2005'). Older encoded numbers carry forward, so passing checks are kept, but mismatches on "
                "a card issued since 2004 are stood down."
            )
        elif failed:
            notes.append(
                "Minnesota stopped encoding new numbers around 2004; a number first assigned after that is "
                "not name/DOB-based, so this mismatch may be expected. Review flag only."
            )
    elif state == "MI" and failed:
        notes.append(
            "Michigan uses series that are not Soundex-encoded (the unexplained 900-series, and the "
            "undocumented 1 letter + 10 digit shape), and the tables are reverse-engineered (Morse/De Smet). "
            "Review flag only."
        )
    elif state == "MD" and failed:
        notes.append(
            "Maryland legacy Soundex numbers are being replaced by random 'MD' + 11 character MD IDs at the "
            "next issuance; legacy encoding tables are reverse-engineered (Morse/De Smet). Review flag only."
        )
    return checks, notes


def _nj(n, last_name, first_name, middle_name, dob, sex):
    notes: list[str] = []
    checks = [_check("surname_initial", _letters(last_name)[:1] or None, n[0])]
    if first_name is None:
        checks.append(EncodedCheck("first_name_code", None, n[5:8], None))
    else:
        code = _NJ_FIRST_NAMES.get(_letters(first_name))
        checks.append(EncodedCheck("first_name_code", code, n[5:8], None if code is None else code == n[5:8]))
        if code is None:
            notes.append("New Jersey first-name table is partial; this first name is not in it, so digits 6-8 were not checked.")
    if middle_name is None:
        checks.append(EncodedCheck("middle_initial_code", None, n[8:10], None))
    else:
        checks.append(_check("middle_initial_code", _NJ_MIDDLE_INITIAL.get(_letters(middle_name)[:1]), n[8:10]))
    sx = _norm_sex(sex)
    mm = n[10:12]
    if dob is None:
        checks.append(EncodedCheck("birth_month_sex", None, mm, None))
    elif sx is None:
        options = {f"{dob.month:02d}", f"{dob.month + 50:02d}"}
        checks.append(EncodedCheck("birth_month_sex", " or ".join(sorted(options)), mm, mm in options))
        notes.append("Sex not supplied, so the birth month was accepted with or without the +50 female offset.")
    else:
        checks.append(_check("birth_month_sex", f"{dob.month + (50 if sx == 'F' else 0):02d}", mm))
    checks.append(_check("birth_year", _yy(dob) if dob else None, n[12:14]))
    notes.append("New Jersey digits 2-5 (surname encoding) are unknown and digit 15 is eye colour; neither is checked.")
    if any(c.ok is False for c in checks):
        notes.append("New Jersey layout is reverse-engineered (Morse/De Smet), not published by the state. Review flag only.")
    return checks, notes


def _wa(raw_compact, n, last_name, first_name, middle_name, dob, issue_date):
    notes: list[str] = []
    m = re.fullmatch(r"([A-Z]{1,7})(\d{2})(\d)([A-Z0-9])([A-Z0-9])", n)
    if not m:
        notes.append("Washington legacy number does not split into name + year + check + month + day; encoded checks not run.")
        return [], notes
    letters, yy, check, month_code, day_code = m.groups()
    checks: list[EncodedCheck] = []

    surname5 = (_letters(last_name)[:5] + "*****")[:5] if last_name else None
    fi = (_letters(first_name)[:1] or "*") if first_name is not None else None
    mi = (_letters(middle_name)[:1] or "*") if middle_name is not None else None
    if surname5 is None or fi is None:
        checks.append(EncodedCheck("name_prefix", None, letters, None))
    else:
        exp = (surname5 + fi + (mi or "")).replace("*", "")
        if mi is None:
            notes.append("Middle name not supplied, so the middle initial was not checked.")
            ok = letters.startswith(exp) and len(letters) <= len(exp) + 1
        else:
            ok = letters == exp
        checks.append(EncodedCheck("name_prefix", exp, letters, ok))

    checks.append(_check("birth_year", f"{(100 - dob.year % 100) % 100:02d}" if dob else None, yy))
    if dob is None:
        checks.append(EncodedCheck("birth_month_day", None, month_code + day_code, None))
    else:
        opts = {_WA_MONTH1[dob.month - 1] + _WA_DAY[dob.day - 1], _WA_MONTH2[dob.month - 1] + _WA_DAY[dob.day - 1]}
        checks.append(EncodedCheck("birth_month_day", " or ".join(sorted(opts)), month_code + day_code, month_code + day_code in opts))

    core = None
    if len(raw_compact) == 12:
        core = raw_compact[:9] + raw_compact[10:]
    elif surname5 is not None and fi is not None and mi is not None:
        core = surname5 + fi + mi + yy + month_code + day_code
    if core is None:
        checks.append(EncodedCheck("check_digit", None, check, None))
        notes.append("Washington check digit needs the 12-character number with its * padding, or the full name; not checked.")
    else:
        try:
            accepted = _wa_check_digits(core)
            checks.append(EncodedCheck("check_digit", " or ".join(sorted(accepted)), check, check in accepted))
        except ValueError:
            checks.append(EncodedCheck("check_digit", None, check, None))

    if any(c.ok is False for c in checks):
        notes.append(
            "Washington legacy encoding is reverse-engineered (Morse/De Smet); DOL uses an alternate month table "
            "and possibly other changes to separate duplicates. Review flag only."
        )
    if issue_date is not None and issue_date >= _WA_WDL_FROM:
        notes.append("Washington cards issued from 4 September 2018 should carry a WDL number; a legacy number on a newer card deserves a look.")
    return checks, notes


def _nh(n, last_name, first_name, dob):
    s = _letters(last_name)
    checks = [
        _check("birth_month", f"{dob.month:02d}" if dob else None, n[0:2]),
        _check("surname_first_last_letters", (s[0] + s[-1]) if len(s) >= 2 else None, n[2:4]),
        _check("first_initial", _letters(first_name)[:1] or None, n[4]),
        _check("birth_year", _yy(dob) if dob else None, n[5:7]),
        _check("birth_day", f"{dob.day:02d}" if dob else None, n[7:9]),
    ]
    notes = ["New Hampshire legacy layout from Morse and Skyhigh; the last digit (duplicate breaker) is not checked."]
    if any(c.ok is False for c in checks):
        notes.append("New Hampshire layout is not published by the state. Review flag only.")
    return checks, notes


def _nd(n, last_name, dob):
    s = _letters(last_name)
    checks = [
        _check("surname_prefix", (s[:3] + "XX")[:3] if len(s) >= 2 else None, n[:3]),
        _check("birth_year", _yy(dob) if dob else None, n[3:5]),
    ]
    notes = ["North Dakota encoding (first 3 surname letters, X-padded, + birth year) is single source (Skyhigh)."]
    if any(c.ok is False for c in checks):
        notes.append("Single-source encoding: treat this mismatch as a weak review flag.")
    return checks, notes


def _mt(n, dob):
    checks = [
        _check("birth_month", f"{dob.month:02d}" if dob else None, n[0:2]),
        _check("birth_year", f"{dob.year:04d}" if dob else None, n[5:9]),
        _check("birth_day", f"{dob.day:02d}" if dob else None, n[11:13]),
    ]
    notes = ["Montana 13-digit layout (MM + 3 random + YYYY + 41 + DD) is single source (Skyhigh)."]
    if any(c.ok is False for c in checks):
        notes.append("Single-source encoding: treat this mismatch as a weak review flag.")
    return checks, notes


def _ky(n, last_name):
    checks = [_check("surname_initial", _letters(last_name)[:1] or None, n[0])]
    notes = ["Kentucky leading letter = surname initial is unconfirmed (used in the workspace script, no published source)."]
    if checks[0].ok is False:
        notes.append("Unconfirmed rule: treat this mismatch as a weak review flag.")
    return checks, notes


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def check_license_number(
    state: str,
    number: str,
    *,
    last_name: str | None = None,
    first_name: str | None = None,
    middle_name: str | None = None,
    date_of_birth: date | None = None,
    sex: str | None = None,
    issue_date: date | None = None,
) -> LicenseFormatResult:
    """Check a licence number's shape and, where the state encodes it, name/DOB.

    ``middle_name=None`` means "not known"; pass ``""`` when the card shows no
    middle name. ``sex`` accepts M/F, MALE/FEMALE or AAMVA 1/2. ``issue_date`` is
    the card's issue date and lets checks stand down where a state stopped
    encoding (Florida from 31 July 2024, Minnesota from about 2004).
    """
    st = (state or "").strip().upper()
    raw_compact = re.sub(r"[\s\-]", "", (number or "").upper())
    n = normalise_number(number)

    patterns = _COMPILED.get(st)
    if patterns is None:
        return LicenseFormatResult(st, n, False, None, None, (), (f"No licence number patterns on file for {st!r}.",))

    matched = next((desc for rx, desc in patterns if rx.fullmatch(n)), None)
    notes: list[str] = []
    if st in _SINGLE_SOURCE_STATES:
        notes.append(f"{st} patterns come from a single source (NTSI); a shape failure is weak evidence.")
    elif matched and "single source" in matched:
        notes.append("Matched a pattern found in only one source; it may be outdated or wrong.")
    if matched is None:
        notes.append("Number does not match any shape on file for this state. Formats change; review, do not reject outright.")

    checks: list[EncodedCheck] = []
    extra: list[str] = []
    dob = date_of_birth
    if st in ("FL", "IL", "WI") and matched and re.fullmatch(r"[A-Z]\d{11,13}", n):
        checks, extra = _flilwi(st, n, last_name, first_name, middle_name, dob, sex, issue_date)
    elif st in ("MI", "MN", "MD") and re.fullmatch(r"[A-Z]\d{12}", n):
        checks, extra = _mdmimn(st, n, last_name, first_name, middle_name, dob, sex, issue_date)
    elif st == "NJ" and matched:
        checks, extra = _nj(n, last_name, first_name, middle_name, dob, sex)
    elif st == "WA" and matched and not n.startswith("WDL"):
        checks, extra = _wa(raw_compact, n, last_name, first_name, middle_name, dob, issue_date)
    elif st == "NH" and re.fullmatch(r"\d{2}[A-Z]{3}\d{5}", n):
        checks, extra = _nh(n, last_name, first_name, dob)
    elif st == "ND" and re.fullmatch(r"[A-Z]{3}\d{6}", n):
        checks, extra = _nd(n, last_name, dob)
    elif st == "MT" and re.fullmatch(r"\d{13}", n):
        checks, extra = _mt(n, dob)
    elif st == "KY" and re.fullmatch(r"[A-Z]\d{8}", n):
        checks, extra = _ky(n, last_name)
    elif st == "MI" and matched and re.fullmatch(r"[A-Z]\d{10}", n):
        notes.append("Michigan 1 letter + 10 digit shape: encoding undocumented, not checked.")
    elif st == "MD" and n.startswith("MD"):
        notes.append("Maryland MD ID numbers are random; nothing is encoded.")
    elif st == "WA" and n.startswith("WDL"):
        notes.append("Washington WDL numbers are random; nothing is encoded.")

    return LicenseFormatResult(
        state=st,
        number=n,
        known_state=True,
        shape_ok=matched is not None,
        matched_pattern=matched,
        encoded_checks=tuple(checks),
        notes=tuple(notes + extra),
    )
