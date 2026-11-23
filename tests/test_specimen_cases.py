"""Ten synthetic specimen cases for the front-versus-barcode comparison.

Every value is invented test data in the style of a state barcode
calibration sheet. Cases 1-3, 6 and 10 are consistent cards and should
match; the others carry a deliberate front/back difference that the
comparison must report.
"""

import pytest

from aamva_pdf417.aamva import build_payload
from aamva_pdf417.comparison import compare_front_fields, inspect_barcode_payload


def _payload(iin, elements, version=12):
    return build_payload(
        iin=iin, aamva_version=version, jurisdiction_version=0, elements=elements
    )


def _report(iin, elements, front, version=12):
    barcode = inspect_barcode_payload(_payload(iin, elements, version))
    report = compare_front_fields(front, barcode)
    return {c.field: c.status for c in report.comparisons}, report.warnings


BASE = (
    ("DCA", "C"),
    ("DCB", "NONE"),
    ("DCD", "NONE"),
    ("DBD", "03112026"),
    ("DDE", "N"),
    ("DDF", "N"),
    ("DDG", "N"),
    ("DCF", "SPECIMEN0000001"),
    ("DCG", "USA"),
    ("DDB", "03112026"),
)

CASES = {
    # 1. Clean Nebraska-style card; ZIP+4 of 0000 means "no +4".
    "clean_with_suffix_and_empty_plus_four": (
        "636054",
        BASE
        + (
            ("DAQ", "S00000001"),
            ("DCS", "SPECIMEN"),
            ("DAC", "CALEB"),
            ("DAD", "JAMES"),
            ("DCU", "JR"),
            ("DBA", "03112034"),
            ("DBB", "01151990"),
            ("DBC", "1"),
            ("DAU", "070 IN"),
            ("DAY", "BRO"),
            ("DAZ", "BRO"),
            ("DAG", "100 SAMPLE ST"),
            ("DAI", "LINCOLN"),
            ("DAJ", "NE"),
            ("DAK", "684040000"),
        ),
        {
            "license_number": "S00000001",
            "full_name": "CALEB JAMES SPECIMEN",
            "date_of_birth": "01/15/1990",
            "expiration_date": "03/11/2034",
            "sex": "M",
            "height": "5'-10\"",
            "eye_color": "BRO",
            "postal_code": "68404",
            "state": "NE",
        },
        {
            "license_number": "match",
            "full_name": "match",
            "date_of_birth": "match",
            "expiration_date": "match",
            "sex": "match",
            "height": "match",
            "eye_color": "match",
            "postal_code": "match",
            "issuer_state": "match",
        },
    ),
    # 2. Mandatory middle name present but empty: encoded as NONE.
    "middle_name_none": (
        "636001",
        BASE
        + (
            ("DAQ", "999000001"),
            ("DCS", "SAMPLE"),
            ("DAC", "TEST"),
            ("DAD", "NONE"),
            ("DBA", "01012030"),
            ("DBB", "01012000"),
            ("DBC", "2"),
            ("DAU", "064 IN"),
            ("DAY", "GRN"),
            ("DAJ", "NY"),
            ("DAK", "12207"),
        ),
        {
            "license_number": "999 000 001",
            "full_name": "TEST SAMPLE",
            "sex": "F",
            "height": "5'-04\"",
            "postal_code": "12207",
        },
        {
            "license_number": "match",
            "full_name": "match",
            "sex": "match",
            "height": "match",
            "postal_code": "match",
        },
    ),
    # 3. Front prints colours in full words; barcode uses ANSI D-20 codes.
    "colour_words_vs_codes": (
        "636000",
        BASE
        + (
            ("DAQ", "T0000003"),
            ("DCS", "SAMPLE"),
            ("DAC", "ALEX"),
            ("DAD", "NONE"),
            ("DBA", "06302031"),
            ("DBB", "06301985"),
            ("DBC", "9"),
            ("DAY", "BRO"),
            ("DAZ", "BLK"),
            ("DAJ", "VA"),
            ("DAK", "232190000"),
        ),
        {
            "eye_color": "BROWN",
            "hair_color": "Black",
            "sex": "X",
            "postal_code": "23219",
        },
        {
            "eye_color": "match",
            "hair_color": "match",
            "sex": "match",
            "postal_code": "match",
        },
    ),
    # 4. Tampered front date of birth (shows an older age than the barcode).
    "tampered_birth_date": (
        "636026",
        BASE
        + (
            ("DAQ", "F000000000004"),
            ("DCS", "SAMPLE"),
            ("DAC", "PAT"),
            ("DAD", "NONE"),
            ("DBA", "01152033"),
            ("DBB", "01152008"),
            ("DBC", "1"),
            ("DAJ", "AZ"),
        ),
        {"date_of_birth": "01/15/1998", "license_number": "F000000000004"},
        {"date_of_birth": "mismatch", "license_number": "match"},
    ),
    # 5. License number differs by a digit that is not an OCR look-alike.
    "tampered_license_number": (
        "636032",
        BASE
        + (
            ("DAQ", "S000123456"),
            ("DCS", "SAMPLE"),
            ("DAC", "JO"),
            ("DAD", "NONE"),
            ("DBA", "01012030"),
            ("DBB", "01012000"),
            ("DBC", "2"),
            ("DAJ", "MI"),
        ),
        {"license_number": "S000173456"},
        {"license_number": "mismatch"},
    ),
    # 6. Canadian issuer: dates are CCYYMMDD and height is in centimetres.
    "canadian_dates_and_metric_height": (
        "636012",
        BASE
        + (
            ("DAQ", "S0000-00000-00006"),
            ("DCS", "SAMPLE"),
            ("DAC", "MORGAN"),
            ("DAD", "NONE"),
            ("DBA", "20300115"),
            ("DBB", "19900115"),
            ("DBC", "2"),
            ("DAU", "175 CM"),
            ("DAJ", "ON"),
            ("DAK", "M5V 2T6"),
        ),
        {
            "date_of_birth": "1990/01/15",
            "expiration_date": "2030/01/15",
            "height": "175 cm",
            "postal_code": "M5V 2T6",
        },
        {
            "date_of_birth": "match",
            "expiration_date": "match",
            "height": "match",
            "postal_code": "match",
        },
    ),
    # 7. Sex marker changed on the front.
    "tampered_sex": (
        "636001",
        BASE
        + (
            ("DAQ", "999000007"),
            ("DCS", "SAMPLE"),
            ("DAC", "RILEY"),
            ("DAD", "NONE"),
            ("DBA", "01012030"),
            ("DBB", "01012000"),
            ("DBC", "2"),
            ("DAJ", "NY"),
        ),
        {"sex": "M"},
        {"sex": "mismatch"},
    ),
    # 8. Front shows only the 5-digit ZIP while the barcode has a real +4.
    "zip_plus_four_partial": (
        "636011",
        BASE
        + (
            ("DAQ", "0000008"),
            ("DCS", "SAMPLE"),
            ("DAC", "JANICE"),
            ("DAD", "NONE"),
            ("DBA", "01012030"),
            ("DBB", "01012000"),
            ("DBC", "2"),
            ("DAJ", "DE"),
            ("DAK", "197201234"),
        ),
        {"postal_code": "19720"},
        {"postal_code": "partial_match"},
    ),
    # 9. Expiration date extended on the front; also a missing middle name.
    "tampered_expiration": (
        "636045",
        BASE
        + (
            ("DAQ", "WDL000000009"),
            ("DCS", "SAMPLE"),
            ("DAC", "CHRIS"),
            ("DAD", "LEE"),
            ("DBA", "01012024"),
            ("DBB", "01012000"),
            ("DBC", "1"),
            ("DAJ", "WA"),
        ),
        {
            "expiration_date": "01/01/2034",
            "full_name": "CHRIS SAMPLE",
            "state": "WA",
        },
        {
            "expiration_date": "mismatch",
            "full_name": "partial_match",
            "issuer_state": "match",
        },
    ),
    # 10. Older (version 01) card: full name in DAA as LAST,FIRST,MIDDLE.
    "legacy_comma_name": (
        "636001",
        (
            ("DAQ", "999000010"),
            ("DAA", "SAMPLE,JANICE,M"),
            ("DBA", "20300101"),
            ("DBB", "20000101"),
            ("DBC", "F"),
            ("DAJ", "NY"),
        ),
        {"full_name": "JANICE M SAMPLE"},
        {"full_name": "match"},
    ),
}


@pytest.mark.parametrize("name", list(CASES))
def test_specimen_case(name):
    iin, elements, front, expected = CASES[name]
    version = 1 if name == "legacy_comma_name" else 12
    statuses, _ = _report(iin, elements, front, version)
    assert {field: statuses[field] for field in expected} == expected


def test_canadian_dates_do_not_warn_about_year_first_format():
    iin, elements, front, _ = CASES["canadian_dates_and_metric_height"]
    _, warnings = _report(iin, elements, front)
    assert not any("YYYYMMDD" in warning for warning in warnings)


def test_us_year_first_date_still_warns():
    _, warnings = _report(
        "636001",
        (("DAQ", "1"), ("DBB", "20000101"), ("DAJ", "NY")),
        {},
    )
    assert any("DBB is encoded as YYYYMMDD" in warning for warning in warnings)
