"""Read and build AAMVA DL/ID PDF417 payloads.

The layout follows Annex D of the 2026 AAMVA DL/ID Card Design Standard
(D.12.3 Header and D.12.4 Subfile Designator). Offsets are zero-based.
The first byte of the file is offset 0.

``parse_payload`` reads a header even when the designators do not
describe the body, and it records those problems as warnings. The
checked-in sample is that kind of string. ``build_payload`` writes one
subfile whose offset and length match the bytes it writes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping, Sequence

from aamva_pdf417.iin import jurisdiction_for_iin

COMPLIANCE_INDICATOR = "@"
DATA_ELEMENT_SEPARATOR = "\n"
RECORD_SEPARATOR = "\x1e"
SEGMENT_TERMINATOR = "\r"
FILE_TYPE = "ANSI "
HEADER_LENGTH = 21
DESIGNATOR_LENGTH = 10

# Version numbers named in the 2026 standard's header field description.
AAMVA_VERSIONS = {
    0: "pre-DL/ID-2000",
    1: "DL/ID-2000",
    2: "Card Design Specification 1.0 (September 2003)",
    3: "Card Design Specification 2.0 (March 2005)",
    4: "Card Design Standard 1.0 (July 2009)",
    5: "Card Design Standard 1.0 (July 2010)",
    6: "Card Design Standard 1.0 (July 2011)",
    7: "Card Design Standard 1.0 (June 2012)",
    8: "Card Design Standard 1.0 (August 2013)",
    9: "Card Design Standard 1.0 (September 2016)",
    10: "Card Design Standard 1.0 (October 2020)",
    11: "Card Design Standard 1.0 (June 2025)",
    12: "Card Design Standard (2026 document, designated version 12)",
}

# Names taken from the mandatory and optional element tables in Annex D.
# Add an id here only when the wording comes from that standard.
ELEMENT_NAMES = {
    "DCA": "jurisdiction-specific vehicle class",
    "DCB": "jurisdiction-specific restriction codes",
    "DCD": "jurisdiction-specific endorsement codes",
    "DBA": "document expiration date",
    "DCS": "customer family name",
    "DAC": "customer first name",
    "DAD": "customer middle name",
    "DBD": "document issue date",
    "DBB": "date of birth",
    "DBC": "sex",
    "DAY": "eye color",
    "DAU": "height",
    "DAG": "street address",
    "DAI": "city",
    "DAJ": "address jurisdiction code",
    "DAK": "postal code",
    "DAQ": "customer ID number",
    "DCF": "document discriminator",
    "DCG": "country identification",
    "DDE": "family name truncation",
    "DDF": "first name truncation",
    "DDG": "middle name truncation",
    "DAZ": "hair color",
    "DCK": "inventory control number",
    "DDA": "compliance type",
    "DDB": "card revision date",
    "DAW": "weight (pounds)",
}

_SUBFILE_SCAN = re.compile(r"(?:DL|ID|Z[A-Z])[A-Z]{3}")
_ELEMENT_ID = re.compile(r"[A-Z]{3}")
_SUBFILE_TYPE = re.compile(r"[A-Z]{2}")


class AamvaError(ValueError):
    """The payload cannot be read, or a builder/comparison input is invalid."""


@dataclass(frozen=True)
class FileHeader:
    data_element_separator: str
    record_separator: str
    segment_terminator: str
    file_type: str
    iin: str
    aamva_version: int
    jurisdiction_version: int
    entry_count: int


@dataclass(frozen=True)
class SubfileDesignator:
    subfile_type: str
    offset: int
    length: int


@dataclass(frozen=True)
class Subfile:
    subfile_type: str
    elements: tuple[tuple[str, str], ...]
    start: int


@dataclass(frozen=True)
class AamvaRecord:
    header: FileHeader
    designators: tuple[SubfileDesignator, ...]
    subfiles: tuple[Subfile, ...]
    warnings: tuple[str, ...]
    byte_length: int

    @property
    def elements(self) -> tuple[tuple[str, str], ...]:
        """Elements from the DL or ID subfile, or the first subfile."""
        return _preferred_elements(self.subfiles)


@dataclass(frozen=True)
class ElementComparison:
    element_id: str
    expected_value: str
    actual_values: tuple[str, ...]

    @property
    def matches(self) -> bool:
        return (
            len(self.actual_values) == 1
            and self.actual_values[0] == self.expected_value
        )


def version_name(aamva_version: int) -> str:
    return AAMVA_VERSIONS.get(aamva_version, "unknown version")


def compare_elements(
    record: AamvaRecord,
    expected_elements: Mapping[str, str],
) -> tuple[ElementComparison, ...]:
    """Compare selected parsed elements with caller-normalized expected values.

    Results preserve duplicate values in the parsed record. A field matches
    only when it occurs exactly once and equals the expected value.
    """
    actual_by_id: dict[str, list[str]] = {}
    for element_id, value in record.elements:
        actual_by_id.setdefault(element_id, []).append(value)

    comparisons: list[ElementComparison] = []
    for element_id, expected_value in expected_elements.items():
        if not isinstance(element_id, str) or _ELEMENT_ID.fullmatch(element_id) is None:
            raise AamvaError(f"element id {element_id!r} must be 3 uppercase letters")
        if not isinstance(expected_value, str):
            raise AamvaError(f"expected value for {element_id} must be a str")
        comparisons.append(
            ElementComparison(
                element_id,
                expected_value,
                tuple(actual_by_id.get(element_id, ())),
            )
        )
    return tuple(comparisons)


def parse_payload(data: str | bytes) -> AamvaRecord:
    """Parse an AAMVA payload.

    Raises ``AamvaError`` when the 21-byte header is missing or not
    shaped like one. A designator whose offset and length run past the
    end of the file becomes a warning. If no designator yields a
    subfile, the parser scans for a DL, ID, or Z-subfile and warns
    that it did so.
    """
    text = _as_text(data)
    header = _parse_header(text)
    warnings: list[str] = []
    warnings.extend(_separator_warnings(header))

    designators, designator_warnings = _read_designators(text, header.entry_count)
    warnings.extend(designator_warnings)

    subfiles: list[Subfile] = []
    for designator in designators:
        end = designator.offset + designator.length
        if designator.offset < 0 or end > len(text):
            warnings.append(
                f"{designator.subfile_type} designator points at bytes "
                f"{designator.offset}:{end}, which is outside the "
                f"{len(text)}-byte payload"
            )
            continue
        raw = text[designator.offset : end]
        if raw[:2] != designator.subfile_type:
            warnings.append(
                f"designator type {designator.subfile_type} at offset "
                f"{designator.offset} but subfile starts with {raw[:2]!r}"
            )
        subfile_type, elements, element_warnings = _parse_elements(
            raw, header.data_element_separator, header.segment_terminator
        )
        warnings.extend(element_warnings)
        subfiles.append(
            Subfile(subfile_type, tuple(elements), designator.offset)
        )

    if not subfiles:
        match = _SUBFILE_SCAN.search(text, HEADER_LENGTH)
        if match is None:
            warnings.append("no DL, ID, or jurisdiction subfile found")
        else:
            start = match.start()
            subfile_type, elements, element_warnings = _parse_elements(
                text[start:],
                header.data_element_separator,
                header.segment_terminator,
            )
            warnings.append(
                f"no subfile fit the designators; recovered a {subfile_type} "
                f"subfile by scanning at byte {start}"
            )
            warnings.extend(element_warnings)
            subfiles.append(Subfile(subfile_type, tuple(elements), start))

    finished = tuple(subfiles)
    issuer_warning = _issuer_warning(header.iin, _preferred_elements(finished))
    if issuer_warning:
        warnings.append(issuer_warning)
    return AamvaRecord(
        header=header,
        designators=designators,
        subfiles=finished,
        warnings=tuple(warnings),
        byte_length=len(text),
    )


def build_payload(
    *,
    iin: str,
    aamva_version: int,
    jurisdiction_version: int,
    elements: Sequence[tuple[str, str]],
    subfile_type: str = "DL",
) -> str:
    """Build a one-subfile payload whose designator matches its body.

    The offset of that subfile is 31. Each element is followed by LF,
    and the subfile ends with CR. The CR is included in the length.
    """
    if not (isinstance(iin, str) and len(iin) == 6 and iin.isdigit()):
        raise AamvaError("IIN must be 6 digits")
    _check_version("AAMVA version", aamva_version)
    _check_version("jurisdiction version", jurisdiction_version)
    subfile = _build_subfile(subfile_type, elements)
    if len(subfile) > 9999:
        raise AamvaError("subfile longer than 9999 bytes")

    entry_count = 1
    header = (
        f"{COMPLIANCE_INDICATOR}{DATA_ELEMENT_SEPARATOR}{RECORD_SEPARATOR}"
        f"{SEGMENT_TERMINATOR}{FILE_TYPE}{iin}{aamva_version:02d}"
        f"{jurisdiction_version:02d}{entry_count:02d}"
    )
    if len(header) != HEADER_LENGTH:
        raise AamvaError(f"header is {len(header)} bytes, expected {HEADER_LENGTH}")
    offset = HEADER_LENGTH + DESIGNATOR_LENGTH
    designator = f"{subfile_type}{offset:04d}{len(subfile):04d}"
    return header + designator + subfile


def format_record(record: AamvaRecord) -> str:
    """Plain-text report used by the inspect command."""
    header = record.header
    issuer = jurisdiction_for_iin(header.iin)
    lines = [
        f"bytes: {record.byte_length}",
        f"iin: {header.iin}",
    ]
    if issuer is None:
        lines.append("issuer: unknown")
    elif issuer.abbreviation:
        lines.append(f"issuer: {issuer.name} ({issuer.abbreviation}, {issuer.country})")
    else:
        lines.append(f"issuer: {issuer.name} (no abbreviation published, {issuer.country})")
    lines.extend(
        [
            f"aamva_version: {header.aamva_version:02d}",
            f"aamva_version_name: {version_name(header.aamva_version)}",
            f"jurisdiction_version: {header.jurisdiction_version:02d}",
            f"entry_count: {header.entry_count}",
            "designators:",
        ]
    )
    if not record.designators:
        lines.append("  (none)")
    for designator in record.designators:
        end = designator.offset + designator.length
        in_range = 0 <= designator.offset and end <= record.byte_length
        lines.append(
            f"  {designator.subfile_type} offset={designator.offset} "
            f"length={designator.length} in_range={str(in_range).lower()}"
        )
    lines.append("warnings:")
    if not record.warnings:
        lines.append("  (none)")
    for warning in record.warnings:
        lines.append(f"  {warning}")
    lines.append("subfiles:")
    if not record.subfiles:
        lines.append("  (none)")
    for subfile in record.subfiles:
        lines.append(f"  {subfile.subfile_type} at byte {subfile.start}")
        for element_id, value in subfile.elements:
            name = ELEMENT_NAMES.get(element_id)
            label = f"{element_id} ({name})" if name else element_id
            lines.append(f"    {label}: {value}")
    return "\n".join(lines) + "\n"


def _as_text(data: str | bytes) -> str:
    if isinstance(data, bytes):
        return data.decode("iso-8859-1")
    if not isinstance(data, str):
        raise AamvaError("payload must be str or bytes")
    try:
        data.encode("iso-8859-1")
    except UnicodeEncodeError as exc:
        raise AamvaError("payload is not ISO-8859-1") from exc
    return data


def _parse_header(data: str) -> FileHeader:
    if len(data) < HEADER_LENGTH:
        raise AamvaError(f"payload is {len(data)} bytes, header needs {HEADER_LENGTH}")
    if data[0] != COMPLIANCE_INDICATOR:
        raise AamvaError("compliance indicator is not '@'")
    file_type = data[4:9]
    if file_type != FILE_TYPE:
        raise AamvaError(f"file type is {file_type!r}, expected {FILE_TYPE!r}")
    iin = data[9:15]
    version = data[15:17]
    jurisdiction = data[17:19]
    entries = data[19:21]
    if not iin.isdigit():
        raise AamvaError(f"IIN is {iin!r}, expected 6 digits")
    if not (version.isdigit() and jurisdiction.isdigit() and entries.isdigit()):
        raise AamvaError("version, jurisdiction version, or entry count is not numeric")
    return FileHeader(
        data_element_separator=data[1],
        record_separator=data[2],
        segment_terminator=data[3],
        file_type=file_type,
        iin=iin,
        aamva_version=int(version),
        jurisdiction_version=int(jurisdiction),
        entry_count=int(entries),
    )


def _separator_warnings(header: FileHeader) -> list[str]:
    warnings = []
    if header.data_element_separator != DATA_ELEMENT_SEPARATOR:
        warnings.append(
            "data element separator is "
            f"{_hex(header.data_element_separator)}, standard is LF (0x0A)"
        )
    if header.record_separator != RECORD_SEPARATOR:
        warnings.append(
            "record separator is "
            f"{_hex(header.record_separator)}, standard is RS (0x1E)"
        )
    if header.segment_terminator != SEGMENT_TERMINATOR:
        warnings.append(
            "segment terminator is "
            f"{_hex(header.segment_terminator)}, standard is CR (0x0D)"
        )
    return warnings


def _read_designators(
    data: str, entry_count: int
) -> tuple[tuple[SubfileDesignator, ...], list[str]]:
    designators: list[SubfileDesignator] = []
    warnings: list[str] = []
    position = HEADER_LENGTH
    for _ in range(entry_count):
        chunk = data[position : position + DESIGNATOR_LENGTH]
        designator = _parse_designator(chunk)
        if designator is None:
            warnings.append(
                f"header declares {entry_count} subfile designators, "
                f"parsed {len(designators)}"
            )
            break
        designators.append(designator)
        position += DESIGNATOR_LENGTH
    return tuple(designators), warnings


def _parse_designator(chunk: str) -> SubfileDesignator | None:
    if len(chunk) < DESIGNATOR_LENGTH:
        return None
    subfile_type = chunk[:2]
    offset = chunk[2:6]
    length = chunk[6:10]
    if not (
        _SUBFILE_TYPE.fullmatch(subfile_type)
        and offset.isdigit()
        and length.isdigit()
    ):
        return None
    return SubfileDesignator(subfile_type, int(offset), int(length))


def _parse_elements(
    raw: str, separator: str, terminator: str
) -> tuple[str, list[tuple[str, str]], list[str]]:
    warnings: list[str] = []
    if len(raw) < 2:
        return "", [], ["subfile shorter than the 2-character type"]
    subfile_type = raw[:2]
    rest = raw[2:]
    if rest.endswith(terminator):
        rest = rest[:-1]
    else:
        warnings.append(
            f"{subfile_type} subfile does not end with the segment terminator"
        )
    elements: list[tuple[str, str]] = []
    seen: set[str] = set()
    for part in rest.split(separator):
        if part == "":
            continue
        if len(part) < 3 or _ELEMENT_ID.fullmatch(part[:3]) is None:
            warnings.append(f"malformed data element {part!r}")
            continue
        element_id = part[:3]
        if element_id in seen:
            warnings.append(f"duplicate element {element_id}")
        seen.add(element_id)
        elements.append((element_id, part[3:]))
    return subfile_type, elements, warnings


def _preferred_elements(
    subfiles: tuple[Subfile, ...],
) -> tuple[tuple[str, str], ...]:
    for subfile in subfiles:
        if subfile.subfile_type in {"DL", "ID"}:
            return subfile.elements
    if subfiles:
        return subfiles[0].elements
    return ()


def _issuer_warning(
    iin: str, elements: tuple[tuple[str, str], ...]
) -> str | None:
    issuer = jurisdiction_for_iin(iin)
    if issuer is None or not issuer.abbreviation:
        return None
    jurisdiction = dict(elements).get("DAJ")
    if not jurisdiction or jurisdiction == issuer.abbreviation:
        return None
    return f"IIN {iin} is {issuer.name} ({issuer.abbreviation}) but DAJ is {jurisdiction}"


def _build_subfile(subfile_type: str, elements: Sequence[tuple[str, str]]) -> str:
    if _SUBFILE_TYPE.fullmatch(subfile_type) is None:
        raise AamvaError("subfile type must be 2 uppercase letters")
    chunks = [subfile_type]
    for element_id, value in elements:
        _check_element(element_id, value)
        chunks.append(f"{element_id}{value}{DATA_ELEMENT_SEPARATOR}")
    chunks.append(SEGMENT_TERMINATOR)
    return "".join(chunks)


def _check_element(element_id: str, value: str) -> None:
    if _ELEMENT_ID.fullmatch(element_id) is None:
        raise AamvaError(f"element id {element_id!r} must be 3 uppercase letters")
    if not isinstance(value, str):
        raise AamvaError(f"value for {element_id} must be a str")
    try:
        value.encode("iso-8859-1")
    except UnicodeEncodeError as exc:
        raise AamvaError(f"value for {element_id} is not ISO-8859-1") from exc
    for forbidden, name in (
        (DATA_ELEMENT_SEPARATOR, "data element separator"),
        (RECORD_SEPARATOR, "record separator"),
        (SEGMENT_TERMINATOR, "segment terminator"),
    ):
        if forbidden in value:
            raise AamvaError(f"value for {element_id} contains the {name}")


def _check_version(label: str, value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 99:
        raise AamvaError(f"{label} must be an integer from 0 to 99")


def _hex(character: str) -> str:
    return f"0x{ord(character):02X}"
