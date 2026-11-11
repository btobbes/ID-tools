import pytest

from aamva_pdf417.aamva import build_payload
from aamva_pdf417.barcode import DecodeError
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
    with pytest.raises(LibraryPlaceholder, match="extract_barcode_image is a placeholder"):
        extract_barcode_image(picture, tmp_path / "crop.png")
    with pytest.raises(LibraryPlaceholder, match="insert_barcode_into_image is a placeholder"):
        insert_barcode_into_image(picture, barcode, tmp_path / "out.png", box=(0, 0, 10, 10))


def test_read_barcode_data_parses_a_generated_symbol(tmp_path):
    elements = (("DCS", "SAMPLE" + (" " * 4)), ("DAC", "TEST"))
    payload = build_payload(
        iin="636001",
        aamva_version=10,
        jurisdiction_version=0,
        elements=elements,
    )
    path = tmp_path / "code.png"
    create_barcode_from_text(payload, path)
    record = read_barcode_data(path)
    assert record.warnings == ()
    assert record.header.iin == "636001"
    assert record.elements == elements


def test_read_barcode_data_missing_file_is_a_decode_error(tmp_path):
    with pytest.raises(DecodeError, match="image not found"):
        read_barcode_data(tmp_path / "missing.png")


def test_exercise_requires_five_images(tmp_path):
    with pytest.raises(ValueError, match="5"):
        exercise_functions([tmp_path / "only.png"], tmp_path / "out")


def test_exercise_tries_each_step_on_five_images(tmp_path):
    images = [tmp_path / f"picture-{index}.png" for index in range(EXERCISE_IMAGE_COUNT)]
    payload = build_payload(
        iin="636001",
        aamva_version=10,
        jurisdiction_version=0,
        elements=(("DCS", "SAMPLE"), ("DAC", "TEST")),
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
    assert status_by_function["insert_barcode_into_image"] == {"placeholder"}
    assert len(list((tmp_path / "out").glob("image-*-barcode.png"))) == 5
