import json

from PIL import Image

import aamva_pdf417.__main__ as cli
import aamva_pdf417.front_ocr as front_ocr
from aamva_pdf417.aamva import AamvaError, build_payload, parse_payload
from aamva_pdf417.comparison import compare_front_fields, inspect_barcode_payload
from aamva_pdf417.front_ocr import FrontOcrResult

LEGACY_PAYLOAD = (
    "@\n\x1c\rAAMVA6360250101DL00290204"
    "DAQD23789314\n"
    "DAAANTONIO ANGEL GUTIERREZ SANCHEZ\n"
    "DAG6317 W WHITTON AVE\n"
    "DAIPHOENIX\n"
    "DAJAZ\n"
    "DAK85033      \n"
    "DAU600\n"
    "DAYBLK\n"
    "DBA20420606\n"
    "DBB19990606\n"
    "DBCM\n"
    "DBD20200730\r"
)


def test_legacy_barcode_fields_are_recovered_with_format_warnings():
    barcode = inspect_barcode_payload(LEGACY_PAYLOAD)

    assert barcode.standard_format is False
    assert barcode.iin == "636025"
    assert dict(barcode.elements)["DAQ"] == "D23789314"
    assert any("expected 'ANSI '" in warning for warning in barcode.warnings)

    try:
        parse_payload(LEGACY_PAYLOAD)
    except AamvaError as exc:
        assert "expected 'ANSI '" in str(exc)
    else:
        raise AssertionError("strict payload parser must reject the legacy header")


def test_standard_barcode_payload_uses_strict_parser():
    payload = build_payload(
        iin="636049",
        aamva_version=10,
        jurisdiction_version=2,
        elements=(("DAQ", "TEST123"), ("DAJ", "NV"), ("DBB", "06061999")),
    )

    barcode = inspect_barcode_payload(payload)

    assert barcode.standard_format is True
    assert barcode.iin == "636049"
    assert barcode.warnings == ()


def test_comparison_normalizes_values_and_flags_issuer_mismatch():
    barcode = inspect_barcode_payload(LEGACY_PAYLOAD)
    front = {
        "license_number": "D23789314",
        "full_name": "Antonio Angel Gutierrez Sanchez",
        "date_of_birth": "06/06/1999",
        "expiration_date": "06/06/2042",
        "issue_date": "07/30/2020",
        "street": "6317 W Whitton Ave",
        "city": "Phoenix",
        "state": "Arizona",
        "postal_code": "85033-4542",
        "height": "6'-00\"",
    }

    report = compare_front_fields(front, barcode)
    statuses = {item.field: item.status for item in report.comparisons}

    assert statuses["license_number"] == "match"
    assert statuses["full_name"] == "match"
    assert statuses["date_of_birth"] == "match"
    assert statuses["expiration_date"] == "match"
    assert statuses["postal_code"] == "partial_match"
    assert statuses["height"] == "match"
    assert statuses["issuer_state"] == "mismatch"
    assert any("YYYYMMDD" in warning for warning in report.warnings)
    assert any(
        "Pennsylvania" in warning and "DAJ is AZ" in warning
        for warning in report.warnings
    )
    normalized_report = compare_front_fields(
        {"height": "5'-04\"", "sex": "F", "weight": "125 lb"},
        inspect_barcode_payload(
            build_payload(
                iin="636049",
                aamva_version=10,
                jurisdiction_version=2,
                elements=(("DAU", "064 in"), ("DBC", "2"), ("DAW", "125")),
            )
        ),
    )
    assert {
        item.field: item.status
        for item in normalized_report.comparisons
        if item.field in {"height", "sex", "weight"}
    } == {"height": "match", "sex": "match", "weight": "match"}
    low_confidence = compare_front_fields(
        front,
        barcode,
        front_confidences={"license_number": 20.0},
    )
    assert low_confidence.comparisons[0].status == "low_confidence"


def test_comparison_normalizes_compact_feet_and_inches_height():
    barcode = inspect_barcode_payload(
        build_payload(
            iin="636049",
            aamva_version=10,
            jurisdiction_version=2,
            elements=(("DAU", "502"),),
        )
    )

    report = compare_front_fields({"height": "5'-02\""}, barcode)

    assert {
        item.field: item.status for item in report.comparisons
    }["height"] == "match"


