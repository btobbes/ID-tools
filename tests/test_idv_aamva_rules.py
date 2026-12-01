import json
from datetime import date

import pytest

from idv.aamva_rules import add_years, parse_date, validate_payload
from tests.idv_helpers import payload

TODAY = date(2026, 11, 30)

ONTARIO = [
    ("DCA", "G"), ("DCB", "NONE"), ("DCD", "NONE"), ("DBA", "20310829"),
    ("DCS", "TREMBLAY"), ("DAC", "MARC"), ("DAD", "ANDRE"), ("DBD", "20210620"),
    ("DBB", "19900829"), ("DBC", "1"), ("DAY", "BLU"), ("DAU", "180 cm"),
    ("DAG", "100 QUEEN ST W"), ("DAI", "TORONTO"), ("DAJ", "ON"), ("DAK", "M5H 2N2"),
    ("DAQ", "T7654321"), ("DCF", "XYZ987"), ("DCG", "CAN"), ("DDE", "N"),
    ("DDF", "N"), ("DDG", "N"),
]


def rules(report, severity=None):
    return {(f.rule, f.element) for f in report.findings
            if severity is None or f.severity == severity}


def severities(report, rule, element=None):
    return {f.severity for f in report.findings
            if f.rule == rule and (element is None or f.element == element)}


def test_clean_california_dl_has_no_findings_and_normalised_fields():
    report = validate_payload(payload(), TODAY)

    assert report.parsed is True and report.standard_format is True
    assert [f for f in report.findings if f.severity in {"fail", "warn"}] == []
    assert report.document_type == "drivers_license"
    assert report.subfile_type == "DL"
    assert report.issuer.abbreviation == "CA" and report.issuer.country == "USA"
    fields = report.fields
    assert fields["first_name"] == "JANE"
    assert fields["middle_name"] == "QUINN"
    assert fields["last_name"] == "DOE"
    assert fields["date_of_birth"] == "1990-08-29"
    assert fields["issue_date"] == "2021-06-20"
    assert fields["expiration_date"] == "2031-08-29"
    assert fields["sex"] == "F"
    assert fields["height"] == "5'-06\""
    assert fields["postal_code"] == "94501"
    assert fields["real_id"] is True
    assert fields["document_number"] == "D1234567"
    assert fields["restrictions"] is None  # NONE means no value
    assert ("context.real_id", "DDA") in rules(report, "info")


@pytest.mark.parametrize("dbc, sex", [("1", "M"), ("2", "F"), ("9", "X")])
def test_sex_codes_normalise(dbc, sex):
    assert validate_payload(payload(overrides={"DBC": dbc}), TODAY).fields["sex"] == sex


def test_height_and_postal_normalisation_variants():
    fields = validate_payload(
        payload(overrides={"DAU": "069 in", "DAK": "945011234  ", "DDA": "N"}), TODAY
    ).fields
    assert fields["height"] == "5'-09\""
    assert fields["postal_code"] == "94501-1234"
    assert fields["real_id"] is False


def test_id_card_subfile_does_not_need_driver_elements():
    report = validate_payload(
        payload(drop=("DCA", "DCB", "DCD"), subfile_type="ID"), TODAY)
    assert report.document_type == "id_card"
    assert not any(f.rule == "mandatory.missing" for f in report.findings)
    assert [f for f in report.findings if f.severity in {"fail", "warn"}] == []


def test_dl_subfile_missing_driver_elements_warns():
    report = validate_payload(payload(drop=("DCA",)), TODAY)
    assert severities(report, "mandatory.missing", "DCA") == {"warn"}


def test_unknown_iin_fails():
    report = validate_payload(payload(iin="999999"), TODAY)
    assert report.issuer is None
    assert severities(report, "issuer.unknown_iin") == {"fail"}


def test_missing_daq_fails_and_missing_dde_warns():
    report = validate_payload(payload(drop=("DAQ", "DDE")), TODAY)
    assert severities(report, "mandatory.missing", "DAQ") == {"fail"}
    assert severities(report, "mandatory.missing", "DDE") == {"warn"}
    assert report.fields["document_number"] is None


