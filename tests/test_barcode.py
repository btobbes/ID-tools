import io

from PIL import Image
from pdf417decoder import PDF417Decoder

import aamva_pdf417.barcode as barcode_module
import aamva_pdf417.document as document_module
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


def test_symbol_without_a_quiet_zone_still_decodes(tmp_path):
    path = tmp_path / "padded.png"
    generate_barcode(SAMPLE_PAYLOAD, path)
    with Image.open(path) as image:
        gray = image.convert("L")
        pixels = gray.load()
        width, height = gray.size
        xs = [x for y in range(height) for x in range(width) if pixels[x, y] < 128]
        ys = [y for y in range(height) for x in range(width) if pixels[x, y] < 128]
        tight = image.crop((min(xs), min(ys), max(xs) + 1, max(ys) + 1))
    cropped = tmp_path / "tight.png"
    tight.save(cropped)
    with Image.open(cropped) as check:
        assert PDF417Decoder(check.convert("RGB")).decode() == 0
    assert decode_barcode(cropped) == SAMPLE_PAYLOAD


def test_soft_jpeg_uses_the_second_reader(tmp_path):
    payload = "JPEG-BLUR-TEST"
    source = tmp_path / "sharp.png"
    generate_barcode(payload, source, scale=3, padding=10, columns=3)
    with Image.open(source) as image:
        small = image.resize((image.width // 2, image.height // 2), Image.Resampling.BILINEAR)
    buffer = io.BytesIO()
    small.save(buffer, format="JPEG", quality=25)
    jpeg_path = tmp_path / "soft.jpg"
    jpeg_path.write_bytes(buffer.getvalue())
    with Image.open(jpeg_path) as jpeg:
        assert PDF417Decoder(jpeg.convert("RGB")).decode() == 0
    assert decode_barcode(jpeg_path) == payload


def test_blank_image_has_no_barcode(tmp_path):
    path = tmp_path / "blank.png"
    Image.new("RGB", (120, 40), "white").save(path)
    try:
        decode_barcode(path)
    except DecodeError as exc:
        assert "no PDF417" in str(exc)
    else:
        raise AssertionError("expected DecodeError")


def test_pdf_input_renders_pages_and_decodes_barcode(tmp_path, monkeypatch):
    source = tmp_path / "card.pdf"
    source.touch()
    image = tmp_path / "page.png"
    generate_barcode("PDF PAGE TEST", image)
    monkeypatch.setattr(
        document_module,
        "render_pdf_pages",
        lambda pdf_path, output_dir, dpi=300: (image,),
    )

    assert decode_barcode(source) == "PDF PAGE TEST"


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


def test_combined_photo_crops_and_decodes_aamva_barcode(tmp_path, monkeypatch):
    payload = build_payload(
        iin="636025",
        aamva_version=10,
        jurisdiction_version=1,
        elements=(("DAQ", "TEST123"), ("DAJ", "MA")),
    )
    barcode_path = tmp_path / "barcode.png"
    photo_path = tmp_path / "combined.png"
    generate_barcode(payload, barcode_path)
    with Image.open(barcode_path) as barcode:
        barcode.thumbnail((420, 120), Image.Resampling.LANCZOS)
        photo = Image.new("RGB", (768, 1024), "white")
        photo.paste(barcode, (220, 590))
        photo.save(photo_path)

    decode_single_image = barcode_module._decode_single_image

    def fail_on_full_photo(image):
        if image.size == (768, 1024):
            raise DecodeError("no PDF417 barcode found")
        return decode_single_image(image)

    monkeypatch.setattr(barcode_module, "_decode_single_image", fail_on_full_photo)

    assert decode_barcode(photo_path) == payload


def test_crop_box_decodes_a_barcode_in_a_larger_image(tmp_path):
    barcode_path = generate_barcode("CROP123", tmp_path / "barcode.png")
    with Image.open(barcode_path) as barcode:
        left, top = 25, 30
        box = (left, top, left + barcode.width, top + barcode.height)
        picture = Image.new("RGB", (box[2] + 25, box[3] + 25), "gray")
        picture.paste(barcode, (left, top))
    picture_path = tmp_path / "picture.png"
    picture.save(picture_path)

    assert decode_barcode(picture_path, box=box) == "CROP123"


def test_crop_box_must_fit_inside_the_image(tmp_path):
    path = tmp_path / "blank.png"
    Image.new("RGB", (120, 40), "white").save(path)

    try:
        decode_barcode(path, box=(0, 0, 121, 40))
    except DecodeError as exc:
        assert "crop box" in str(exc)
    else:
        raise AssertionError("expected DecodeError")


def test_invalid_column_count_is_an_encode_error(tmp_path):
    try:
        generate_barcode("ABC", tmp_path / "x.png", columns=0)
    except EncodeError:
        return
    raise AssertionError("expected EncodeError")


def test_unconfirmed_zxing_read_is_discarded(tmp_path, monkeypatch):
    path = generate_barcode("CONFIRM TEST", tmp_path / "barcode.png")

    class NoBarcodeFound:
        def __init__(self, image):
            pass

        def decode(self):
            return 0

    monkeypatch.setattr(barcode_module, "PDF417Decoder", NoBarcodeFound)
    assert decode_barcode(path) == "CONFIRM TEST"

    monkeypatch.setattr(barcode_module, "_confirmation_views", lambda image: iter(()))
    try:
        decode_barcode(path)
    except DecodeError:
        pass
    else:
        raise AssertionError("expected DecodeError for a read seen only once")
