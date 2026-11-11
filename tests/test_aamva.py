from aamva_pdf417.aamva import (
    AamvaError,
    build_payload,
    format_record,
    parse_payload,
)
from aamva_pdf417.iin import ISSUERS, jurisdiction_for_iin
from aamva_pdf417.sample_data import SAMPLE_PAYLOAD

SAMPLE_ELEMENTS = (
    ("DAQ", "L1606871522"),
    ("DCS", "MOROSINI"),
    ("DDE", "N"),
    ("DAC", "KENNY"),
    ("DDF", "N"),
    ("DAD", "ROSE"),
    ("DDG", "N"),
    ("DCA", "C"),
    ("DCB", "B"),
    ("DCD", "NONE"),
    ("DBD", "07202026"),
    ("DBB", "07122005"),
    ("DBA", "07122029"),
    ("DBC", "2"),
    ("DAU", "065 IN"),
    ("DAY", "BRO"),
    ("DAG", "4346 MANGROVE BAY ST"),
    ("DAI", "LAS VEGAS"),
    ("DAJ", "NV"),
    ("DAK", "891478279"),
    ("DCF", "000173190140856168619"),
    ("DCG", "USA"),
    ("DAW", "130"),
    ("DAZ", "BRO"),
    ("DCK", "0025124785501"),
    ("DDA", "F"),
    ("DDB", "05242021"),
)

SAMPLE_WARNINGS = (
    "header declares 2 subfile designators, parsed 1",
    "DL designator points at bytes 41:319, which is outside the 304-byte payload",
    "no subfile fit the designators; recovered a DL subfile by scanning at byte 31",
    "DL subfile does not end with the segment terminator",
    "IIN 636001 is New York (NY) but DAJ is NV",
)


def test_issuer_table_matches_the_published_list():
    assert len(ISSUERS) == 72
    assert len({issuer.iin for issuer in ISSUERS}) == 72
    assert jurisdiction_for_iin("636001").name == "New York"
    assert jurisdiction_for_iin("636001").abbreviation == "NY"
    assert jurisdiction_for_iin("636049").abbreviation == "NV"
    assert jurisdiction_for_iin("636020").abbreviation == "CO"
    assert jurisdiction_for_iin("604430").name == "Northern Mariana Islands"
    assert jurisdiction_for_iin("636027").abbreviation == ""
    assert jurisdiction_for_iin("000000") is None


def test_sample_bytes_are_locked():
    raw = SAMPLE_PAYLOAD.encode("iso-8859-1")
    assert len(raw) == 304
    assert raw[:21] == b"@\n\x1e\rANSI 636001010002"
    assert raw[21:31] == b"DL00410278"


def test_sample_parse_reports_header_mismatches_and_keeps_elements():
    record = parse_payload(SAMPLE_PAYLOAD)
    assert record.header.iin == "636001"
    assert record.header.aamva_version == 1
    assert record.header.jurisdiction_version == 0
    assert record.header.entry_count == 2
    assert record.designators[0].offset == 41
    assert record.designators[0].length == 278
    assert record.warnings == SAMPLE_WARNINGS
    assert record.elements == SAMPLE_ELEMENTS
    assert record.subfiles[0].start == 31


def test_sample_report_names_known_elements():
    report = format_record(parse_payload(SAMPLE_PAYLOAD))
    assert "issuer: New York (NY, USA)" in report
    assert "aamva_version_name: DL/ID-2000" in report
    assert "DAQ (customer ID number): L1606871522" in report
    assert "DL at byte 31" in report


def test_build_payload_round_trips_through_the_parser():
    elements = (("DAQ", "TEST123"), ("DCS", "SAMPLE"), ("DAJ", "VA"))
    payload = build_payload(
        iin="636000",
        aamva_version=10,
        jurisdiction_version=0,
        elements=elements,
    )
    assert payload.startswith("@\n\x1e\rANSI 636000100001DL0031")
    record = parse_payload(payload)
    assert record.warnings == ()
    assert record.elements == elements
    assert record.designators[0].offset == 31
    assert record.designators[0].length == len(payload) - 31
    assert payload.endswith("\r")
    again = build_payload(
        iin=record.header.iin,
        aamva_version=record.header.aamva_version,
        jurisdiction_version=record.header.jurisdiction_version,
        elements=record.elements,
        subfile_type=record.subfiles[0].subfile_type,
    )
    assert again == payload


def test_parsed_padding_is_part_of_the_value():
    elements = (("DCS", "SAMPLE" + (" " * 6)), ("DAC", "TEST"))
    payload = build_payload(
        iin="636001",
        aamva_version=8,
        jurisdiction_version=0,
        elements=elements,
    )
    record = parse_payload(payload)
    assert record.elements == elements
    again = build_payload(
        iin=record.header.iin,
        aamva_version=record.header.aamva_version,
        jurisdiction_version=record.header.jurisdiction_version,
        elements=record.elements,
        subfile_type=record.subfiles[0].subfile_type,
    )
    assert again == payload


def test_builder_rejects_bad_inputs():
    try:
        build_payload(
            iin="636000",
            aamva_version=1,
            jurisdiction_version=0,
            elements=[("DAQ", "BAD\nVALUE")],
        )
    except AamvaError as exc:
        assert "separator" in str(exc)
    else:
        raise AssertionError("expected AamvaError")

    for kwargs in (
        {"iin": "123", "aamva_version": 1, "jurisdiction_version": 0, "elements": []},
        {"iin": "636000", "aamva_version": 100, "jurisdiction_version": 0, "elements": []},
        {"iin": "636000", "aamva_version": 1, "jurisdiction_version": 0, "elements": [("daq", "X")]},
    ):
        try:
            build_payload(**kwargs)
        except AamvaError:
            continue
        raise AssertionError(f"expected AamvaError for {kwargs}")


def test_short_payload_is_rejected():
    try:
        parse_payload("@\n")
    except AamvaError:
        return
    raise AssertionError("expected AamvaError")