def test_impossible_calendar_date_fails():
    report = validate_payload(payload(overrides={"DBB": "02301990"}), TODAY)
    assert severities(report, "format.date", "DBB") == {"fail"}
    assert report.fields["date_of_birth"] is None


def test_year_first_date_on_us_issuer_warns_and_still_parses():
    report = validate_payload(payload(overrides={"DBB": "19900829"}), TODAY)
    assert severities(report, "format.date_order", "DBB") == {"warn"}
    assert ("format.date", "DBB") not in rules(report)
    assert report.fields["date_of_birth"] == "1990-08-29"


@pytest.mark.parametrize("version", [9, 10])
def test_sex_9_allowed_from_version_9(version):
    report = validate_payload(payload(overrides={"DBC": "9"}, version=version), TODAY)
    assert ("format.DBC", "DBC") not in rules(report)
    assert report.fields["sex"] == "X"


def test_sex_9_warns_at_version_8():
    report = validate_payload(payload(overrides={"DBC": "9"}, version=8), TODAY)
    assert severities(report, "format.DBC", "DBC") == {"warn"}


@pytest.mark.parametrize("element, bad", [
    ("DAU", "5-09"),
    ("DAU", "66 in"),
    ("DAY", "PUR"),
    ("DDA", "Y"),
    ("DCG", "MEX"),
])
def test_bad_coded_values_warn_not_fail(element, bad):
    report = validate_payload(payload(overrides={element: bad}), TODAY)
    assert severities(report, f"format.{element}", element) == {"warn"}
    assert not [f for f in report.findings if f.severity == "fail"]


@pytest.mark.parametrize("overrides, rule, element", [
    ({"DBD": "01011980"}, "logic.issue_before_birth", "DBD"),
    ({"DBA": "01012020"}, "logic.expiry_before_issue", "DBA"),
    ({"DBB": "01012027", "DDJ": "01012048"}, "logic.birth_in_future", "DBB"),
    ({"DBD": "01012027", "DBA": "01012035"}, "logic.issue_in_future", "DBD"),
])
def test_date_logic_failures(overrides, rule, element):
    report = validate_payload(payload(overrides=overrides), TODAY)
    assert severities(report, rule, element) == {"fail"}


def test_date_logic_uses_the_supplied_today():
    # Issued "in the future" relative to an earlier today, fine relative to the real one.
    early = validate_payload(payload(), date(2021, 1, 1))
    assert ("logic.issue_in_future", "DBD") in rules(early, "fail")
    assert ("logic.issue_in_future", "DBD") not in rules(validate_payload(payload(), TODAY))


def test_ddj_must_be_dob_plus_21():
    wrong = validate_payload(payload(overrides={"DDJ": "08292012"}), TODAY)
    assert severities(wrong, "logic.under_age_date", "DDJ") == {"fail"}
    right = validate_payload(payload(overrides={"DDJ": "08292011"}), TODAY)
    assert ("logic.under_age_date", "DDJ") not in rules(right)


@pytest.mark.parametrize("ddj, ok", [
    ("02282021", True), ("03012021", True), ("03022021", False), ("02272021", False),
])
def test_leap_day_birthday_accepts_28_feb_or_1_mar(ddj, ok):
    report = validate_payload(payload(overrides={"DBB": "02292000", "DDJ": ddj}), TODAY)
    assert (("logic.under_age_date", "DDJ") not in rules(report)) is ok


def test_add_years_and_parse_date_helpers():
    assert add_years(date(2000, 2, 29), 21) == (date(2021, 2, 28), date(2021, 3, 1))
    assert add_years(date(2000, 2, 29), 20) == (date(2020, 2, 29),)
    assert parse_date("08291990", year_first=False) == date(1990, 8, 29)
    assert parse_date("19900829", year_first=True) == date(1990, 8, 29)
    assert parse_date("0829199", year_first=False) is None
    assert parse_date("02301990", year_first=False) is None


def test_iin_state_differing_from_daj_only_warns():
    report = validate_payload(payload(overrides={"DAJ": "NV"}), TODAY)
    assert severities(report, "issuer.address_state", "DAJ") == {"warn"}
    assert not [f for f in report.findings if f.severity == "fail"]