def test_ocr_degree_symbol_height_matches_compact_barcode_height():
    fields, _ = front_ocr._extract_fields(
        [front_ocr._OcrLine('16 Hgt 5°-02" 15 Sex F', 80.0, 10)]
    )
    barcode = inspect_barcode_payload(
        build_payload(
            iin="636049",
            aamva_version=10,
            jurisdiction_version=2,
            elements=(("DAU", "502"),),
        )
    )

    report = compare_front_fields(fields, barcode)

    assert fields["height"] == '5°-02"'
    assert {
        item.field: item.status for item in report.comparisons
    }["height"] == "match"


def test_mixed_country_labels_and_dot_dates_are_normalized():
    fields, _ = front_ocr._extract_fields(
        [
            front_ocr._OcrLine("Document number 1234-5678", 82.0, 10),
            front_ocr._OcrLine("Geburtsdatum 31.12.1990", 82.0, 20),
            front_ocr._OcrLine("Gültig bis 30.06.2035", 82.0, 30),
            front_ocr._OcrLine("Surname Mustermann", 82.0, 40),
            front_ocr._OcrLine("Given name Erika", 82.0, 50),
        ]
    )

    assert fields["license_number"] == "1234-5678"
    assert fields["date_of_birth"] == "31.12.1990"
    assert fields["expiration_date"] == "30.06.2035"
    assert fields["full_name"] == "Erika Mustermann"

    barcode = inspect_barcode_payload(
        build_payload(
            iin="636049",
            aamva_version=10,
            jurisdiction_version=2,
            elements=(
                ("DBB", "12311990"),
                ("DBA", "06302035"),
                ("DBC", "2"),
            ),
        )
    )
    report = compare_front_fields(
        {
            "date_of_birth": "31.12.1990",
            "expiration_date": "30.06.2035",
            "sex": "WEIBLICH",
        },
        barcode,
    )
    statuses = {item.field: item.status for item in report.comparisons}
    assert statuses["date_of_birth"] == "match"
    assert statuses["expiration_date"] == "match"


def test_comparison_normalizes_nine_digit_postal_and_leading_street_digit():
    barcode = inspect_barcode_payload(
        build_payload(
            iin="636049",
            aamva_version=10,
            jurisdiction_version=2,
            elements=(
                ("DAG", "4346 MANGROVE BAY ST"),
                ("DAK", "891478279"),
            ),
        )
    )
    report = compare_front_fields(
        {
            "street": "84346 MANGROVE BAY ST",
            "postal_code": "89147-8279",
        },
        barcode,
    )
    statuses = {item.field: item.status for item in report.comparisons}

    assert statuses["street"] == "partial_match"
    assert statuses["postal_code"] == "match"


def test_comparison_flags_truncated_city_as_partial_match():
    barcode = inspect_barcode_payload(
        build_payload(
            iin="636025",
            aamva_version=10,
            jurisdiction_version=1,
            elements=(("DAI", "SOUTH YARMOUTH"),),
        )
    )

    report = compare_front_fields({"city": "YARMOUTH"}, barcode)

    assert {item.field: item.status for item in report.comparisons}["city"] == (
        "partial_match"
    )


def test_delaware_layout_ocr_extracts_labeled_fields():
    lines = [
        front_ocr._OcrLine("Ad DLNo. 98765438", 80.0, 10),
        front_ocr._OcrLine("1-SAMPLE", 80.0, 20),
        front_ocr._OcrLine("2 JANICE", 80.0, 30),
        front_ocr._OcrLine("4a ISS 03/15/2018 4b EXP 04/30/2022", 80.0, 40),
        front_ocr._OcrLine("2230 HESSLER BOULEVARD", 80.0, 50),
        front_ocr._OcrLine("NEW CASTLE, DE 19720-0000", 80.0, 60),
        front_ocr._OcrLine("15 Sex F 16 Hgt 5'-04\" 17 Wgt 125", 80.0, 70),
        front_ocr._OcrLine("3 DOB 04/30/1970", 80.0, 80),
    ]

    fields, _ = front_ocr._extract_fields(lines)

    assert fields["license_number"] == "98765438"
    assert fields["full_name"] == "JANICE SAMPLE"
    assert fields["date_of_birth"] == "04/30/1970"
    assert fields["issue_date"] == "03/15/2018"
    assert fields["expiration_date"] == "04/30/2022"
    assert fields["street"] == "2230 HESSLER BOULEVARD"
    assert fields["city"] == "NEW CASTLE"
    assert fields["state"] == "DE"
    assert fields["postal_code"] == "19720-0000"
    assert fields["sex"] == "F"
    assert fields["height"] == "5'-04\""
    assert fields["weight"] == "125"


