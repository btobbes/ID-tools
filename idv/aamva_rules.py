"""Validate a decoded PDF417 payload against the AAMVA DL/ID Card Design Standard.

Rules cite the 2020 edition (AAMVA version 10), Annex D: Table D.1 (header),
Table D.2 (subfile designator), Table D.3 (mandatory elements) and Table D.4
(optional elements). Mandatory sets for older versions come from those
editions' own tables. The standard defines formats, not cross-field checks, so
rules whose reference says "derived" are consequences of the definitions (for
example DDJ "date on which the cardholder turns 21").

Severity:
  fail  the payload contradicts the standard in a way a genuine issuer's
        encoder would not produce (impossible dates, unknown issuer)
  warn  a deviation that also occurs on genuine cards (padding, a missing
        truncation flag) and is worth a reviewer's glance
  info  context, never counted against the document

A clean report shows the barcode is well formed. It does not show the card is
genuine: the format is public and anyone can encode a conforming payload.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any

from aamva_pdf417.aamva import AAMVA_VERSIONS, ELEMENT_NAMES, AamvaError
from aamva_pdf417.comparison import BarcodeSnapshot, inspect_barcode_payload
from aamva_pdf417.iin import Issuer

D3 = "AAMVA 2020 Annex D, Table D.3"
D4 = "AAMVA 2020 Annex D, Table D.4"
D1 = "AAMVA 2020 Annex D, Table D.1"
D2 = "AAMVA 2020 Annex D, Table D.2"
DERIVED = "derived from AAMVA 2020 Annex D definitions"

# id: (name, kind, max length, table). kind F = fixed length, V = variable.
ELEMENTS: dict[str, tuple[str, str, int, str]] = {
    "DCA": ("jurisdiction-specific vehicle class", "V", 6, D3),
    "DCB": ("jurisdiction-specific restriction codes", "V", 12, D3),
    "DCD": ("jurisdiction-specific endorsement codes", "V", 5, D3),
    "DBA": ("document expiration date", "F", 8, D3),
    "DCS": ("customer family name", "V", 40, D3),
    "DAC": ("customer first name", "V", 40, D3),
    "DAD": ("customer middle name(s)", "V", 40, D3),
    "DBD": ("document issue date", "F", 8, D3),
    "DBB": ("date of birth", "F", 8, D3),
    "DBC": ("sex", "F", 1, D3),
    "DAY": ("eye color", "F", 3, D3),
    "DAU": ("height", "F", 6, D3),
    "DAG": ("address street 1", "V", 35, D3),
    "DAI": ("address city", "V", 20, D3),
    "DAJ": ("address jurisdiction code", "F", 2, D3),
    "DAK": ("address postal code", "F", 11, D3),
    "DAQ": ("customer ID number", "V", 25, D3),
    "DCF": ("document discriminator", "V", 25, D3),
    "DCG": ("country identification", "F", 3, D3),
    "DDE": ("family name truncation", "F", 1, D3),
    "DDF": ("first name truncation", "F", 1, D3),
    "DDG": ("middle name truncation", "F", 1, D3),
    "DAH": ("address street 2", "V", 35, D4),
    "DAZ": ("hair color", "V", 12, D4),
    "DCI": ("place of birth", "V", 33, D4),
    "DCJ": ("audit information", "V", 25, D4),
    "DCK": ("inventory control number", "V", 25, D4),
    "DBN": ("alias family name", "V", 10, D4),
    "DBG": ("alias given name", "V", 15, D4),
    "DBS": ("alias suffix name", "V", 5, D4),
    "DCU": ("name suffix", "V", 5, D4),
    "DCE": ("physical description weight range", "F", 1, D4),
    "DCL": ("race / ethnicity", "V", 3, D4),
    "DCM": ("standard vehicle classification", "F", 4, D4),
    "DCN": ("standard endorsement code", "F", 5, D4),
    "DCO": ("standard restriction code", "F", 12, D4),
    "DCP": ("jurisdiction-specific vehicle classification description", "V", 50, D4),
    "DCQ": ("jurisdiction-specific endorsement code description", "V", 50, D4),
    "DCR": ("jurisdiction-specific restriction code description", "V", 50, D4),
    "DDA": ("compliance type", "F", 1, D4),
    "DDB": ("card revision date", "F", 8, D4),
    "DDC": ("HAZMAT endorsement expiration date", "F", 8, D4),
    "DDD": ("limited duration document indicator", "F", 1, D4),
    "DAW": ("weight (pounds)", "F", 3, D4),
    "DAX": ("weight (kilograms)", "F", 3, D4),
    "DDH": ("under 18 until", "F", 8, D4),
    "DDI": ("under 19 until", "F", 8, D4),
    "DDJ": ("under 21 until", "F", 8, D4),
    "DDK": ("organ donor indicator", "F", 1, D4),
    "DDL": ("veteran indicator", "F", 1, D4),
}
# Ids used by earlier or later editions. Known, so not reported as unknown.
_OTHER_EDITION_IDS = {
    "DAA", "DAB", "DAE", "DAF", "DAL", "DAM", "DAN", "DAO", "DAP", "DAR", "DAS",
    "DAT", "DAV", "DBE", "DBF", "DBH", "DBI", "DBJ", "DBK", "DBL", "DBM", "DBO",
    "DBP", "DBQ", "DBR", "DCH", "DCT", "DDM", "DDN", "DDO", "DDP", "SIG", "SCV",
}
_EXTRA_NAMES = {
    "DAA": "customer full name",
    "DCT": "customer given names",
    "DCH": "federal commercial vehicle codes",
    "DAR": "license classification code",
    "DAS": "license restriction code",
    "DAT": "license endorsements code",
    "SIG": "digital signature",
}

_CORE = ("DBA", "DBD", "DBB", "DBC", "DAG", "DAI", "DAJ", "DAK", "DAQ")
_V4_PLUS = _CORE + (
    "DCS", "DAC", "DAD", "DAY", "DAU", "DCF", "DCG", "DDE", "DDF", "DDG",
)
_V2_V3 = _CORE + ("DCS", "DCT", "DAY", "DAU", "DCF", "DCG")
_DRIVER_ONLY = ("DCA", "DCB", "DCD")
# Missing one of these means the record cannot identify a person or document.
_CRITICAL = {"DAQ", "DBB", "DBA", "DCS", "DAC", "DAA", "DCT"}

_DATE_IDS = ("DBA", "DBD", "DBB", "DDB", "DDC", "DDH", "DDI", "DDJ")
_IDENTITY_DATES = {"DBA", "DBD", "DBB"}
_NO_VALUE = {"NONE", "UNAVL"}
# ANSI D-20 codes. The lists are not printed in the card design standard;
# these are the values open-source AAMVA parsers accept.
_EYE_CODES = {"BLK", "BLU", "BRO", "DIC", "GRY", "GRN", "HAZ", "MAR", "PNK", "UNK"}
_HAIR_CODES = {"BAL", "BLK", "BLN", "BRO", "GRY", "RED", "SDY", "WHI", "UNK"}
_SEX = {"1": "M", "2": "F", "9": "X"}
_TYPES = {"DL": "drivers_license", "EN": "drivers_license", "ID": "id_card"}


@dataclass(frozen=True)
class Finding:
    rule: str
    element: str | None
    severity: str
    message: str
    reference: str


@dataclass
class AamvaReport:
    parsed: bool
    standard_format: bool = False
    header: dict[str, Any] = field(default_factory=dict)
    issuer: Issuer | None = None
    subfile_type: str | None = None
    document_type: str = "unknown"
    elements: list[dict[str, str]] = field(default_factory=list)
    fields: dict[str, Any] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    snapshot: BarcodeSnapshot | None = None

    def count(self, severity: str) -> int:
        return sum(1 for finding in self.findings if finding.severity == severity)

    def to_json(self) -> dict[str, Any]:
        return {
            "findings": [asdict(finding) for finding in self.findings],
            "elements": self.elements,
            "header": self.header,
        }


def element_name(element_id: str) -> str:
    if element_id in ELEMENTS:
        return ELEMENTS[element_id][0]
    return _EXTRA_NAMES.get(element_id) or ELEMENT_NAMES.get(element_id, "")


def parse_date(value: str, *, year_first: bool) -> date | None:
    if not re.fullmatch(r"\d{8}", value):
        return None
    try:
        if year_first:
            return date(int(value[:4]), int(value[4:6]), int(value[6:]))
        return date(int(value[4:]), int(value[:2]), int(value[2:4]))
    except ValueError:
        return None


def add_years(start: date, years: int) -> tuple[date, ...]:
    """Birthday ``years`` later. A 29 February birthday may count as either day."""
    try:
        return (start.replace(year=start.year + years),)
    except ValueError:
        return (date(start.year + years, 2, 28), date(start.year + years, 3, 1))


# AAMVA DL/ID-2000 (version 01) and earlier: the header has no jurisdiction
# version field, so it is 19 bytes and the first designator starts at byte 19.
# Cards of that era also used the file type "AAMVA" (Connecticut, Maryland) and
# a file separator 0x1C where later editions use the record separator 0x1E
# (South Carolina's own specimen barcode does).
_V01_HEADER = re.compile(
    r"^@\n(?P<separator>[\x1e\x1c])\r(?P<file_type>ANSI |AAMVA)(?P<iin>\d{6})"
    r"(?P<version>0[01])(?P<entries>\d{2})(?=(?:DL|ID|Z[A-Z])\d{8})",
    re.DOTALL,
)
_V01_HEADER_LENGTH = 19


def _read_v01(text: str) -> BarcodeSnapshot | None:
    """Recover the elements of a version 00/01 payload, or None if it is not one."""
    match = _V01_HEADER.match(text)
    if match is None:
        return None
    warnings = ["version 01 header: 19 bytes, no jurisdiction version field"]
    if match["file_type"] != "ANSI ":
        warnings.append(f"file type is {match['file_type']!r}, later editions use 'ANSI '")
    if match["separator"] != "\x1e":
        warnings.append("record separator is 0x1C, later editions use 0x1E")
    body = None
    for index in range(int(match["entries"])):
        start = _V01_HEADER_LENGTH + 10 * index
        chunk = text[start : start + 10]
        if chunk[:2] not in {"DL", "ID"} or not chunk[2:].isdigit():
            continue
        offset, length = int(chunk[2:6]), int(chunk[6:10])
        # Offsets of this era are often one or two bytes out, so look for the
        # subfile type near the stated offset before trusting it.
        found = text.find(chunk[:2], max(offset - 2, _V01_HEADER_LENGTH + 10), offset + 4)
        if found < 0:
            warnings.append(f"{chunk[:2]} designator points at byte {offset}, where no "
                            f"{chunk[:2]} subfile starts")
            continue
        if found != offset:
            warnings.append(f"{chunk[:2]} designator says byte {offset}; the subfile "
                            f"starts at byte {found}")
        body = text[found + 2 : found + max(length, 2)]
        break
    if body is None:
        scan = re.search(r"(?:DL|ID)(?=[A-Z]{3})", text[_V01_HEADER_LENGTH:])
        if scan is None:
            return None
        body = text[_V01_HEADER_LENGTH + scan.end():]
        warnings.append("no usable designator; recovered the subfile by scanning")
    elements = []
    for line in body.split("\r")[0].split("\n"):
        if len(line) >= 3 and re.fullmatch(r"[A-Z]{3}", line[:3]):
            elements.append((line[:3], line[3:]))
        elif line.strip():
            warnings.append(f"malformed data element {line[:12]!r}")
    if not elements:
        return None
    return BarcodeSnapshot(iin=match["iin"], file_type=match["file_type"],
                           elements=tuple(elements), warnings=tuple(warnings),
                           standard_format=False)


def validate_payload(payload: str | bytes, today: date | None = None) -> AamvaReport:
    today = today or date.today()
    try:
        snapshot = inspect_barcode_payload(payload)
    except AamvaError as exc:
        text = payload.decode("iso-8859-1") if isinstance(payload, bytes) else payload
        snapshot = _read_v01(text)
        if snapshot is None:
            report = AamvaReport(parsed=False)
            report.findings.append(
                Finding("header.unreadable", None, "fail",
                        f"The barcode text is not an AAMVA payload: {exc}.", D1)
            )
            return report

    report = AamvaReport(parsed=True, standard_format=snapshot.standard_format,
                         issuer=snapshot.issuer, snapshot=snapshot)
    add = report.findings.append
    text = payload.decode("iso-8859-1") if isinstance(payload, bytes) else payload
    version = int(text[15:17]) if text[15:17].isdigit() else -1
    legacy = not snapshot.standard_format and version < 2
    subfile_type = _subfile_type(text, snapshot)
    report.subfile_type = subfile_type
    report.document_type = _TYPES.get(subfile_type or "", "unknown")
    report.header = {
        "iin": snapshot.iin,
        "file_type": snapshot.file_type,
        "aamva_version": version,
        "aamva_version_name": AAMVA_VERSIONS.get(version),
        "jurisdiction_version": (int(text[17:19]) if text[17:19].isdigit() and not legacy
                                 else None),
        "entry_count": (int(text[17:19]) if legacy and text[17:19].isdigit()
                        else int(text[19:21]) if text[19:21].isdigit() else None),
        "subfile_type": subfile_type,
        "byte_length": len(text),
    }
    report.elements = [
        {"id": element_id, "name": element_name(element_id), "value": value}
        for element_id, value in snapshot.elements
    ]

    # -- header and structure --------------------------------------------
    if not snapshot.standard_format:
        add(Finding("header.nonstandard", None, "warn",
                    f"The header (file type {snapshot.file_type!r}) follows the AAMVA "
                    "DL/ID-2000 layout or earlier, which later editions replaced. No "
                    "card issued to that edition should still be valid.", D1))
    for warning in snapshot.warnings:
        rule = "issuer.address_state" if warning.startswith("IIN ") else "structure.designator"
        add(Finding(rule, "DAJ" if rule.startswith("issuer") else None, "warn",
                    warning[0].upper() + warning[1:] + ".",
                    DERIVED if rule.startswith("issuer") else D2))
    if report.issuer is None:
        add(Finding("issuer.unknown_iin", None, "fail",
                    f"Issuer identification number {snapshot.iin} is not on AAMVA's "
                    "published IIN list.", D1))
    if version not in AAMVA_VERSIONS:
        add(Finding("header.version", None, "warn",
                    f"AAMVA version {text[15:17]!r} is not a published version (00 to 12).", D1))
    elif version > 10:
        add(Finding("header.version", None, "info",
                    f"Encoded to AAMVA version {version:02d} ({AAMVA_VERSIONS[version]}); "
                    "checked against the version 10 element tables, which later "
                    "editions extend.", D1))
    if subfile_type not in _TYPES:
        add(Finding("structure.subfile_type", None, "fail",
                    "No DL, ID or EN subfile was found.", D2))
    elif subfile_type == "EN":
        add(Finding("structure.subfile_type", None, "info",
                    "Enhanced driver license subfile (EN).", D2))

    values: dict[str, str] = {}
    seen: set[str] = set()
    for element_id, value in snapshot.elements:
        if element_id in seen:
            add(Finding("element.duplicate", element_id, "warn",
                        f"{element_id} appears more than once.", DERIVED))
            continue
        seen.add(element_id)
        values[element_id] = value.strip()
        if (
            element_id not in ELEMENTS
            and element_id not in _OTHER_EDITION_IDS
            and not element_id.startswith("Z")
        ):
            add(Finding("element.unknown", element_id, "info",
                        f"{element_id} is not an element id in any AAMVA edition.", D4))

    # -- mandatory elements ----------------------------------------------
    if version >= 4:
        required = _V4_PLUS + (_DRIVER_ONLY if subfile_type in {"DL", "EN"} else ())
    elif version in {2, 3}:
        required = _V2_V3
    else:
        required = _CORE
    for element_id in required:
        if not values.get(element_id):
            severity = "fail" if element_id in _CRITICAL else "warn"
            if element_id in values and severity == "warn":
                continue  # an empty non-critical element is reported by its format rule
            state = "is empty" if element_id in values else "is missing"
            add(Finding("mandatory.missing", element_id, severity,
                        f"Mandatory element {element_id} ({element_name(element_id)}) "
                        f"{state} for AAMVA version {version:02d}.", D3))
    if version < 2 and not ({"DAA"} & values.keys() or {"DCS", "DAB"} & values.keys()):
        add(Finding("mandatory.missing", "DAA", "fail",
                    "No name element (DAA) is present.", "AAMVA DL/ID-2000, Annex D"))

    # -- formats ---------------------------------------------------------
    canadian = report.issuer is not None and report.issuer.country == "Canada"
    year_first = canadian or version < 2
    dates: dict[str, date] = {}
    for element_id, value in values.items():
        spec = ELEMENTS.get(element_id)
        if spec is None or value.upper() in _NO_VALUE or value == "":
            continue
        _name, _kind, max_length, table = spec
        if len(value) > max_length:
            add(Finding("format.length", element_id, "warn",
                        f"{element_id} is {len(value)} characters; the maximum is "
                        f"{max_length}.", table))
        if any(ord(char) < 0x20 or 0x7F <= ord(char) < 0xA0 for char in value):
            add(Finding("format.charset", element_id, "warn",
                        f"{element_id} contains control characters.", table))
        if element_id in _DATE_IDS:
            if element_id not in _IDENTITY_DATES and not value.strip("0 "):
                continue  # an all-zero optional date is how issuers write "none"
            parsed = parse_date(value, year_first=year_first)
            if parsed is None:
                swapped = parse_date(value, year_first=not year_first)
                expected = "CCYYMMDD" if year_first else "MMDDCCYY"
                if swapped is not None and 1900 <= swapped.year <= today.year + 100:
                    add(Finding("format.date_order", element_id, "warn",
                                f"{element_id} is {value!r}, which is not in the "
                                f"{expected} order this issuer should use.", table))
                    parsed = swapped
                else:
                    # Issuers often truncate or pad the card revision and
                    # endorsement dates; only the dates that identify the
                    # holder and the document's validity are worth a review.
                    add(Finding("format.date", element_id,
                                "fail" if element_id in _IDENTITY_DATES else "warn",
                                f"{element_id} is {value!r}, which is not a valid "
                                f"{expected} date.", table))
            if parsed is not None:
                dates[element_id] = parsed

    def expect(element_id: str, ok: bool, message: str, severity: str = "warn") -> None:
        value = values.get(element_id)
        if value is None or value.upper() in _NO_VALUE or ok:
            return
        if value == "" and legacy:
            return  # DL/ID-2000 cards space-fill elements they do not use
        add(Finding(f"format.{element_id}", element_id, severity,
                    message.format(value=value), ELEMENTS[element_id][3]))

    v = values.get
    allowed_sex = {"1", "2", "9"} if version >= 9 else {"1", "2"}
    expect("DBC", v("DBC", "") in allowed_sex,
           "DBC (sex) is {value!r}; allowed values are "
           + ("1, 2 or 9." if version >= 9 else "1 or 2."))
    if version >= 4:
        expect("DAU", bool(re.fullmatch(r"\d{3} (in|cm)", v("DAU", ""), re.I)),
               "DAU (height) is {value!r}; the format is three digits, a space, "
               "then in or cm.")
    expect("DAY", v("DAY", "").upper() in _EYE_CODES,
           "DAY (eye color) is {value!r}, which is not an ANSI D-20 eye color code.")
    if len(v("DAZ", "")) == 3:
        expect("DAZ", v("DAZ", "").upper() in _HAIR_CODES,
               "DAZ (hair color) is {value!r}, which is not an ANSI D-20 hair color code.")
    expect("DAJ", bool(re.fullmatch(r"[A-Za-z]{2}", v("DAJ", ""))),
           "DAJ (address jurisdiction) is {value!r}; it must be two letters.")
    expect("DCG", v("DCG", "").upper() in {"USA", "CAN", "CDN"},
           "DCG (country) is {value!r}; it must be USA or CAN.")
    if not canadian:
        expect("DAK", bool(re.fullmatch(r"\d{5}(-?\d{4})?", v("DAK", "").strip())),
               "DAK (postal code) is {value!r}; a U.S. code is 5 or 9 digits, "
               "zero-filled and padded to 11 characters.")
    for flag in ("DDE", "DDF", "DDG"):
        expect(flag, v(flag, "").upper() in {"T", "N", "U"},
               flag + " (name truncation) is {value!r}; allowed values are T, N or U.")
    expect("DDA", v("DDA", "").upper() in {"F", "N"},
           "DDA (compliance type) is {value!r}; allowed values are F or N.")
    for flag in ("DDD", "DDK", "DDL"):
        # The standard defines only 1 (the element is otherwise left out), but
        # Virginia, Arkansas and others write 0 or N for "does not apply".
        expect(flag, v(flag, "").upper() in {"1", "0", "N", ""},
               flag + " is {value!r}; the only defined value is 1.")
    for weight in ("DAW", "DAX"):
        expect(weight, bool(re.fullmatch(r"\d{1,3}", v(weight, ""))),
               weight + " (weight) is {value!r}; it must be up to three digits.")
    expect("DCE", bool(re.fullmatch(r"\d", v("DCE", ""))),
           "DCE (weight range) is {value!r}; it must be one digit, 0 to 9.")

    # -- date logic ------------------------------------------------------
    born, issued, expires = dates.get("DBB"), dates.get("DBD"), dates.get("DBA")

    def logic(rule: str, element_id: str, message: str, severity: str = "fail") -> None:
        add(Finding(f"logic.{rule}", element_id, severity, message, DERIVED))

    if born and born > today:
        logic("birth_in_future", "DBB", f"Date of birth {born.isoformat()} is in the future.")
    if born and today.year - born.year > 125:
        logic("birth_implausible", "DBB", f"Date of birth {born.isoformat()} is over 125 years ago.")
    if issued and issued > today:
        logic("issue_in_future", "DBD", f"Issue date {issued.isoformat()} is in the future.")
    if born and issued and issued <= born:
        logic("issue_before_birth", "DBD",
              f"Issue date {issued.isoformat()} is not after the date of birth {born.isoformat()}.")
    if issued and expires and expires < issued:
        logic("expiry_before_issue", "DBA",
              f"Expiration date {expires.isoformat()} is before the issue date {issued.isoformat()}.")
    revised = dates.get("DDB")
    if revised and revised > today:
        logic("revision_in_future", "DDB",
              f"Card revision date {revised.isoformat()} is in the future.", "warn")
    for element_id, years in (("DDH", 18), ("DDI", 19), ("DDJ", 21)):
        until = dates.get(element_id)
        if born and until and until not in add_years(born, years):
            logic("under_age_date", element_id,
                  f"{element_id} is {until.isoformat()} but the cardholder turns {years} "
                  f"on {add_years(born, years)[0].isoformat()}.")
    hazmat = dates.get("DDC")
    if hazmat and expires and hazmat > expires:
        logic("hazmat_after_expiry", "DDC",
              "HAZMAT endorsement expires after the document does.", "warn")

    # -- jurisdiction consistency ------------------------------------------
    if report.issuer is not None:
        country = v("DCG", "").upper()
        expected_country = {"USA": {"USA"}, "Canada": {"CAN", "CDN"}}.get(report.issuer.country)
        if country and expected_country and country not in expected_country:
            add(Finding("issuer.country", "DCG", "warn",
                        f"DCG is {country} but IIN {snapshot.iin} belongs to "
                        f"{report.issuer.name} ({report.issuer.country}).", DERIVED))
        for match in re.finditer(r"(?<=\d{4})(Z[A-Z])(?=\d{8})", text[21:21 + 10 * 9]):
            letter = match.group(1)[1]
            if report.issuer.name and letter != report.issuer.name[0].upper():
                add(Finding("issuer.jurisdiction_subfile", None, "warn",
                            f"Jurisdiction subfile {match.group(1)} does not carry the "
                            f"initial of {report.issuer.name}.", D2))

    # -- context -----------------------------------------------------------
    compliance = v("DDA", "").upper()
    if compliance == "F":
        add(Finding("context.real_id", "DDA", "info", "REAL ID compliant (DDA = F).", D4))
    elif compliance == "N":
        add(Finding("context.real_id", "DDA", "info", "Not REAL ID compliant (DDA = N).", D4))
    if v("DDD") == "1":
        add(Finding("context.limited_duration", "DDD", "info",
                    "Limited duration document (temporary lawful status).", D4))
    if "SIG" in values:
        add(Finding("context.signature", "SIG", "info",
                    "A digital signature element is present. It is not verified here.",
                    "AAMVA 2026 Annex D, Table D.4"))

    report.fields = _fields(values, dates, report, version)
    return report


def _subfile_type(text: str, snapshot: BarcodeSnapshot) -> str | None:
    for offset in range(21, min(len(text), 21 + 10 * 9), 10):
        chunk = text[offset : offset + 10]
        if chunk[:2] in _TYPES and chunk[2:].isdigit():
            return chunk[:2]
    match = re.search(r"(DL|ID|EN)(?=\d{8})", text[:60])
    if match:
        return match.group(1)
    if snapshot.elements:
        match = re.search(r"(DL|ID|EN)(?=[A-Z]{3})", text[21:])
        return match.group(1) if match else None
    return None


def _fields(values: dict[str, str], dates: dict[str, date], report: AamvaReport,
            version: int) -> dict[str, Any]:
    def text(element_id: str) -> str | None:
        value = values.get(element_id, "").strip()
        return None if not value or value.upper() in _NO_VALUE else value

    last, first, middle = text("DCS"), text("DAC"), text("DAD")
    if first is None and text("DCT"):
        given = re.split(r"[,\s]+", text("DCT") or "", maxsplit=1)
        first, middle = given[0], (given[1] if len(given) > 1 else None)
    if last is None and text("DAA"):
        full = text("DAA") or ""
        parts = [part.strip() for part in (full.split(",") if "," in full else full.split())]
        if "," in full:
            last, first = parts[0], (parts[1] if len(parts) > 1 else None)
            middle = " ".join(part for part in parts[2:] if part) or None
        elif parts:
            first, last = parts[0], parts[-1]
            middle = " ".join(parts[1:-1]) or None
    last = last or text("DAB")

    def day(element_id: str) -> str | None:
        return dates[element_id].isoformat() if element_id in dates else None

    height = text("DAU")
    if height and (match := re.fullmatch(r"(\d{3}) in", height, re.I)):
        inches = int(match.group(1))
        height = f"{inches // 12}'-{inches % 12:02d}\""
    elif height and version < 2 and (match := re.fullmatch(r"([3-8])(0\d|1[01])", height)):
        height = f"{match.group(1)}'-{match.group(2)}\""  # DL/ID-2000: feet then inches
    postal = re.sub(r"\s+", "", text("DAK") or "")
    if re.fullmatch(r"\d{9}", postal):
        postal = postal[:5] if postal.endswith("0000") else f"{postal[:5]}-{postal[5:]}"
    compliance = (values.get("DDA") or "").upper()
    return {
        "first_name": first,
        "middle_name": middle,
        "last_name": last,
        "name_suffix": text("DCU"),
        "date_of_birth": day("DBB"),
        "issue_date": day("DBD"),
        "expiration_date": day("DBA"),
        "document_number": text("DAQ"),
        "document_discriminator": text("DCF"),
        "street": " ".join(filter(None, (text("DAG"), text("DAH")))) or None,
        "city": text("DAI"),
        "state": text("DAJ"),
        "postal_code": postal or None,
        "country": text("DCG"),
        "sex": _SEX.get(values.get("DBC", ""), None),
        "height": height,
        "eye_color": text("DAY"),
        "hair_color": text("DAZ"),
        "weight_lbs": text("DAW"),
        "vehicle_class": text("DCA"),
        "restrictions": text("DCB"),
        "endorsements": text("DCD"),
        "real_id": {"F": True, "N": False}.get(compliance),
        "limited_duration": values.get("DDD") == "1",
    }
