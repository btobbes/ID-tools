"""Build a paired front/back test set from IDNet California fronts.

IDNet (https://arxiv.org/abs/2408.01690, CC0 on Zenodo) holds synthetic
driver license fronts only. This script takes the genuine front and the
text-replaced front of each card, builds an AAMVA payload from the values
IDNet printed on the genuine front, and renders a labeled synthetic back that
carries that payload as a PDF417. The genuine front agrees with the back by
construction. The text-replaced front disagrees with it in known fields.

The back is a plain labeled test graphic, not a California card design. The
PDF417 uses the symbol format measured on one California card (13 data
columns, error-correction level 5, row height 2 modules). Other IDNet states
are not supported until their symbol format is measured or cited.

    python examples/build_idnet_paired_set.py build --count 25 --output-dir ../idnet-paired
    python examples/build_idnet_paired_set.py evaluate ../idnet-paired

``build`` reads single files out of the remote Zenodo archive with HTTP range
requests, so the 15 GB archive is not downloaded. Pass ``--zip`` to read a
local copy instead. ``evaluate`` needs the Tesseract executable.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import struct
import sys
import urllib.request
import zipfile
import zlib
from collections import Counter
from pathlib import Path
from typing import Mapping, Protocol

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from aamva_pdf417.aamva import build_payload, parse_payload  # noqa: E402

STATE = "CA"
IIN = "636014"
# The element set below is the mandatory list shared by AAMVA versions 09 to
# 12. Version 10 (October 2020) is a choice for this test set, not a reading
# of a California card.
AAMVA_VERSION = 10
JURISDICTION_VERSION = 0
# Measured on one California card; see AGENTS.md, "Barcode API".
SYMBOL_COLUMNS = 13
SYMBOL_SECURITY_LEVEL = 5
SYMBOL_RATIO = 2
SYMBOL_SCALE = 4

ARCHIVE_URL = "https://zenodo.org/api/records/13854897/files/CA.zip/content"
GENUINE_FOLDER = f"{STATE}/positive"
TAMPERED_FOLDER = f"{STATE}/fraud1_copy_and_move"
GENUINE_ANNOTATIONS = f"{STATE}/meta/detailed_with_fraud_info/{STATE}_original_annotation.json"
TAMPERED_ANNOTATIONS = (
    f"{STATE}/meta/detailed_with_fraud_info/{STATE}_textfieldreplacement_annotation.json"
)

BACK_SIZE = (1440, 900)
CAPTURE_LEVELS = ("mild", "moderate", "hard")
COMPARE_FIELDS = (
    "license_number",
    "full_name",
    "date_of_birth",
    "expiration_date",
    "issue_date",
    "street",
    "city",
    "state",
    "postal_code",
    "sex",
    "height",
    "eye_color",
    "hair_color",
    "weight",
)
AGREE_STATUSES = ("match", "partial_match")

_CITY_LINE = re.compile(r"^(?P<city>.+?),\s*(?P<state>[A-Z]{2})\s+(?P<zip>\d{5})(?:-?(?P<plus4>\d{4}))?$")
_HEIGHT = re.compile(r"^(\d)'-(\d{2})''$")
_DATE = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")


class PairedSetError(Exception):
    """The source data cannot be turned into a paired card."""


class Archive(Protocol):
    def names(self) -> list[str]: ...

    def read(self, name: str) -> bytes: ...


class LocalArchive:
    """A downloaded IDNet state zip."""

    def __init__(self, path: Path) -> None:
        self._zip = zipfile.ZipFile(path)

    def names(self) -> list[str]:
        return self._zip.namelist()

    def read(self, name: str) -> bytes:
        return self._zip.read(name)


class RemoteArchive:
    """Read single entries of a remote zip with HTTP range requests."""

    def __init__(self, url: str) -> None:
        self._url = url
        self._entries = self._read_directory()

    def names(self) -> list[str]:
        return list(self._entries)

    def read(self, name: str) -> bytes:
        size, compressed_size, method, offset = self._entries[name]
        # The local header's name and extra lengths are not known up front,
        # so fetch some slack after the 30 fixed bytes.
        blob = self._range(offset, offset + 30 + 2048 + compressed_size)
        if blob[:4] != b"PK\x03\x04":
            raise PairedSetError(f"no local file header for {name}")
        name_length, extra_length = struct.unpack("<HH", blob[26:30])
        start = 30 + name_length + extra_length
        data = blob[start : start + compressed_size]
        if method == 8:
            data = zlib.decompress(data, -15)
        elif method != 0:
            raise PairedSetError(f"unsupported compression method {method} for {name}")
        if len(data) != size:
            raise PairedSetError(f"short read for {name}: {len(data)} of {size} bytes")
        return data

    def _request(self, range_header: str):
        request = urllib.request.Request(
            self._url,
            headers={"Range": range_header, "User-Agent": "idnet-paired-set"},
        )
        return urllib.request.urlopen(request, timeout=120)

    def _range(self, first: int, last: int) -> bytes:
        with self._request(f"bytes={first}-{last}") as response:
            if response.status != 206:
                raise PairedSetError("server did not honor the range request")
            return response.read()

    def _read_directory(self) -> dict[str, tuple[int, int, int, int]]:
        with self._request("bytes=-65536") as response:
            if response.status != 206:
                raise PairedSetError("server did not honor the range request")
            tail = response.read()
        end = tail.rfind(b"PK\x05\x06")
        if end < 0:
            raise PairedSetError("no zip end-of-central-directory record")
        directory_size, directory_offset = struct.unpack("<II", tail[end + 12 : end + 20])
        zip64 = tail.rfind(b"PK\x06\x06")
        if zip64 >= 0:
            directory_size, directory_offset = struct.unpack(
                "<QQ", tail[zip64 + 40 : zip64 + 56]
            )
        directory = self._range(directory_offset, directory_offset + directory_size - 1)
        return _parse_central_directory(directory)


def _parse_central_directory(directory: bytes) -> dict[str, tuple[int, int, int, int]]:
    entries: dict[str, tuple[int, int, int, int]] = {}
    position = 0
    while directory[position : position + 4] == b"PK\x01\x02":
        (method,) = struct.unpack("<H", directory[position + 10 : position + 12])
        compressed_size, size = struct.unpack("<II", directory[position + 20 : position + 28])
        name_length, extra_length, comment_length = struct.unpack(
            "<HHH", directory[position + 28 : position + 34]
        )
        (offset,) = struct.unpack("<I", directory[position + 42 : position + 46])
        name_end = position + 46 + name_length
        name = directory[position + 46 : name_end].decode("utf-8", "replace")
        extra = directory[name_end : name_end + extra_length]
        cursor = 0
        while cursor + 4 <= len(extra):
            header_id, length = struct.unpack("<HH", extra[cursor : cursor + 4])
            if header_id == 1:  # zip64: 8-byte values for each saturated field
                field = cursor + 4
                if size == 0xFFFFFFFF:
                    (size,) = struct.unpack("<Q", extra[field : field + 8])
                    field += 8
                if compressed_size == 0xFFFFFFFF:
                    (compressed_size,) = struct.unpack("<Q", extra[field : field + 8])
                    field += 8
                if offset == 0xFFFFFFFF:
                    (offset,) = struct.unpack("<Q", extra[field : field + 8])
            cursor += 4 + length
        entries[name] = (size, compressed_size, method, offset)
        position = name_end + extra_length + comment_length
    return entries


def _value(annotation: Mapping[str, object], key: str) -> str:
    field = annotation.get(key)
    if not isinstance(field, Mapping) or not isinstance(field.get("value"), str):
        raise PairedSetError(f"annotation has no {key} value")
    return field["value"].strip()


def _aamva_date(value: str) -> str:
    match = _DATE.match(value)
    if not match:
        raise PairedSetError(f"not an MM/DD/YYYY date: {value!r}")
    return "".join(match.groups())


def _aamva_height(value: str) -> str:
    match = _HEIGHT.match(value)
    if not match:
        raise PairedSetError(f"unexpected height: {value!r}")
    return f"{int(match.group(1)) * 12 + int(match.group(2)):03d} in"


def _aamva_weight(value: str) -> str:
    match = re.fullmatch(r"(\d{1,3}) lb", value)
    if not match:
        raise PairedSetError(f"unexpected weight: {value!r}")
    return f"{int(match.group(1)):03d}"


def _split_city_line(value: str) -> tuple[str, str, str]:
    match = _CITY_LINE.match(value)
    if not match:
        raise PairedSetError(f"unexpected city line: {value!r}")
    return match.group("city"), match.group("state"), match.group("zip")


def elements_from_annotation(annotation: Mapping[str, object]) -> tuple[tuple[str, str], ...]:
    """Map one IDNet genuine-front annotation to AAMVA DL elements."""
    sex = {"M": "1", "F": "2"}.get(_value(annotation, "list_15"))
    if sex is None:
        raise PairedSetError(f"unexpected sex: {_value(annotation, 'list_15')!r}")
    city, state, postal_code = _split_city_line(_value(annotation, "list_8s"))
    return (
        ("DAQ", _value(annotation, "list_4d")),
        ("DCS", _value(annotation, "list_1")),
        ("DDE", "N"),
        ("DAC", _value(annotation, "list_2")),
        ("DDF", "N"),
        ("DAD", "NONE"),
        ("DDG", "N"),
        ("DCA", _value(annotation, "list_9")),
        ("DCB", _value(annotation, "list_12")),
        ("DCD", _value(annotation, "list_9a")),
        ("DBD", _aamva_date(_value(annotation, "list_4a"))),
        ("DBB", _aamva_date(_value(annotation, "list_3"))),
        ("DBA", _aamva_date(_value(annotation, "list_4b"))),
        ("DBC", sex),
        ("DAU", _aamva_height(_value(annotation, "list_16"))),
        ("DAY", _value(annotation, "list_18")),
        ("DAG", _value(annotation, "list_8f")),
        ("DAI", city),
        ("DAJ", state),
        # Nine digits; the +4 is zero-filled when unknown.
        ("DAK", f"{postal_code}0000"),
        ("DCF", _value(annotation, "list_5")),
        ("DCG", "USA"),
        ("DAW", _aamva_weight(_value(annotation, "list_17"))),
        ("DAZ", _value(annotation, "list_19")),
    )


def payload_from_annotation(annotation: Mapping[str, object]) -> str:
    return build_payload(
        iin=IIN,
        aamva_version=AAMVA_VERSION,
        jurisdiction_version=JURISDICTION_VERSION,
        subfile_type="DL",
        elements=elements_from_annotation(annotation),
    )


def printed_fields(annotation: Mapping[str, object]) -> dict[str, str]:
    """The genuine front's printed values, keyed by ``compare`` field name."""
    city, state, postal_code = _split_city_line(_value(annotation, "list_8s"))
    return {
        "license_number": _value(annotation, "list_4d"),
        "full_name": f"{_value(annotation, 'list_2')} {_value(annotation, 'list_1')}",
        "date_of_birth": _value(annotation, "list_3"),
        "expiration_date": _value(annotation, "list_4b"),
        "issue_date": _value(annotation, "list_4a"),
        "street": _value(annotation, "list_8f"),
        "city": city,
        "state": state,
        "postal_code": postal_code,
        "sex": _value(annotation, "list_15"),
        "height": _value(annotation, "list_16"),
        "eye_color": _value(annotation, "list_18"),
        "hair_color": _value(annotation, "list_19"),
        "weight": _value(annotation, "list_17"),
    }


