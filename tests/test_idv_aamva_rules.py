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
