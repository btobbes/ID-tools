import pytest
from PIL import Image

from aamva_pdf417.aamva import build_payload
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


def test_create_and_verify_use_the_existing_barcode_code(tmp_path):
    path = tmp_path / "made.png"
    assert create_barcode_from_text("HELLO", path) == path
    assert verify_barcode_image(path, "HELLO", regenerate=False) is True
    assert verify_barcode_image(path, "OTHER", regenerate=False) is False


def test_unimplemented_steps_are_placeholders(tmp_path):
    picture = tmp_path / "picture.png"
    barcode = tmp_path / "barcode.png"
    with pytest.raises(LibraryPlaceholder, match="requires a crop box"):
        extract_barcode_image(picture, tmp_path / "crop.png")
    with pytest.raises(LibraryPlaceholder, match="insert_barcode_into_image is a placeholder"):
        insert_barcode_into_image(picture, barcode, tmp_path / "out.png", box=(0, 0, 10, 10))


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


def test_exercise_requires_five_images(tmp_path):
    with pytest.raises(ValueError, match="5"):
        exercise_functions([tmp_path / "only.png"], tmp_path / "out")


def test_exercise_tries_each_step_on_five_images(tmp_path):
    images = [tmp_path / f"picture-{index}.png" for index in range(EXERCISE_IMAGE_COUNT)]
    steps = exercise_functions(images, tmp_path / "out", payload="HELLO")
    assert len(steps) == EXERCISE_IMAGE_COUNT * len(LIBRARY_STEPS)
    assert [step.function for step in steps[: len(LIBRARY_STEPS)]] == list(LIBRARY_STEPS)

    status_by_function: dict[str, set[str]] = {}
    for step in steps:
        status_by_function.setdefault(step.function, set()).add(step.status)

    assert status_by_function["create_barcode_from_text"] == {"ok"}
    assert status_by_function["verify_barcode_image"] == {"ok"}
    assert status_by_function["read_barcode_data"] == {"error"}
    assert status_by_function["extract_barcode_image"] == {"placeholder"}
    assert status_by_function["insert_barcode_into_image"] == {"placeholder"}
    assert len(list((tmp_path / "out").glob("image-*-barcode.png"))) == 5
