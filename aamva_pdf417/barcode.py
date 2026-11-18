"""Encode a payload as a PDF417 PNG and decode that PNG back to text.

Defaults match the script this repo started from: 6 data columns,
error-correction level 3, scale 4, ratio 3, padding 20. Level 3 is
also the minimum in the AAMVA card design standard. These settings
are what the tests decode. They are not a print size or a symbol grade.

Text is encoded and decoded as ISO-8859-1, the character set AAMVA
specifies. ``pdf417decoder`` returns that decoding by default.
"""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
import zxingcpp
from PIL import Image, ImageFilter, ImageOps
from pdf417decoder import PDF417Decoder
from pdf417gen import encode, render_image

DEFAULT_COLUMNS = 6
DEFAULT_SECURITY_LEVEL = 3
DEFAULT_SCALE = 4
DEFAULT_RATIO = 3
DEFAULT_PADDING = 20
BARCODE_ENCODING = "iso-8859-1"


class BarcodeError(Exception):
    """Base error for encode and decode failures."""


class EncodeError(BarcodeError):
    """The payload could not be written as a PDF417 PNG."""


class DecodeError(BarcodeError):
    """No PDF417 payload could be read from the image."""


def generate_barcode(
    data: str,
    output_path: str | Path,
    *,
    columns: int = DEFAULT_COLUMNS,
    security_level: int = DEFAULT_SECURITY_LEVEL,
    scale: int = DEFAULT_SCALE,
    ratio: int = DEFAULT_RATIO,
    padding: int = DEFAULT_PADDING,
) -> Path:
    """Write ``data`` to a PNG and return that path.

    ``columns`` is the number of PDF417 data columns. ``scale`` is the
    module width in pixels, and ``ratio`` multiplies the row height.
    """
    if not isinstance(data, str):
        raise EncodeError("data must be a str")
    try:
        data.encode(BARCODE_ENCODING)
    except UnicodeEncodeError as exc:
        raise EncodeError("data is not ISO-8859-1") from exc

    path = Path(output_path)
    try:
        codes = encode(
            data,
            columns=columns,
            security_level=security_level,
            encoding=BARCODE_ENCODING,
        )
    except ValueError as exc:
        raise EncodeError(str(exc)) from exc

    image = render_image(codes, scale=scale, ratio=ratio, padding=padding)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path, format="PNG")
    except OSError as exc:
        raise EncodeError(str(exc)) from exc
    return path


def decode_barcode(image_path: str | Path) -> str:
    """Return the text of the first PDF417 symbol in an image or photo.

    The original decoder is used first for clean symbols. ZXing is used as a
    fallback, including small image rotations for photographed symbols. If
    the full photo fails, likely AAMVA barcode regions are cropped and enlarged.
    """
    path = Path(image_path)
    if not path.is_file():
        raise DecodeError(f"image not found: {path}")
    try:
        if path.suffix.casefold() == ".pdf":
            return _decode_pdf(path)
        with Image.open(path) as image:
            prepared = ImageOps.exif_transpose(image).convert("RGB")
            try:
                return _decode_single_image(prepared)
            except DecodeError as full_image_error:
                for candidate in _aamva_barcode_regions(prepared):
                    try:
                        decoded = _decode_single_image(candidate)
                    except DecodeError:
                        continue
                    if _looks_like_aamva_payload(decoded):
                        return decoded
                raise full_image_error
    except DecodeError:
        raise
    except Exception as exc:
        raise DecodeError(f"failed to decode {path}: {exc}") from exc


def _decode_pdf(path: Path) -> str:
    try:
        from aamva_pdf417.document import render_pdf_pages
    except ImportError as exc:
        raise DecodeError(
            "PDF input requires pymupdf; install project requirements"
        ) from exc
    with TemporaryDirectory() as temporary:
        pages = render_pdf_pages(path, Path(temporary), dpi=200)
        for page in pages:
            try:
                return decode_barcode(page)
            except DecodeError:
                continue
    raise DecodeError("no PDF417 barcode found")


def _decode_single_image(image: Image.Image) -> str:
    decoder = PDF417Decoder(image)
    count = decoder.decode()
    if count > 0:
        return decoder.barcode_data_index_to_string(0)
    decoded = _decode_with_zxing(image)
    if decoded is not None:
        return decoded
    raise DecodeError("no PDF417 barcode found")


