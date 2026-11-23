"""Tests for examples/build_idnet_paired_set.py. No network access."""

from __future__ import annotations

import importlib.util
import json
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from aamva_pdf417.aamva import parse_payload
from aamva_pdf417.barcode import decode_barcode

_SCRIPT = Path(__file__).resolve().parents[1] / "examples" / "build_idnet_paired_set.py"
_spec = importlib.util.spec_from_file_location("build_idnet_paired_set", _SCRIPT)
paired = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(paired)

CARD = "generated.photos_v3_0651904.png"


def _field(value: str) -> dict[str, object]:
    return {"value": value, "bbox": [0, 0, 1, 1]}


# Values IDNet prints on its synthetic California card 0651904.
ANNOTATION = {
    "fraud": "False",
    "list_4d": _field("I2714948"),
    "list_4b": _field("10/20/2027"),
    "list_4a": _field("10/20/2022"),
    "list_3": _field("11/16/1999"),
    "list_1": _field("SANTOS"),
    "list_2": _field("JOSE"),
    "list_8f": _field("96 INLAND EMPIRE BOULEVARD"),
    "list_8s": _field("ONTARIO, CA 91761"),
    "list_15": _field("M"),
    "list_16": _field("5'-05''"),
    "list_18": _field("BRO"),
    "list_19": _field("BRO"),
    "list_17": _field("146 lb"),
    "list_9": _field("A"),
    "list_9a": _field("NONE"),
    "list_12": _field("B"),
    "list_5": _field("000000000000000000923"),
}


def _change(original: str, new: str) -> dict[str, str]:
    return {"original_value": original, "new_value": new}


REPLACEMENT = {
    "fraud": "True",
    "last_name": _change("SANTOS", "ALLEN"),
    "first_name": _change("JOSE", "EDWARD"),
    "issue_date": _change("10/20/2022", "04/23/2021"),
    "DOB": _change("11/16/1999", "05/16/2000"),
    "address_line_1": _change("96 INLAND EMPIRE BOULEVARD", "37 AVENUE I"),
    "address_line_2": _change("ONTARIO, CA 91761", "LANCASTER, CA 93534"),
    "driver_license": _change("I2714948", "I0534240"),
}


def test_elements_use_aamva_formats() -> None:
    elements = dict(paired.elements_from_annotation(ANNOTATION))
    assert elements["DAQ"] == "I2714948"
    assert elements["DCS"] == "SANTOS"
    assert elements["DAC"] == "JOSE"
    assert elements["DBB"] == "11161999"
    assert elements["DBD"] == "10202022"
    assert elements["DBA"] == "10202027"
    assert elements["DBC"] == "1"
    assert elements["DAU"] == "065 in"
    assert elements["DAW"] == "146"
    assert (elements["DAI"], elements["DAJ"], elements["DAK"]) == ("ONTARIO", "CA", "917610000")


def test_payload_parses_cleanly_as_california() -> None:
    record = parse_payload(paired.payload_from_annotation(ANNOTATION))
    assert record.warnings == ()
    assert record.header.iin == "636014"
    assert dict(record.elements)["DAJ"] == "CA"


def test_unexpected_source_values_are_rejected() -> None:
    with pytest.raises(paired.PairedSetError):
        paired.elements_from_annotation({**ANNOTATION, "list_16": _field("170 cm")})
    with pytest.raises(paired.PairedSetError):
        paired.elements_from_annotation({**ANNOTATION, "list_15": _field("X")})


def test_tampered_fields_follow_the_replacement_annotation() -> None:
    genuine = paired.printed_fields(ANNOTATION)
    tampered = paired.tampered_printed_fields(genuine, REPLACEMENT)
    changed = [field for field in paired.COMPARE_FIELDS if tampered[field] != genuine[field]]
    assert changed == [
        "license_number",
        "full_name",
        "date_of_birth",
        "issue_date",
        "street",
        "city",
        "postal_code",
    ]
    assert tampered["full_name"] == "EDWARD ALLEN"
    assert tampered["expiration_date"] == genuine["expiration_date"]


