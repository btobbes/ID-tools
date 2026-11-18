import pytest
from PIL import Image, ImageDraw, ImageFont

from aamva_pdf417.aamva import build_payload
from aamva_pdf417.barcode import DecodeError
from aamva_pdf417.barcode import decode_barcode, generate_barcode
from aamva_pdf417.library import (
    EXERCISE_IMAGE_COUNT,
    LIBRARY_STEPS,
    LibraryPlaceholder,
    create_barcode_from_text,
    exercise_functions,
    extract_barcode_image,
    insert_barcode_into_image,
    read_barcode_data,
    verify_barcode_image,
)


def _make_synthetic_id_background(path, fixture_number):
    image = Image.new("RGB", (1000, 700), (232, 238, 241))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (24, 24, 976, 676),
        radius=28,
        fill=(250, 249, 242),
        outline=(139, 158, 168),
        width=4,
    )
    draw.rounded_rectangle(
        (40, 40, 960, 126),
        radius=18,
        fill=(35, 67, 87),
    )
    draw.text(
        (66, 64),
        "EXAMPLELAND - SYNTHETIC TEST CARD",
        font=ImageFont.load_default(size=30),
        fill=(255, 255, 255),
    )
    draw.rounded_rectangle(
        (760, 56, 930, 110),
        radius=12,
        fill=(244, 194, 75),
    )
    draw.text(
        (782, 75),
        "NOT VALID",
        font=ImageFont.load_default(size=18),
        fill=(45, 54, 60),
    )

    draw.rounded_rectangle(
        (72, 150, 210, 254),
        radius=12,
        fill=(220, 229, 231),
        outline=(164, 180, 184),
        width=2,
    )
    draw.ellipse((120, 163, 162, 205), fill=(123, 151, 158))
    draw.rounded_rectangle(
        (100, 207, 182, 243),
        radius=18,
        fill=(123, 151, 158),
    )

    draw.text(
        (250, 164),
        "NAME",
        font=ImageFont.load_default(size=17),
        fill=(82, 102, 110),
    )
    draw.text(
        (250, 188),
        "SAMPLE",
        font=ImageFont.load_default(size=27),
        fill=(35, 54, 62),
    )
    draw.text(
        (590, 164),
        "ID NUMBER",
        font=ImageFont.load_default(size=17),
        fill=(82, 102, 110),
    )
    draw.text(
        (590, 188),
        "T1",
        font=ImageFont.load_default(size=27),
        fill=(35, 54, 62),
    )

    draw.rounded_rectangle(
        (100, 250, 900, 450),
        radius=12,
        fill=(255, 255, 255),
        outline=(199, 210, 214),
        width=2,
    )
    draw.line((72, 494, 928, 494), fill=(207, 214, 214), width=2)
    draw.text(
        (72, 520),
        f"TEST FIXTURE {fixture_number:02d}",
        font=ImageFont.load_default(size=23),
        fill=(35, 67, 87),
    )
    draw.text(
        (72, 562),
        "SAMPLE - NOT VALID FOR IDENTIFICATION",
        font=ImageFont.load_default(size=20),
        fill=(134, 72, 44),
    )
    image.save(path)


def test_create_and_verify_use_the_existing_barcode_code(tmp_path):
    path = tmp_path / "made.png"
    assert create_barcode_from_text("HELLO", path) == path
    assert verify_barcode_image(path, "HELLO", regenerate=False) is True
    assert verify_barcode_image(path, "OTHER", regenerate=False) is False


def test_read_barcode_data_returns_the_elements(tmp_path):
    payload = build_payload(
        iin="636000",
        aamva_version=10,
        jurisdiction_version=0,
        elements=(("DAQ", "T1"), ("DCS", "SAMPLE")),
    )
    path = tmp_path / "built.png"
    create_barcode_from_text(payload, path)
    record = read_barcode_data(path)
    assert record.elements == (("DAQ", "T1"), ("DCS", "SAMPLE"))
    assert record.header.iin == "636000"


def test_read_of_a_missing_file_is_a_decode_error(tmp_path):
    with pytest.raises(DecodeError):
        read_barcode_data(tmp_path / "missing.png")


def test_extract_step_is_a_placeholder(tmp_path):
    picture = tmp_path / "picture.png"
    with pytest.raises(LibraryPlaceholder, match="requires a crop box"):
        extract_barcode_image(picture, tmp_path / "crop.png")