def tampered_printed_fields(
    genuine: Mapping[str, str], replacement: Mapping[str, object]
) -> dict[str, str]:
    """Apply IDNet's text-replacement annotation to the genuine printed values."""

    def new_value(key: str) -> str:
        field = replacement.get(key)
        if not isinstance(field, Mapping) or not isinstance(field.get("new_value"), str):
            raise PairedSetError(f"text-replacement annotation has no {key}")
        return field["new_value"].strip()

    city, state, postal_code = _split_city_line(new_value("address_line_2"))
    fields = dict(genuine)
    fields.update(
        {
            "license_number": new_value("driver_license"),
            "full_name": f"{new_value('first_name')} {new_value('last_name')}",
            "date_of_birth": new_value("DOB"),
            "issue_date": new_value("issue_date"),
            "street": new_value("address_line_1"),
            "city": city,
            "state": state,
            "postal_code": postal_code,
        }
    )
    return fields


def render_back(payload: str, output_path: Path) -> Path:
    """Write a labeled synthetic back carrying ``payload`` and check it decodes."""
    from pdf417gen import encode, render_image

    from aamva_pdf417.barcode import BARCODE_ENCODING, decode_barcode

    codes = encode(
        payload,
        columns=SYMBOL_COLUMNS,
        security_level=SYMBOL_SECURITY_LEVEL,
        encoding=BARCODE_ENCODING,
    )
    barcode = render_image(
        codes, scale=SYMBOL_SCALE, ratio=SYMBOL_RATIO, padding=5 * SYMBOL_SCALE
    ).convert("RGB")

    width, height = BACK_SIZE
    canvas = Image.new("RGB", BACK_SIZE, "#f4f1e8")
    draw = ImageDraw.Draw(canvas)
    title = ImageFont.load_default(size=44)
    label = ImageFont.load_default(size=30)
    draw.rounded_rectangle((16, 16, width - 16, height - 16), radius=36, outline="#293d52", width=5)
    draw.text((60, 50), "SYNTHETIC TEST BACK", font=title, fill="#18334c")
    draw.text(
        (60, 112),
        "Generated from IDNet synthetic data. Not a California card design.",
        font=label,
        fill="#293d52",
    )
    if barcode.width > width - 80 or barcode.height > height - 330:
        raise PairedSetError("barcode does not fit the synthetic back")
    canvas.paste(barcode, ((width - barcode.width) // 2, 200 + (height - 330 - barcode.height) // 2))
    draw.text(
        (60, height - 96),
        "TEST FIXTURE - NOT VALID FOR IDENTIFICATION",
        font=label,
        fill="#a3212b",
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output_path, format="PNG")
    if decode_barcode(output_path) != payload:
        raise PairedSetError(f"rendered back does not decode to its payload: {output_path}")
    return output_path


_CAPTURE_SETTINGS = {
    # rotation in degrees, corner shift as a fraction of the short side,
    # resize factor, gaussian blur radius, motion blur length, noise sigma,
    # glare strength, JPEG quality.
    "mild": dict(rotation=1.5, shift=0.01, resize=0.85, blur=0.6, motion=0, noise=3.0, glare=0.0, quality=85),
    "moderate": dict(rotation=4.0, shift=0.025, resize=0.6, blur=1.0, motion=0, noise=6.0, glare=0.25, quality=65),
    "hard": dict(rotation=7.0, shift=0.045, resize=0.45, blur=1.2, motion=7, noise=10.0, glare=0.5, quality=45),
}


def simulate_capture(image: Image.Image, level: str, seed: int) -> Image.Image:
    """Return a camera-like view of ``image``: skew, blur, glare, noise, JPEG.

    The result is deterministic for a given image, level, and seed.
    """
    import cv2

    settings = _CAPTURE_SETTINGS[level]
    rng = np.random.default_rng(seed)
    source = np.asarray(image.convert("RGB"))
    height, width = source.shape[:2]

    margin = int(0.08 * min(width, height))
    frame_width, frame_height = width + 2 * margin, height + 2 * margin
    corners = np.float32(
        [[margin, margin], [margin + width, margin], [margin + width, margin + height], [margin, margin + height]]
    )
    limit = settings["shift"] * min(width, height)
    moved = corners + rng.uniform(-limit, limit, size=(4, 2)).astype(np.float32)
    angle = float(rng.choice([-1.0, 1.0])) * settings["rotation"]
    rotation = cv2.getRotationMatrix2D((frame_width / 2, frame_height / 2), angle, 1.0)
    moved = cv2.transform(moved[None, :, :], rotation)[0]
    start = np.float32([[0, 0], [width, 0], [width, height], [0, height]])
    transform = cv2.getPerspectiveTransform(start, np.float32(moved))
    background = tuple(int(value) for value in rng.integers(70, 130, size=3))
    frame = cv2.warpPerspective(
        source,
        transform,
        (frame_width, frame_height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=background,
    )

    scale = settings["resize"]
    frame = cv2.resize(
        frame,
        (max(1, round(frame_width * scale)), max(1, round(frame_height * scale))),
        interpolation=cv2.INTER_AREA,
    )
    picture = Image.fromarray(frame).filter(ImageFilter.GaussianBlur(settings["blur"]))
    pixels = np.asarray(picture).astype(np.float32)

    if settings["motion"]:
        kernel = np.zeros((settings["motion"], settings["motion"]), np.float32)
        kernel[settings["motion"] // 2, :] = 1.0 / settings["motion"]
        pixels = cv2.filter2D(pixels, -1, kernel)

    if settings["glare"]:
        rows, columns = np.mgrid[0 : pixels.shape[0], 0 : pixels.shape[1]]
        center_row = rng.uniform(0.2, 0.8) * pixels.shape[0]
        center_column = rng.uniform(0.2, 0.8) * pixels.shape[1]
        spread = 0.35 * max(pixels.shape[:2])
        glow = np.exp(-((rows - center_row) ** 2 + (columns - center_column) ** 2) / (2 * spread**2))
        pixels = pixels + (255.0 - pixels) * (settings["glare"] * glow)[:, :, None]

    pixels = pixels + rng.normal(0.0, settings["noise"], size=pixels.shape)
    picture = Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8))
    buffer = io.BytesIO()
    picture.save(buffer, format="JPEG", quality=settings["quality"])
    buffer.seek(0)
    return Image.open(buffer).convert("RGB")


def _decode_outcome(path: Path, payload: str) -> str:
    """``decoded``, ``not_read``, or ``wrong_text`` (a read that is not the payload)."""
    from aamva_pdf417.barcode import DecodeError, decode_barcode

    try:
        return "decoded" if decode_barcode(path) == payload else "wrong_text"
    except DecodeError:
        return "not_read"


def build_set(archive: Archive, output_dir: Path, count: int, seed: int = 0) -> dict[str, object]:
    """Write ``count`` paired cards under ``output_dir`` and return the manifest."""
    genuine = json.loads(archive.read(GENUINE_ANNOTATIONS))
    tampered = json.loads(archive.read(TAMPERED_ANNOTATIONS))
    available = set(archive.names())
    card_names = sorted(
        name
        for name in genuine
        if name in tampered
        and f"{GENUINE_FOLDER}/{name}" in available
        and f"{TAMPERED_FOLDER}/{name}" in available
    )[:count]
    if len(card_names) < count:
        raise PairedSetError(f"only {len(card_names)} cards have both fronts and annotations")

    cards = []
    for name in card_names:
        card_id = Path(name).stem
        card_dir = output_dir / STATE / card_id
        card_dir.mkdir(parents=True, exist_ok=True)
        (card_dir / "front_genuine.png").write_bytes(archive.read(f"{GENUINE_FOLDER}/{name}"))
        (card_dir / "front_text_replaced.png").write_bytes(
            archive.read(f"{TAMPERED_FOLDER}/{name}")
        )

        payload = payload_from_annotation(genuine[name])
        record = parse_payload(payload)
        if record.warnings:
            raise PairedSetError(f"payload for {card_id} has warnings: {record.warnings}")
        (card_dir / "payload.txt").write_bytes(payload.encode("iso-8859-1"))

        back = render_back(payload, card_dir / "back_clean.png")
        backs = {"clean": {"file": "back_clean.png", "outcome": "decoded"}}
        with Image.open(back) as clean:
            for level in CAPTURE_LEVELS:
                capture_seed = zlib.crc32(f"{seed}:{card_id}:{level}".encode())
                capture_path = card_dir / f"back_{level}.jpg"
                simulate_capture(clean, level, capture_seed).save(capture_path, quality=95)
                backs[level] = {
                    "file": capture_path.name,
                    "outcome": _decode_outcome(capture_path, payload),
                }

        genuine_printed = printed_fields(genuine[name])
        tampered_printed = tampered_printed_fields(genuine_printed, tampered[name])
        cards.append(
            {
                "id": card_id,
                "directory": f"{STATE}/{card_id}",
                "payload": "payload.txt",
                "elements": dict(record.elements),
                "backs": backs,
                "fronts": {
                    "genuine": {
                        "file": "front_genuine.png",
                        "printed": genuine_printed,
                        "differs_from_barcode": [],
                    },
                    "text_replaced": {
                        "file": "front_text_replaced.png",
                        "printed": tampered_printed,
                        "differs_from_barcode": [
                            field
                            for field in COMPARE_FIELDS
                            if tampered_printed[field] != genuine_printed[field]
                        ],
                    },
                },
            }
        )

    manifest = {
        "source": "IDNet (CC0), https://arxiv.org/abs/2408.01690",
        "state": STATE,
        "iin": IIN,
        "aamva_version": AAMVA_VERSION,
        "symbol": {
            "columns": SYMBOL_COLUMNS,
            "security_level": SYMBOL_SECURITY_LEVEL,
            "ratio": SYMBOL_RATIO,
            "scale": SYMBOL_SCALE,
        },
        "seed": seed,
        "note": (
            "Synthetic test data. The back is a labeled test graphic, not a "
            "California card design, and the payload is unsigned."
        ),
        "cards": cards,
    }
    (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def evaluate_set(output_dir: Path) -> dict[str, object]:
    """Run front OCR and the comparison over every pair and tally the results."""
    from aamva_pdf417.barcode import decode_barcode
    from aamva_pdf417.comparison import compare_front_fields, inspect_barcode_payload
    from aamva_pdf417.front_ocr import read_front_details

    manifest = json.loads((output_dir / "manifest.json").read_text())
    agree: Counter[str] = Counter()
    differ: Counter[str] = Counter()
    by_field: dict[str, Counter[str]] = {field: Counter() for field in COMPARE_FIELDS}
    back_outcomes: dict[str, Counter[str]] = {}
    card_results = []
    for card in manifest["cards"]:
        card_dir = output_dir / card["directory"]
        for level, back in card["backs"].items():
            back_outcomes.setdefault(level, Counter())[back["outcome"]] += 1
        barcode = inspect_barcode_payload(decode_barcode(card_dir / card["backs"]["clean"]["file"]))
        for kind, front in card["fronts"].items():
            ocr = read_front_details(card_dir / front["file"])
            report = compare_front_fields(ocr.fields, barcode, ocr.confidences, ocr.contested)
            statuses = {
                item.field: item.status
                for item in report.comparisons
                if item.field in COMPARE_FIELDS
            }
            for field, status in statuses.items():
                expected_differ = field in front["differs_from_barcode"]
                (differ if expected_differ else agree)[status] += 1
                by_field[field][f"{'differ' if expected_differ else 'agree'}:{status}"] += 1
            card_results.append(
                {"id": card["id"], "front": kind, "ocr": ocr.fields, "statuses": statuses}
            )

    result = {
        "cards": len(manifest["cards"]),
        "back_outcomes": {level: dict(counts) for level, counts in back_outcomes.items()},
        "fields_expected_to_agree": dict(agree),
        "fields_expected_to_differ": dict(differ),
        "by_field": {field: dict(counts) for field, counts in by_field.items()},
        "results": card_results,
    }
    (output_dir / "evaluation.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def _outcome_summary(counts: Mapping[str, int]) -> str:
    return ", ".join(
        f"{counts.get(outcome, 0)} {outcome}" for outcome in ("decoded", "not_read", "wrong_text")
    )


def _print_evaluation(result: Mapping[str, object]) -> None:
    cards = result["cards"]
    print(f"Cards: {cards}")
    for level, counts in result["back_outcomes"].items():
        print(f"Back {level}: {_outcome_summary(counts)}")
    for title, key in (
        ("Fields expected to agree", "fields_expected_to_agree"),
        ("Fields expected to differ", "fields_expected_to_differ"),
    ):
        counts = result[key]
        total = sum(counts.values())
        print(f"{title} ({total}):")
        for status, number in sorted(counts.items(), key=lambda item: -item[1]):
            print(f"  {status}: {number}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="fetch IDNet fronts and write paired backs")
    build.add_argument("--output-dir", type=Path, required=True)
    build.add_argument("--count", type=int, default=25, help="number of cards (default: 25)")
    build.add_argument("--seed", type=int, default=0, help="seed for the capture simulation")
    build.add_argument("--zip", type=Path, help="local IDNet CA.zip instead of the remote archive")
    evaluate = commands.add_parser("evaluate", help="run compare over a built set")
    evaluate.add_argument("output_dir", type=Path)
    args = parser.parse_args(argv)

    if args.command == "build":
        archive: Archive = LocalArchive(args.zip) if args.zip else RemoteArchive(ARCHIVE_URL)
        manifest = build_set(archive, args.output_dir, args.count, args.seed)
        cards = manifest["cards"]
        print(f"Wrote {len(cards)} cards to {args.output_dir}")
        for level in ("clean", *CAPTURE_LEVELS):
            counts = Counter(card["backs"][level]["outcome"] for card in cards)
            print(f"Back {level}: {_outcome_summary(counts)}")
        return 0

    _print_evaluation(evaluate_set(args.output_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
