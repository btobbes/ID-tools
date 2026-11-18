"""Processing steps for PDF417 AAMVA barcodes.

Create, decode, verify, and read structured data from PDF417 barcode images.
Extraction accepts an explicit crop box; image placement supports synthetic/demo images.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

import cv2
from PIL import Image

from aamva_pdf417.aamva import AamvaRecord, parse_payload
from aamva_pdf417.barcode import (
    DEFAULT_COLUMNS,
    DEFAULT_PADDING,
    DEFAULT_RATIO,
    DEFAULT_SCALE,
    DEFAULT_SECURITY_LEVEL,
    _crop_image,
    decode_barcode,
    generate_barcode,
    verify_barcode,
)
from aamva_pdf417.sample_data import SAMPLE_PAYLOAD

EXERCISE_IMAGE_COUNT = 5

LIBRARY_STEPS = (
    "create_barcode_from_text",
    "verify_barcode_image",
    "read_barcode_data",
    "extract_barcode_image",
    "insert_barcode_into_image",
)


class LibraryPlaceholder(NotImplementedError):
    """The function is part of the library and has no body yet."""


@dataclass(frozen=True)
class ExerciseStep:
    """One call made by ``exercise_functions``.

    ``status`` is ``ok``, ``placeholder``, or ``error``.
    ``detail`` is a short result or the exception message.
    """

    image: str
    function: str
    status: str
    detail: str


def create_barcode_from_text(
    data: str,
    output_path: str | Path,
    *,
    columns: int = DEFAULT_COLUMNS,
    security_level: int = DEFAULT_SECURITY_LEVEL,
    scale: int = DEFAULT_SCALE,
    ratio: int = DEFAULT_RATIO,
    padding: int = DEFAULT_PADDING,
) -> Path:
    """Write a PDF417 PNG for ``data`` and return its path."""
    return generate_barcode(
        data,
        output_path,
        columns=columns,
        security_level=security_level,
        scale=scale,
        ratio=ratio,
        padding=padding,
    )


def verify_barcode_image(
    image_path: str | Path,
    original_data: str,
    *,
    regenerate: bool = True,
) -> bool:
    """Compare a barcode image with ``original_data``.

    Same behavior as ``verify_barcode``, including the default that
    deletes the file and writes a new barcode before decoding.
    """
    return verify_barcode(image_path, original_data, regenerate=regenerate)


def read_barcode_data(
    image_path: str | Path,
    *,
    box: tuple[int, int, int, int] | None = None,
) -> AamvaRecord:
    """Decode an image and parse its contents as structured AAMVA data.

    ``box`` optionally selects the barcode region using pixel coordinates
    ``(left, top, right, bottom)``; right and bottom are exclusive.
    The returned record includes the header, subfiles, parsed elements,
    and any parser warnings. ``DecodeError`` is raised if no PDF417 symbol
    can be read; ``AamvaError`` is raised if its text is not an AAMVA payload.
    """
    return parse_payload(decode_barcode(image_path, box=box))


def extract_barcode_image(
    picture_path: str | Path,
    output_path: str | Path,
    *,
    box: tuple[int, int, int, int] | None = None,
) -> Path:
    """Crop a specified pixel region from a picture and save it as PNG.

    ``box`` is ``(left, top, right, bottom)`` with exclusive right and
    bottom edges. A box is required; automatic barcode localization is not
    implemented.
    """
    if box is None:
        raise LibraryPlaceholder(
            "extract_barcode_image requires a crop box; automatic search is not implemented"
        )

    output = Path(output_path)
    with Image.open(picture_path) as image:
        cropped = _crop_image(image, box)
        output.parent.mkdir(parents=True, exist_ok=True)
        cropped.save(output, format="PNG")
    return output


def insert_barcode_into_image(
    base_image: str | Path,
    barcode_image: str | Path,
    output_path: str | Path,
    *,
    box: tuple[int, int, int, int] | None = None,
) -> Path:
    """Place a barcode image onto a synthetic/demo image and write the result.

    ``box`` is (left, top, right, bottom) in pixels on the base image. When
    provided, the barcode is resized to fill that box. Otherwise, it is
    centered at its original size. The selected area is replaced opaquely.
    """
    base_path = Path(base_image)
    barcode_path = Path(barcode_image)
    if not base_path.exists():
        raise FileNotFoundError(f"image not found: {base_path}")
    if not barcode_path.exists():
        raise FileNotFoundError(f"image not found: {barcode_path}")

    base = cv2.imread(str(base_path), cv2.IMREAD_COLOR)
    barcode = cv2.imread(str(barcode_path), cv2.IMREAD_COLOR)
    if base is None:
        raise ValueError(f"unable to read image: {base_path}")
    if barcode is None:
        raise ValueError(f"unable to read image: {barcode_path}")

    base_h, base_w = base.shape[:2]
    barcode_h, barcode_w = barcode.shape[:2]

    if box is None:
        if barcode_w > base_w or barcode_h > base_h:
            raise ValueError("barcode image does not fit; provide a smaller box")
        left = (base_w - barcode_w) // 2
        top = (base_h - barcode_h) // 2
        right = left + barcode_w
        bottom = top + barcode_h
        resized = barcode
    else:
        if len(box) != 4 or any(not isinstance(value, int) for value in box):
            raise ValueError("box must contain four integer pixel coordinates")
        left, top, right, bottom = box
        if right <= left or bottom <= top:
            raise ValueError("box must have positive width and height")
        if left < 0 or top < 0:
            raise ValueError("box origin must be non-negative")
        if right > base_w or bottom > base_h:
            raise ValueError("box extends beyond the base image")
        interpolation = (
            cv2.INTER_AREA
            if right - left <= barcode_w and bottom - top <= barcode_h
            else cv2.INTER_NEAREST
        )
        resized = cv2.resize(
            barcode,
            (right - left, bottom - top),
            interpolation=interpolation,
        )

    output = base.copy()
    output[top:bottom, left:right] = resized

    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(destination), output):
        raise OSError(f"unable to write image to {destination}")
    return destination


def _make_create_step(barcode_path: Path, payload: str) -> Callable[[], Path]:
    return lambda: create_barcode_from_text(payload, barcode_path)


def _make_verify_step(barcode_path: Path, payload: str) -> Callable[[], bool]:
    return lambda: verify_barcode_image(barcode_path, payload, regenerate=False)


def _make_read_step(barcode_path: Path) -> Callable[[], AamvaRecord]:
    return lambda: read_barcode_data(barcode_path)


def _make_extract_step(picture: Path, output_path: Path) -> Callable[[], Path]:
    return lambda: extract_barcode_image(picture, output_path)


def _make_insert_step(
    picture: Path,
    barcode_path: Path,
    output_path: Path,
) -> Callable[[], Path]:
    return lambda: insert_barcode_into_image(picture, barcode_path, output_path)


def exercise_functions(
    images: Sequence[str | Path],
    output_dir: str | Path,
    *,
    payload: str = SAMPLE_PAYLOAD,
) -> tuple[ExerciseStep, ...]:
    """Create, verify, and read barcodes, then try the remaining steps.

    ``images`` must contain five paths. For each path the calls are
    ``create_barcode_from_text``, ``verify_barcode_image``,
    ``read_barcode_data``, ``extract_barcode_image``, and
    ``insert_barcode_into_image``, in that order. The read step decodes the
    barcode just generated; extract and insert still receive the picture path.
    """
    pictures = tuple(Path(image) for image in images)
    if len(pictures) != EXERCISE_IMAGE_COUNT:
        raise ValueError(
            f"exercise_functions expects {EXERCISE_IMAGE_COUNT} images, "
            f"got {len(pictures)}"
        )

    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    steps: list[ExerciseStep] = []
    for index, picture in enumerate(pictures):
        barcode_path = destination / f"image-{index}-barcode.png"
        extract_path = destination / f"image-{index}-extract.png"
        insert_path = destination / f"image-{index}-insert.png"
        calls: tuple[tuple[str, Callable[[], object]], ...] = (
            ("create_barcode_from_text", _make_create_step(barcode_path, payload)),
            ("verify_barcode_image", _make_verify_step(barcode_path, payload)),
            ("read_barcode_data", _make_read_step(barcode_path)),
            ("extract_barcode_image", _make_extract_step(picture, extract_path)),
            ("insert_barcode_into_image", _make_insert_step(picture, barcode_path, insert_path)),
        )
        for name, action in calls:
            steps.append(_attempt(name, picture, action))
    return tuple(steps)


def _attempt(function: str, image: Path, action: Callable[[], object]) -> ExerciseStep:
    try:
        result = action()
    except LibraryPlaceholder as exc:
        return ExerciseStep(str(image), function, "placeholder", str(exc))
    except Exception as exc:
        return ExerciseStep(str(image), function, "error", f"{type(exc).__name__}: {exc}")
    if function == "verify_barcode_image" and result is not True:
        return ExerciseStep(
            str(image),
            function,
            "error",
            "decoded text did not match the payload",
        )
    return ExerciseStep(str(image), function, "ok", "" if result is True else str(result))
