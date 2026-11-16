"""Encode a payload as a PDF417 PNG and decode that PNG back to text.

Defaults match the script this repo started from: 6 data columns,
error-correction level 3, scale 4, ratio 3, padding 20. Level 3 is
also the minimum in the AAMVA card design standard. These settings
are what the tests decode. They are not a print size, a symbol grade,
or a jurisdiction's card layout. A barcode for a card uses that card's
column count, error-correction level, and row-height ratio, or the
settings recorded for its issuer. See AGENTS.md.

Text is encoded and decoded as ISO-8859-1, the character set AAMVA
specifies. ``pdf417decoder`` returns that decoding by default.
"""

from __future__ import annotations

from pathlib import Path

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


def decode_barcode(
    image_path: str | Path,
    *,
    box: tuple[int, int, int, int] | None = None,
) -> str:
    """Return the text of the first PDF417 symbol in the image.

    pdf417decoder reads the file first. That is the path the tests use.
    If it finds nothing, it is tried again after a white quiet zone is
    added. zxing-cpp then reads the picture, a 2x nearest-neighbor
    enlargement when the picture is small, and overlapping crops when
    the picture is large. A symbol whose narrow bars are smeared still
    raises ``DecodeError``. The text is not repaired.

    ``box`` optionally limits decoding to a pixel region expressed as
    ``(left, top, right, bottom)``. The right and bottom edges are exclusive.
    """
    path = Path(image_path)
    if not path.is_file():
        raise DecodeError(f"image not found: {path}")
    try:
        with Image.open(path) as image:
            prepared = image.convert("RGB")
            if box is not None:
                prepared = _crop_image(prepared, box)
    except ValueError as exc:
        raise DecodeError(str(exc)) from exc
    except OSError as exc:
        raise DecodeError(f"failed to decode {path}: {exc}") from exc

    text = _first_payload(prepared)
    if text is None:
        raise DecodeError("no PDF417 barcode found")
    return text


def _first_payload(image: Image.Image) -> str | None:
    text = _pdf417decoder_text(image)
    if text is not None:
        return text

    padded = ImageOps.expand(image, border=DEFAULT_PADDING, fill=(255, 255, 255))
    text = _pdf417decoder_text(padded)
    if text is not None:
        return text

    text = _zxing_text(image)
    if text is not None:
        return text
    text = _zxing_text(padded)
    if text is not None:
        return text

    shorter, longer = sorted(image.size)
    if longer <= 1200 and shorter <= 500:
        enlarged = image.resize((image.width * 2, image.height * 2), Image.Resampling.NEAREST)
        text = _zxing_text(enlarged)
        if text is not None:
            return text

    for tile in _search_tiles(image):
        text = _zxing_text(tile)
        if text is not None:
            return text
    return None


def _pdf417decoder_text(image: Image.Image) -> str | None:
    try:
        decoder = PDF417Decoder(image)
        if decoder.decode() <= 0:
            return None
        return decoder.barcode_data_index_to_string(0)
    except Exception:
        return None


def _zxing_text(image: Image.Image) -> str | None:
    try:
        import zxingcpp
    except ImportError:
        return None
    try:
        results = zxingcpp.read_barcodes(
            image,
            formats=zxingcpp.BarcodeFormat.PDF417,
            try_rotate=True,
            try_downscale=True,
            try_invert=True,
        )
    except Exception:
        return None
    for result in results:
        raw = result.bytes
        if not raw:
            continue
        return bytes(raw).decode(BARCODE_ENCODING)
    return None


def _search_tiles(image: Image.Image) -> list[Image.Image]:
    """Overlapping crops for a symbol sitting in a larger picture.

    A full card picture can keep zxing-cpp from locking onto a soft
    PDF417. The same reader then finds it in the lower part of the card.
    """
    width, height = image.size
    if width < 600 and height < 450:
        return []
    boxes = (
        (0, 0, int(width * 0.72), int(height * 0.72)),
        (int(width * 0.28), 0, width, int(height * 0.72)),
        (0, int(height * 0.28), int(width * 0.72), height),
        (int(width * 0.28), int(height * 0.28), width, height),
        (0, int(height * 0.45), width, height),
    )
    tiles: list[Image.Image] = []
    for left, top, right, bottom in boxes:
        if right - left < 40 or bottom - top < 40:
            continue
        tiles.append(image.crop((left, top, right, bottom)))
    return tiles


def _crop_image(
    image: Image.Image,
    box: tuple[int, int, int, int],
) -> Image.Image:
    if (
        not isinstance(box, tuple)
        or len(box) != 4
        or any(type(coordinate) is not int for coordinate in box)
    ):
        raise ValueError("crop box must contain four integer pixel coordinates")

    left, top, right, bottom = box
    width, height = image.size
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        raise ValueError(
            f"crop box {box!r} must be a non-empty region within "
            f"image bounds {width}x{height}"
        )
    return image.crop(box)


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
