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
    assert statuses["issuer_state"] == "mismatch"
    assert any("YYYYMMDD" in warning for warning in report.warnings)
    assert any(
        "Pennsylvania" in warning and "DAJ is AZ" in warning
        for warning in report.warnings
    )
    low_confidence = compare_front_fields(
        front,
        barcode,
        front_confidences={"license_number": 20.0},
    )
    assert low_confidence.comparisons[0].status == "low_confidence"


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

    result = front_ocr.read_front_details(image_path)

    assert result.fields["license_number"] == "D23789314"
    assert result.fields["full_name"] == "ANTONIO ANGEL GUTIERREZ SANCHEZ"
    assert result.fields["date_of_birth"] == "06/06/1999"
    assert result.fields["issue_date"] == "07/30/2020"
    assert result.fields["street"] == "6317 W WHITTON AVE"
    assert result.fields["state"] == "AZ"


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