def test_insert_centers_barcode_at_native_size(tmp_path):
    base = tmp_path / "base.png"
    barcode = tmp_path / "barcode.png"
    output = tmp_path / "nested" / "placed.png"
    Image.new("RGB", (10, 8), "red").save(base)
    Image.new("RGB", (2, 2), "blue").save(barcode)

    assert insert_barcode_into_image(base, barcode, output) == output
    with Image.open(output) as image:
        assert image.getpixel((4, 3)) == (0, 0, 255)
        assert image.getpixel((5, 4)) == (0, 0, 255)
        assert image.getpixel((3, 3)) == (255, 0, 0)


def test_insert_resizes_to_box_and_rejects_out_of_bounds_boxes(tmp_path):
    base = tmp_path / "base.png"
    barcode = tmp_path / "barcode.png"
    Image.new("RGB", (10, 8), "red").save(base)
    Image.new("RGB", (2, 2), "blue").save(barcode)

    output = insert_barcode_into_image(
        base, barcode, tmp_path / "placed.png", box=(2, 1, 7, 5)
    )
    with Image.open(output) as image:
        assert image.size == (10, 8)
        assert image.getpixel((6, 4)) == (0, 0, 255)
        assert image.getpixel((7, 4)) == (255, 0, 0)

    with pytest.raises(ValueError, match="extends beyond"):
        insert_barcode_into_image(base, barcode, output, box=(8, 0, 12, 4))


def test_crop_box_extracts_and_reads_a_barcode_from_a_larger_picture(tmp_path):
    payload = build_payload(
        iin="636039",
        aamva_version=2,
        jurisdiction_version=1,
        elements=(("DAQ", "CROP123"), ("DAJ", "NH")),
    )
    barcode_path = generate_barcode(payload, tmp_path / "barcode.png")
    with Image.open(barcode_path) as barcode:
        left, top = 20, 15
        box = (left, top, left + barcode.width, top + barcode.height)
        picture = Image.new("RGB", (box[2] + 20, box[3] + 20), "gray")
        picture.paste(barcode, (left, top))
    picture_path = tmp_path / "picture.png"
    picture.save(picture_path)

    crop_path = extract_barcode_image(picture_path, tmp_path / "crop.png", box=box)
    assert decode_barcode(crop_path) == payload
    assert read_barcode_data(picture_path, box=box).elements == (
        ("DAQ", "CROP123"),
        ("DAJ", "NH"),
    )


def test_read_barcode_data_returns_structured_payload(tmp_path):
    payload = build_payload(
        iin="636049",
        aamva_version=10,
        jurisdiction_version=2,
        elements=(("DAQ", "TEST123"), ("DAJ", "NV")),
    )
    image = create_barcode_from_text(payload, tmp_path / "barcode.png")

    record = read_barcode_data(image)

    assert record.elements == (("DAQ", "TEST123"), ("DAJ", "NV"))
    assert record.warnings == ()


def test_exercise_requires_five_images(tmp_path):
    with pytest.raises(ValueError, match="5"):
        exercise_functions([tmp_path / "only.png"], tmp_path / "out")


def test_exercise_tries_each_step_on_five_images(tmp_path):
    images = [tmp_path / f"picture-{index}.png" for index in range(EXERCISE_IMAGE_COUNT)]
    for index, image in enumerate(images, start=1):
        _make_synthetic_id_background(image, index)
    payload = build_payload(
        iin="636000",
        aamva_version=10,
        jurisdiction_version=0,
        elements=(("DAQ", "T1"), ("DCS", "SAMPLE")),
    )
    steps = exercise_functions(images, tmp_path / "out", payload=payload)
    assert len(steps) == EXERCISE_IMAGE_COUNT * len(LIBRARY_STEPS)
    assert [step.function for step in steps[: len(LIBRARY_STEPS)]] == list(LIBRARY_STEPS)

    status_by_function: dict[str, set[str]] = {}
    for step in steps:
        status_by_function.setdefault(step.function, set()).add(step.status)

    assert status_by_function["create_barcode_from_text"] == {"ok"}
    assert status_by_function["verify_barcode_image"] == {"ok"}
    assert status_by_function["read_barcode_data"] == {"ok"}
    assert status_by_function["extract_barcode_image"] == {"placeholder"}
    assert status_by_function["insert_barcode_into_image"] == {"ok"}
    assert len(list((tmp_path / "out").glob("image-*-barcode.png"))) == 5
    assert len(list((tmp_path / "out").glob("image-*-insert.png"))) == 5