def _aamva_barcode_regions(image: Image.Image) -> tuple[Image.Image, ...]:
    gray = np.asarray(ImageOps.grayscale(image))
    _, thresholded = cv2.threshold(
        gray,
        0,
        255,
        cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU,
    )
    dark = thresholded != 0
    height, width = dark.shape
    row_activity = dark.mean(axis=1)
    row_threshold = max(0.06, float(row_activity.max()) * 0.22)
    row_bands = _active_ranges(
        row_activity >= row_threshold,
        max_gap=max(1, height // 500),
    )

    candidates: list[tuple[int, Image.Image]] = []
    seen: set[tuple[int, int, int, int]] = set()
    min_band_height = max(12, int(height * 0.012))
    max_band_height = max(40, int(height * 0.25))
    min_symbol_width = max(80, int(width * 0.15))
    for top, bottom in row_bands:
        band_height = bottom - top + 1
        if not min_band_height <= band_height <= max_band_height:
            continue

        column_activity = dark[top : bottom + 1].mean(axis=0)
        column_threshold = max(0.10, float(column_activity.max()) * 0.25)
        column_ranges = _active_ranges(
            column_activity >= column_threshold,
            max_gap=max(3, width // 100),
        )
        for left, right in column_ranges:
            symbol_width = right - left + 1
            if (
                symbol_width < min_symbol_width
                or symbol_width / band_height < 2.2
                or dark[top : bottom + 1, left : right + 1].mean() < 0.18
            ):
                continue
            box = (left, top, right + 1, bottom + 1)
            if box in seen:
                continue
            seen.add(box)

            pad_x = max(8, int(symbol_width * 0.04))
            pad_y = max(8, int(band_height * 0.12))
            crop = image.crop(
                (
                    max(0, left - pad_x),
                    max(0, top - pad_y),
                    min(width, right + 1 + pad_x),
                    min(height, bottom + 1 + pad_y),
                )
            )
            gray_crop = ImageOps.grayscale(crop)
            scale = min(3.0, max(1.0, 1000 / max(gray_crop.size)))
            if scale > 1:
                gray_crop = gray_crop.resize(
                    (
                        round(gray_crop.width * scale),
                        round(gray_crop.height * scale),
                    ),
                    Image.Resampling.LANCZOS,
                )
            gray_crop = ImageOps.autocontrast(gray_crop).filter(
                ImageFilter.UnsharpMask(radius=2, percent=150, threshold=3)
            )
            candidates.append(
                (symbol_width * band_height, gray_crop.convert("RGB"))
            )

    candidates.sort(key=lambda candidate: candidate[0], reverse=True)
    return tuple(image for _, image in candidates)


def _active_ranges(
    active: np.ndarray,
    *,
    max_gap: int,
) -> tuple[tuple[int, int], ...]:
    indices = np.flatnonzero(active)
    if not len(indices):
        return ()

    ranges: list[tuple[int, int]] = []
    start = previous = int(indices[0])
    for index in indices[1:]:
        current = int(index)
        if current - previous > max_gap + 1:
            ranges.append((start, previous))
            start = current
        previous = current
    ranges.append((start, previous))
    return tuple(ranges)


def _looks_like_aamva_payload(data: str) -> bool:
    return data.startswith(("@\n\x1e\rANSI ", "@\n\x1c\rAAMVA"))


def _decode_with_zxing(image: Image.Image) -> str | None:
    angles = (0, *(angle for degrees in range(1, 9) for angle in (-degrees, degrees)))
    scales = (1.0, 1.5, 0.75)
    for scale in scales:
        if scale == 1.0:
            scaled = image
        else:
            scaled = image.resize(
                (round(image.width * scale), round(image.height * scale)),
                Image.Resampling.LANCZOS,
            )
        for angle in angles:
            candidate = (
                scaled
                if angle == 0
                else scaled.rotate(
                    angle,
                    resample=Image.Resampling.BICUBIC,
                    expand=False,
                    fillcolor="white",
                )
            )
            results = zxingcpp.read_barcodes(
                candidate,
                formats=zxingcpp.BarcodeFormat.PDF417,
            )
            if results:
                return bytes(results[0].bytes).decode(BARCODE_ENCODING)
    return None


def verify_barcode(
    image_path: str | Path,
    original_data: str,
    *,
    regenerate: bool = True,
) -> bool:
    """Decode a barcode and compare it to ``original_data``.

    When ``regenerate`` is true, delete any file at ``image_path``,
    write a new barcode for ``original_data``, then decode it. That is
    the behavior of the original script. When ``regenerate`` is false,
    decode the file that is already there.

    Comparison is exact, including control characters. Encode and
    decode failures raise. A mismatch returns False.
    """
    path = Path(image_path)
    if regenerate:
        if path.exists():
            path.unlink()
        generate_barcode(original_data, path)
    return decode_barcode(path) == original_data
