from PIL import Image

import aamva_pdf417.barcode as barcode_module
from aamva_pdf417.aamva import build_payload
from aamva_pdf417.barcode import (
    DEFAULT_COLUMNS,
    DEFAULT_PADDING,
    DEFAULT_RATIO,
    DEFAULT_SCALE,
    DEFAULT_SECURITY_LEVEL,
    DecodeError,
    EncodeError,
    decode_barcode,
    generate_barcode,
    verify_barcode,
)
from aamva_pdf417.sample_data import SAMPLE_PAYLOAD


def test_defaults_match_the_original_script():
    assert DEFAULT_COLUMNS == 6
    assert DEFAULT_SECURITY_LEVEL == 3
    assert DEFAULT_SCALE == 4
    assert DEFAULT_RATIO == 3
    assert DEFAULT_PADDING == 20


def test_sample_round_trip(tmp_path):
    path = tmp_path / "asset_barcode.png"
    assert verify_barcode(path, SAMPLE_PAYLOAD) is True
    assert decode_barcode(path) == SAMPLE_PAYLOAD


def test_verify_replaces_an_existing_file(tmp_path):
    path = tmp_path / "asset_barcode.png"
    path.write_bytes(b"not a png")
    assert verify_barcode(path, SAMPLE_PAYLOAD) is True


def test_existing_image_can_be_checked_without_rewriting_it(tmp_path):
    path = tmp_path / "code.png"
    generate_barcode("ABC123", path)
    first_bytes = path.read_bytes()
    assert verify_barcode(path, "ABC123", regenerate=False) is True
    assert verify_barcode(path, "ABC124", regenerate=False) is False
    assert path.read_bytes() == first_bytes


def test_built_payload_round_trip(tmp_path):
    payload = build_payload(
        iin="636000",
        aamva_version=8,
        jurisdiction_version=1,
        elements=(("DAQ", "TEST123"), ("DCS", "SAMPLE")),
    )
    path = tmp_path / "built.png"
    assert verify_barcode(path, payload) is True


def test_latin1_character_survives(tmp_path):
    payload = "NAME\u00d1"
    path = tmp_path / "latin1.png"
    assert verify_barcode(path, payload) is True


def test_non_latin1_text_is_rejected(tmp_path):
    try:
        generate_barcode("bad\u2603", tmp_path / "x.png")
    except EncodeError as exc:
        assert "ISO-8859-1" in str(exc)
    else:
        raise AssertionError("expected EncodeError")


def test_blank_image_has_no_barcode(tmp_path):
    path = tmp_path / "blank.png"
    Image.new("RGB", (120, 40), "white").save(path)
    try:
        decode_barcode(path)
    except DecodeError as exc:
        assert "no PDF417" in str(exc)
    else:
        raise AssertionError("expected DecodeError")


def test_rotated_photo_uses_zxing_fallback(tmp_path, monkeypatch):
    source = tmp_path / "source.png"
    photo = tmp_path / "photo.png"
    generate_barcode("PHOTO TEST", source)
    with Image.open(source) as barcode:
        canvas = Image.new("RGB", (barcode.width + 80, barcode.height + 80), "white")
        canvas.paste(barcode, (40, 40))
    canvas.rotate(-4, resample=Image.Resampling.BICUBIC).save(photo)

    class NoBarcodeFound:
        def __init__(self, image):
            pass

        def decode(self):
            return 0

    monkeypatch.setattr(barcode_module, "PDF417Decoder", NoBarcodeFound)
    assert decode_barcode(photo) == "PHOTO TEST"


def test_invalid_column_count_is_an_encode_error(tmp_path):
    try:
        generate_barcode("ABC", tmp_path / "x.png", columns=0)
    except EncodeError:
        return
    raise AssertionError("expected EncodeError")