def test_canadian_issuer_uses_ccyymmdd():
    report = validate_payload(payload(iin="636012", base=ONTARIO), TODAY)
    assert report.issuer.country == "Canada"
    assert [f for f in report.findings if f.severity in {"fail", "warn"}] == []
    assert report.fields["date_of_birth"] == "1990-08-29"
    assert report.fields["expiration_date"] == "2031-08-29"
    assert report.fields["height"] == "180 cm"


def test_canadian_issuer_with_us_date_order_warns():
    report = validate_payload(
        payload(iin="636012", base=ONTARIO, overrides={"DBB": "08291990"}), TODAY)
    assert severities(report, "format.date_order", "DBB") == {"warn"}
    assert report.fields["date_of_birth"] == "1990-08-29"


@pytest.mark.parametrize("garbage", ["hello world", "", b"\x00\x01\x02 not aamva"])
def test_garbage_is_unparsed_with_header_unreadable(garbage):
    report = validate_payload(garbage, TODAY)
    assert report.parsed is False
    assert [(f.rule, f.severity) for f in report.findings] == [("header.unreadable", "fail")]
    assert report.fields == {}
    assert report.document_type == "unknown"


def test_bytes_payload_is_accepted():
    report = validate_payload(payload().encode("iso-8859-1"), TODAY)
    assert report.parsed and report.fields["last_name"] == "DOE"


def test_to_json_matches_contract_section_5():
    report = validate_payload(payload(overrides={"DAJ": "NV"}), TODAY)
    body = report.to_json()
    json.dumps(body)  # must be serialisable as is

    assert set(body) == {"findings", "elements", "header"}
    header = body["header"]
    assert header["iin"] == "636014"
    assert header["aamva_version"] == 10
    assert header["jurisdiction_version"] == 0
    assert header["entry_count"] == 1
    assert body["findings"], "the DAJ mismatch should produce a finding"
    for finding in body["findings"]:
        assert set(finding) == {"rule", "element", "severity", "message", "reference"}
        assert finding["severity"] in {"fail", "warn", "info"}
    assert {"id": "DAQ", "name": "customer ID number", "value": "D1234567"} in body["elements"]
    for element in body["elements"]:
        assert set(element) == {"id", "name", "value"}


# -- AAMVA version 01 (DL/ID-2000) -------------------------------------------

V01_ELEMENTS = (
    "DAQ102245737\nDAASAMPLE,DRIVER,CREDENTIAL,\nDAG1500 PARK ST\nDAICOLUMBIA\nDAJSC\n"
    "DAK292012731  \nDAU600\nDBA20190928\nDBB19780928\nDBC1\nDBD20091026\r"
)


def v01_payload(file_type="ANSI ", separator="\x1c", shift=0, elements=V01_ELEMENTS):
    """A version 01 payload: 19-byte header, one designator, one DL subfile."""
    header = f"@\n{separator}\r{file_type}6360050101"
    assert len(header) == 19
    subfile = "DL" + elements
    return header + f"DL{19 + 10 + shift:04d}{len(subfile):04d}" + subfile


def test_v01_payload_parses_with_legacy_header():
    report = validate_payload(v01_payload(), TODAY)

    assert report.parsed is True and report.standard_format is False
    header = report.to_json()["header"]
    assert header["iin"] == "636005"
    assert header["aamva_version"] == 1
    assert header["jurisdiction_version"] is None
    assert header["entry_count"] == 1
    assert header["subfile_type"] == "DL"
    assert report.subfile_type == "DL"
    fields = report.fields
    assert fields["last_name"] == "SAMPLE"
    assert fields["first_name"] == "DRIVER"
    assert fields["middle_name"] == "CREDENTIAL"
    assert fields["date_of_birth"] == "1978-09-28"
    assert fields["issue_date"] == "2009-10-26"
    assert fields["expiration_date"] == "2019-09-28"
    assert fields["height"] == "6'-00\""
    assert severities(report, "header.nonstandard") == {"warn"}
    assert "header.unreadable" not in {f.rule for f in report.findings}


