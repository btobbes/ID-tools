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

import zxingcpp
from PIL import Image, ImageOps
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
    fallback, including small image rotations for photographed symbols.
    """
    path = Path(image_path)
    if not path.is_file():
        raise DecodeError(f"image not found: {path}")
    try:
        with Image.open(path) as image:
            prepared = ImageOps.exif_transpose(image).convert("RGB")
            decoder = PDF417Decoder(prepared)
            count = decoder.decode()
            if count > 0:
                return decoder.barcode_data_index_to_string(0)
            decoded = _decode_with_zxing(prepared)
            if decoded is not None:
                return decoded
            raise DecodeError("no PDF417 barcode found")
    except DecodeError:
        raise
    except Exception as exc:
        raise DecodeError(f"failed to decode {path}: {exc}") from exc


def _decode_with_zxing(image: Image.Image) -> str | None:
    angles = (0, *(angle for degrees in range(1, 9) for angle in (-degrees, degrees)))
    for angle in angles:
        candidate = (
            image
            if angle == 0
            else image.rotate(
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