def test_rendered_back_decodes_to_the_payload(tmp_path: Path) -> None:
    payload = paired.payload_from_annotation(ANNOTATION)
    back = paired.render_back(payload, tmp_path / "back.png")
    assert decode_barcode(back) == payload
    with Image.open(back) as image:
        assert image.size == paired.BACK_SIZE


def test_capture_simulation_is_deterministic(tmp_path: Path) -> None:
    back = paired.render_back(paired.payload_from_annotation(ANNOTATION), tmp_path / "back.png")
    with Image.open(back) as image:
        first = paired.simulate_capture(image, "moderate", seed=7)
        second = paired.simulate_capture(image, "moderate", seed=7)
        other = paired.simulate_capture(image, "moderate", seed=8)
    assert first.tobytes() == second.tobytes()
    assert first.tobytes() != other.tobytes()
    assert first.width < paired.BACK_SIZE[0]


def test_mild_capture_still_decodes(tmp_path: Path) -> None:
    payload = paired.payload_from_annotation(ANNOTATION)
    back = paired.render_back(payload, tmp_path / "back.png")
    capture = tmp_path / "mild.jpg"
    with Image.open(back) as image:
        paired.simulate_capture(image, "mild", seed=1).save(capture, quality=95)
    assert decode_barcode(capture) == payload


def _archive(path: Path) -> Path:
    front = Image.new("RGB", (72, 45), "white")
    front_path = path.parent / "front.png"
    front.save(front_path)
    with zipfile.ZipFile(path, "w") as archive:
        archive.write(front_path, f"{paired.GENUINE_FOLDER}/{CARD}")
        archive.write(front_path, f"{paired.TAMPERED_FOLDER}/{CARD}")
        archive.writestr(paired.GENUINE_ANNOTATIONS, json.dumps({CARD: ANNOTATION}))
        archive.writestr(paired.TAMPERED_ANNOTATIONS, json.dumps({CARD: REPLACEMENT}))
    return path


def test_build_set_writes_pairs_and_manifest(tmp_path: Path) -> None:
    archive = paired.LocalArchive(_archive(tmp_path / "CA.zip"))
    output = tmp_path / "out"
    manifest = paired.build_set(archive, output, count=1)

    assert json.loads((output / "manifest.json").read_text()) == manifest
    (card,) = manifest["cards"]
    card_dir = output / card["directory"]
    payload = (card_dir / "payload.txt").read_bytes().decode("iso-8859-1")
    assert decode_barcode(card_dir / "back_clean.png") == payload
    assert set(card["backs"]) == {"clean", "mild", "moderate", "hard"}
    for back in card["backs"].values():
        assert (card_dir / back["file"]).is_file()
        assert back["outcome"] in {"decoded", "not_read", "wrong_text"}
    assert card["fronts"]["genuine"]["differs_from_barcode"] == []
    assert "full_name" in card["fronts"]["text_replaced"]["differs_from_barcode"]
    assert (card_dir / "front_genuine.png").is_file()
    assert (card_dir / "front_text_replaced.png").is_file()


def test_build_set_fails_when_too_few_cards(tmp_path: Path) -> None:
    archive = paired.LocalArchive(_archive(tmp_path / "CA.zip"))
    with pytest.raises(paired.PairedSetError):
        paired.build_set(archive, tmp_path / "out", count=2)


def test_central_directory_parser_matches_zipfile(tmp_path: Path) -> None:
    path = _archive(tmp_path / "CA.zip")
    data = path.read_bytes()
    with zipfile.ZipFile(path) as archive:
        start = archive.start_dir
        expected = {
            info.filename: (info.file_size, info.compress_size, info.compress_type, info.header_offset)
            for info in archive.infolist()
        }
    assert paired._parse_central_directory(data[start:]) == expected
