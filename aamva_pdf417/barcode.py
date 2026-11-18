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
from tempfile import TemporaryDirectory

import cv2
import numpy as np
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


def decode_barcode(
    image_path: str | Path,
    *,
    box: tuple[int, int, int, int] | None = None,
) -> str:
    """Return the text of the first PDF417 symbol in an image, photo, or PDF.

    pdf417decoder reads the picture first. That is the path the tests use.
    If it finds nothing, it is tried again after a white quiet zone is
    added. zxing-cpp then reads the picture, a 2x nearest-neighbor
    enlargement when the picture is small, and overlapping crops when
    the picture is large. After that zxing-cpp is retried on small
    rotations for photographed symbols. If all of that fails and no
    ``box`` was given, likely AAMVA barcode regions are cropped, enlarged,
    and tried; a region is accepted only when its text looks like an AAMVA
    payload. A symbol whose narrow bars are smeared still raises
    ``DecodeError``. The text is not repaired.

    ``box`` optionally limits decoding to a pixel region expressed as
    ``(left, top, right, bottom)``. The right and bottom edges are exclusive.
    Coordinates refer to the stored pixels, as in ``extract_barcode_image``.
    Without a box the picture is first turned upright using its EXIF
    orientation. For a PDF, every page is rendered and tried in order, and
    ``box`` applies to each rendered page.
    """
    path = Path(image_path)
    if not path.is_file():
        raise DecodeError(f"image not found: {path}")
    if path.suffix.casefold() == ".pdf":
        return _decode_pdf(path, box)
    try:
        with Image.open(path) as image:
            if box is None:
                prepared = ImageOps.exif_transpose(image).convert("RGB")
            else:
                prepared = _crop_image(image.convert("RGB"), box)
    except ValueError as exc:
        raise DecodeError(str(exc)) from exc
    except OSError as exc:
        raise DecodeError(f"failed to decode {path}: {exc}") from exc

    try:
        return _decode_single_image(prepared)
    except DecodeError:
        if box is not None:
            raise
        for candidate in _candidate_regions(prepared):
            try:
                decoded = _decode_single_image(candidate)
            except DecodeError:
                continue
            if _looks_like_aamva_payload(decoded):
                return decoded
        raise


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
        if _zxing_read_is_confirmed(image, bytes(raw)):
            return bytes(raw).decode(BARCODE_ENCODING)
    return None


def _zxing_read_is_confirmed(image: Image.Image, raw: bytes) -> bool:
    """True when a second, slightly different view decodes to the same bytes.

    zxing-cpp can report a soft or skewed symbol as valid after
    Reed-Solomon correction lands on the wrong codewords. That text is
    wrong but carries no error. A miscorrection does not repeat when the
    picture is rotated or resized a little, while a real read does. A read
    seen only once is discarded, not returned.
    """
    try:
        import zxingcpp
    except ImportError:
        return False
    for variant in _confirmation_views(image):
        try:
            results = zxingcpp.read_barcodes(
                variant,
                formats=zxingcpp.BarcodeFormat.PDF417,
                try_rotate=True,
                try_downscale=True,
                try_invert=True,
            )
        except Exception:
            continue
        if any(result.bytes and bytes(result.bytes) == raw for result in results):
            return True
    return False


def _confirmation_views(image: Image.Image):
    for angle in (2, -2):
        yield image.rotate(
            angle,
            resample=Image.Resampling.BICUBIC,
            expand=True,
            fillcolor="white",
        )
    for scale in (1.25, 0.8):
        yield image.resize(
            (max(1, round(image.width * scale)), max(1, round(image.height * scale))),
            Image.Resampling.LANCZOS,
        )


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


def _decode_pdf(path: Path, box: tuple[int, int, int, int] | None = None) -> str:
    try:
        from aamva_pdf417.document import render_pdf_pages
    except ImportError as exc:
        raise DecodeError(
            "PDF input requires pymupdf; install project requirements"
        ) from exc
    with TemporaryDirectory() as temporary:
        try:
            pages = render_pdf_pages(path, Path(temporary), dpi=200)
        except DecodeError:
            raise
        except Exception as exc:
            raise DecodeError(f"failed to decode {path}: {exc}") from exc
        for page in pages:
            try:
                return decode_barcode(page, box=box)
            except DecodeError:
                continue
    raise DecodeError("no PDF417 barcode found")


def _decode_single_image(image: Image.Image) -> str:
    decoded = _first_payload(image)
    if decoded is None:
        decoded = _decode_with_zxing(image)
    if decoded is None:
        raise DecodeError("no PDF417 barcode found")
    return decoded


def _candidate_regions(image: Image.Image) -> tuple[Image.Image, ...]:
    try:
        return _aamva_barcode_regions(image)
    except Exception:
        return ()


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
    try:
        import zxingcpp
    except ImportError:
        return None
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
            try:
                results = zxingcpp.read_barcodes(
                    candidate,
                    formats=zxingcpp.BarcodeFormat.PDF417,
                )
            except Exception:
                return None
            for result in results:
                if result.bytes and _zxing_read_is_confirmed(
                    candidate, bytes(result.bytes)
                ):
                    return bytes(result.bytes).decode(BARCODE_ENCODING)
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