def test_ocr_does_not_assign_expiration_as_issue_date_when_issue_text_is_unreadable():
    fields, _ = front_ocr._extract_fields(
        [
            front_ocr._OcrLine(
                "4aiss 03/1 5/2018 4b Exp 04/30/2022",
                75.0,
                10,
            )
        ]
    )

    assert fields["expiration_date"] == "04/30/2022"
    assert "issue_date" not in fields

    fields, _ = front_ocr._extract_fields(
        [
            front_ocr._OcrLine("4a ISS", 75.0, 10),
            front_ocr._OcrLine("4b EXP 04/30/2022", 75.0, 20),
        ]
    )
    assert fields["expiration_date"] == "04/30/2022"
    assert "issue_date" not in fields


def test_ocr_reads_values_on_line_below_numbered_front_labels():
    fields, _ = front_ocr._extract_fields(
        [
            front_ocr._OcrLine("15Sex i6Hgt 17Wgt 18sEyes 3DOB", 80.0, 10),
            front_ocr._OcrLine("\\ F 5'-04\" 125 lbe@BRO", 80.0, 20),
        ]
    )

    assert fields["sex"] == "F"
    assert fields["height"] == "5'-04\""
    assert fields["weight"] == "125"
    assert fields["eye_color"] == "BRO"


def test_front_ocr_recovers_sex_from_combined_numbered_label():
    fields, _ = front_ocr._extract_fields(
        [front_ocr._OcrLine("15SexF 16HGT 5'-07\"", 80.0, 10)]
    )

    assert fields["sex"] == "F"


def test_ocr_recovers_license_and_dob_when_pdf_ocr_misses_standard_letters():
    fields, _ = front_ocr._extract_fields(
        [
            front_ocr._OcrLine("ad piNno. 1606871522 oN f", 80.0, 10),
            front_ocr._OcrLine("#3p0B 07/12/2005", 80.0, 20),
        ]
    )

    assert fields["license_number"] == "1606871522"
    assert fields["date_of_birth"] == "07/12/2005"


def test_dob_label_crop_recovers_adjacent_low_confidence_date(monkeypatch):
    image = Image.new("RGB", (1986, 1252), "white")
    data = {
        "text": ["3DOB"],
        "left": [1508],
        "top": [833],
        "width": [146],
        "height": [35],
    }
    monkeypatch.setattr(
        front_ocr.pytesseract,
        "image_to_data",
        lambda image, config, output_type: {
            "text": ["3DOB", "04/30/1970"],
            "conf": ["90", "14"],
        },
    )

    assert front_ocr._read_dob_from_label_region(image, data) == ("04/30/1970", 14.0)