def test_v01_payload_with_aamva_file_type_and_record_separator():
    report = validate_payload(v01_payload(file_type="AAMVA", separator="\x1e"), TODAY)
    assert report.parsed is True and report.standard_format is False
    assert report.to_json()["header"]["file_type"] == "AAMVA"
    assert report.fields["last_name"] == "SAMPLE"
    assert severities(report, "header.nonstandard") == {"warn"}


@pytest.mark.parametrize("shift", [1, -1])
def test_v01_designator_one_byte_off_still_parses(shift):
    report = validate_payload(v01_payload(shift=shift), TODAY)
    assert report.parsed is True
    assert report.fields["last_name"] == "SAMPLE"
    assert report.fields["date_of_birth"] == "1978-09-28"
    messages = [f.message for f in report.findings if f.rule == "structure.designator"]
    assert any("subfile starts at byte 29" in m for m in messages), messages


def test_v01_header_followed_by_garbage_is_unreadable():
    report = validate_payload("@\n\x1c\rANSI 6360050101" + "garbage!!", TODAY)
    assert report.parsed is False
    assert [(f.rule, f.severity) for f in report.findings] == [("header.unreadable", "fail")]


def test_version_10_payload_is_not_read_as_v01():
    report = validate_payload(payload(), TODAY)
    assert report.standard_format is True
    header = report.to_json()["header"]
    assert header["aamva_version"] == 10 and header["jurisdiction_version"] == 0
    assert "header.nonstandard" not in {f.rule for f in report.findings}


# -- optional dates and flags ---------------------------------------------------


def test_all_zero_optional_date_is_not_a_finding():
    report = validate_payload(payload(add=[("DDC", "00000000")]), TODAY)
    assert not [f for f in report.findings if f.element == "DDC"]


def test_malformed_optional_date_warns():
    report = validate_payload(payload(add=[("DDB", "06012")]), TODAY)
    assert severities(report, "format.date", "DDB") == {"warn"}
    assert not [f for f in report.findings if f.severity == "fail"]


@pytest.mark.parametrize("element", ["DBB", "DBA", "DBD"])
def test_malformed_identity_date_still_fails(element):
    report = validate_payload(payload(overrides={element: "06012"}), TODAY)
    assert severities(report, "format.date", element) == {"fail"}


def test_all_zero_birth_date_still_fails():
    report = validate_payload(payload(overrides={"DBB": "00000000"}), TODAY)
    assert severities(report, "format.date", "DBB") == {"fail"}


@pytest.mark.parametrize("flag", ["DDD", "DDK", "DDL"])
@pytest.mark.parametrize("value", ["1", "0", "N", ""])
def test_flag_does_not_apply_values_are_accepted(flag, value):
    report = validate_payload(payload(add=[(flag, value)]), TODAY)
    assert (f"format.{flag}", flag) not in rules(report)


@pytest.mark.parametrize("flag", ["DDD", "DDK", "DDL"])
def test_unknown_flag_value_still_warns(flag):
    report = validate_payload(payload(add=[(flag, "X")]), TODAY)
    assert severities(report, f"format.{flag}", flag) == {"warn"}


def test_empty_eye_colour_warns_on_a_current_card_but_not_on_version_01():
    report = validate_payload(payload(overrides={"DAY": ""}), TODAY)
    assert ("format.DAY", "DAY") in rules(report)
    legacy = validate_payload(v01_payload(elements="DAY   \n" + V01_ELEMENTS), TODAY)
    assert ("format.DAY", "DAY") not in rules(legacy)


@pytest.mark.parametrize("element_id", ["DAQ", "DCS", "DAC"])
def test_empty_critical_element_fails(element_id):
    report = validate_payload(payload(overrides={element_id: ""}), date(2026, 11, 30))
    assert any(f.rule == "mandatory.missing" and f.element == element_id
               and f.severity == "fail" for f in report.findings)


@pytest.mark.parametrize("element_id", ["DBC", "DAJ", "DAU", "DCG", "DDA"])
def test_empty_mandatory_element_still_warns(element_id):
    report = validate_payload(payload(overrides={element_id: ""}), date(2026, 11, 30))
    assert any(f.rule == f"format.{element_id}" for f in report.findings)