def test_front_ocr_extracts_fields_from_grouped_tesseract_output(tmp_path, monkeypatch):
    tokens = [
        ("4d", "DLN", "D23789314"),
        ("1", "GUTIERREZ", "SANCHEZ"),
        ("2", "ANTONIO", "ANGEL"),
        ("3", "DOB", "06/06/1999"),
        ("4b", "EXP", "06/06/2042"),
        ("4a", "ISS", "07/30/2020"),
        ("8", "6317", "W", "WHITTON", "AVE"),
        ("PHOENIX,", "AZ", "85033-4542"),
        ("15", "SEX", "M"),
        ("16", "HGT", "6'-00\""),
        ("18", "EYES", "BLK"),
        ("19", "HAIR", "BLK"),
    ]
    data = {
        "text": [word for line in tokens for word in line],
        "conf": ["90"] * sum(len(line) for line in tokens),
        "block_num": [1] * sum(len(line) for line in tokens),
        "par_num": [1] * sum(len(line) for line in tokens),
        "line_num": [line_no for line_no, line in enumerate(tokens, 1) for _ in line],
        "top": [line_no * 20 for line_no, line in enumerate(tokens, 1) for _ in line],
    }
    image_path = tmp_path / "front.png"
    Image.new("RGB", (100, 100), "white").save(image_path)
    monkeypatch.setattr(
        front_ocr.pytesseract,
        "image_to_data",
        lambda image, config, output_type: data,
    )

    result = front_ocr.read_front_details(image_path, engine="tesseract")

    assert result.fields["license_number"] == "D23789314"
    assert result.fields["full_name"] == "ANTONIO ANGEL GUTIERREZ SANCHEZ"
    assert result.fields["date_of_birth"] == "06/06/1999"
    assert result.fields["issue_date"] == "07/30/2020"
    assert result.fields["street"] == "6317 W WHITTON AVE"
    assert result.fields["state"] == "AZ"


def test_front_ocr_selects_front_half_of_wide_two_side_scan(tmp_path, monkeypatch):
    image_path = tmp_path / "both-sides.png"
    image = Image.new("RGB", (300, 100), "blue")
    image.paste("red", (0, 0, 150, 100))
    image.save(image_path)
    front_tokens = [
        ("DLN", "A1234567"),
        ("1", "SMITH"),
        ("2", "JANE"),
        ("3", "DOB", "01/01/2000"),
        ("4b", "EXP", "01/01/2030"),
    ]
    back_tokens = [("ENDORSEMENTS", "NONE")]

    def tesseract_data(image, config, output_type):
        tokens = front_tokens if image.getpixel((0, 0))[0] > 200 else back_tokens
        words = [word for line in tokens for word in line]
        line_numbers = [
            line_no for line_no, line in enumerate(tokens, 1) for _ in line
        ]
        return {
            "text": words,
            "conf": ["90"] * len(words),
            "block_num": [1] * len(words),
            "par_num": [1] * len(words),
            "line_num": line_numbers,
            "top": [line_no * 20 for line_no in line_numbers],
        }

    monkeypatch.setattr(front_ocr.pytesseract, "image_to_data", tesseract_data)

    result = front_ocr.read_front_details(image_path, engine="tesseract")

    assert result.fields["full_name"] == "JANE SMITH"
    assert result.fields["license_number"] == "A1234567"
    assert result.fields["date_of_birth"] == "01/01/2000"
    assert result.fields["expiration_date"] == "01/01/2030"


def test_front_ocr_uses_top_card_region_for_vertical_two_side_photo(
    tmp_path,
    monkeypatch,
):
    image_path = tmp_path / "stacked-sides.png"
    image = Image.new("RGB", (120, 300), "blue")
    image.paste("red", (0, 0, 120, 150))
    image.save(image_path)
    front_tokens = [
        "DLN",
        "A12345678",
        "1",
        "SMITH",
        "2",
        "JANE",
        "3",
        "DOB",
        "01/01/2000",
        "4b",
        "EXP",
        "01/01/2030",
    ]
    psm_11_seen = False

    def tesseract_data(image, config, output_type):
        nonlocal psm_11_seen
        is_front_crop = (
            image.height < 330
            and image.getpixel((image.width // 2, image.height // 2))[0] > 200
        )
        if is_front_crop and "--psm 11" in config:
            psm_11_seen = True
            words = front_tokens
            line_numbers = [1, 1, 2, 2, 3, 3, 4, 4, 4, 5, 5, 5]
        else:
            words = ["ENDORSEMENTS", "NONE"]
            line_numbers = [1, 1]
        return {
            "text": words,
            "conf": ["90"] * len(words),
            "block_num": [1] * len(words),
            "par_num": [1] * len(words),
            "line_num": line_numbers,
            "top": [line * 20 for line in line_numbers],
        }

    monkeypatch.setattr(front_ocr.pytesseract, "image_to_data", tesseract_data)

    result = front_ocr.read_front_details(image_path, engine="tesseract")

    assert psm_11_seen is True
    assert result.fields["license_number"] == "A12345678"
    assert result.fields["full_name"] == "JANE SMITH"
    assert result.fields["date_of_birth"] == "01/01/2000"
    assert result.fields["expiration_date"] == "01/01/2030"


def test_front_ocr_recognizes_four_d_number_license_label():
    fields, _ = front_ocr._extract_fields(
        [front_ocr._OcrLine("4d NUMBER S34922764", 80.0, 10)]
    )

    assert fields["license_number"] == "S34922764"


def test_compare_cli_emits_json_for_machine_review(tmp_path, monkeypatch, capsys):
    front_path = tmp_path / "front.png"
    back_path = tmp_path / "back.png"
    front_path.touch()
    back_path.touch()
    monkeypatch.setattr(
        cli,
        "read_front_details",
        lambda path: FrontOcrResult(
            fields={"license_number": "D23789314"},
            confidences={"license_number": 85.0},
            raw_text="DLN D23789314",
            warnings=(),
        ),
    )
    monkeypatch.setattr(cli, "decode_barcode", lambda path: LEGACY_PAYLOAD)

    assert cli.main(["compare", "--front", str(front_path), "--back", str(back_path)]) == 0
    report = json.loads(capsys.readouterr().out)

    assert report["barcode"]["standard_format"] is False
    assert report["comparison"][0]["field"] == "license_number"
    assert report["comparison"][0]["status"] == "match"
    assert "genuine" in report["note"]


def test_license_number_ocr_lookalike_is_partial_match_not_mismatch():
    from aamva_pdf417.comparison import _comparison_status

    assert _comparison_status("license_number", "11234567", "T1234567") == "partial_match"
    assert _comparison_status("license_number", "T1234567", "T1234567") == "match"
    assert _comparison_status("license_number", "T1234567", "X9999999") == "mismatch"
    assert _comparison_status("license_number", "T1234567", "T1234568") == "mismatch"
    assert _comparison_status("license_number", "OOO34567", "00034567") == "mismatch"


def test_contested_field_mismatch_is_reported_for_review():
    barcode = inspect_barcode_payload(
        build_payload(
            iin="636014",
            aamva_version=10,
            jurisdiction_version=0,
            elements=(("DAQ", "T1234567"), ("DBB", "01151990")),
        )
    )
    front = {"date_of_birth": "01/15/1998"}

    plain = compare_front_fields(front, barcode, {"date_of_birth": 90.0})
    contested = compare_front_fields(
        front, barcode, {"date_of_birth": 90.0}, ("date_of_birth",)
    )

    assert {c.field: c.status for c in plain.comparisons}["date_of_birth"] == "mismatch"
    assert {c.field: c.status for c in contested.comparisons}["date_of_birth"] == "low_confidence"
    assert any("disagreed on date_of_birth" in warning for warning in contested.warnings)


def test_field_vote_prefers_majority_and_real_dates():
    from aamva_pdf417.front_ocr import _vote_on_fields

    fields, _, contested = _vote_on_fields(
        [
            ({"date_of_birth": "91/15/1990", "sex": "M"}, {"date_of_birth": 95.0, "sex": 90.0}),
            ({"date_of_birth": "01/15/1990", "sex": "M"}, {"date_of_birth": 60.0, "sex": 80.0}),
            ({"date_of_birth": "01/15/1990"}, {"date_of_birth": 55.0}),
        ]
    )
    assert fields["date_of_birth"] == "01/15/1990"
    assert fields["sex"] == "M"
    assert contested == ()

    fields, _, contested = _vote_on_fields(
        [({"issue_date": "01/15/2905"}, {"issue_date": 80.0})]
    )
    assert contested == ("issue_date",)


def test_impossible_separated_date_does_not_crash():
    from aamva_pdf417.comparison import _normalize_date

    assert _normalize_date("49/12/2020") == "49122020"
    assert _normalize_date("2020-13-40") == "20201340"
    assert _normalize_date("31.02.2020") == "31022020"
