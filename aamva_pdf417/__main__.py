"""Command line for the AAMVA PDF417 tools.

Run these from the repository root:

    python -m aamva_pdf417 roundtrip
    python -m aamva_pdf417 inspect
    python -m aamva_pdf417 generate --sample --output sample.png
    python -m aamva_pdf417 decode sample.png
    python -m aamva_pdf417 compare --front front.jpg --back back.jpg
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from aamva_pdf417.aamva import AamvaError, format_record, parse_payload
from aamva_pdf417.barcode import (
    DecodeError,
    EncodeError,
    decode_barcode,
    generate_barcode,
    verify_barcode,
)
from aamva_pdf417.comparison import (
    OCR_REVIEW_THRESHOLD,
    compare_front_fields,
    inspect_barcode_payload,
)
from aamva_pdf417.front_ocr import OcrError, read_front_details
from aamva_pdf417.sample_data import SAMPLE_PAYLOAD


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="aamva_pdf417",
        description=(
            "Generate, decode, and inspect PDF417 payloads for AAMVA DL/ID barcodes."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    roundtrip = subparsers.add_parser(
        "roundtrip",
        help="encode the checked-in sample and decode it back",
    )
    roundtrip.add_argument(
        "--output",
        type=Path,
        help="keep the PNG at this path",
    )

    generate = subparsers.add_parser("generate", help="encode a payload to a PNG")
    generate.add_argument("--output", required=True, type=Path)
    source = generate.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--sample",
        action="store_true",
        help="encode the checked-in sample payload",
    )
    source.add_argument("--input", type=Path, help="read a payload file as ISO-8859-1")
    source.add_argument("--text", help="encode this text")

    decode = subparsers.add_parser("decode", help="decode a PDF417 from an image, photo or PDF")
    decode.add_argument("image", type=Path)
    decode.add_argument(
        "--raw",
        action="store_true",
        help="write ISO-8859-1 bytes to stdout. Default output is a Python repr",
    )
    decode.add_argument(
        "--crop-box",
        nargs=4,
        type=int,
        metavar=("LEFT", "TOP", "RIGHT", "BOTTOM"),
        help="decode only this pixel region; right and bottom are exclusive",
    )

    compare = subparsers.add_parser(
        "compare",
        help="OCR front-side fields and compare them with a decoded back barcode",
    )
    compare.add_argument("--front", required=True, type=Path, help="front-side image")
    compare.add_argument("--back", required=True, type=Path, help="back-side image")

    inspect = subparsers.add_parser(
        "inspect",
        help="parse a payload and print the header, warnings, and elements",
    )
    inspect.add_argument(
        "--sample",
        action="store_true",
        help="inspect the checked-in sample (this is the default)",
    )
    inspect.add_argument("--input", type=Path, help="read a payload file as ISO-8859-1")
    inspect.add_argument(
        "--strict",
        action="store_true",
        help="exit 1 when the parser reports any warning",
    )

    args = parser.parse_args(argv)
    try:
        if args.command == "roundtrip":
            return _roundtrip(args.output)
        if args.command == "generate":
            return _generate(args.output, args.sample, args.input, args.text)
        if args.command == "decode":
            box = args.crop_box
            crop_box = None if box is None else (box[0], box[1], box[2], box[3])
            return _decode(args.image, args.raw, crop_box)
        if args.command == "compare":
            return _compare(args.front, args.back)
        if args.command == "inspect":
            return _inspect(args.sample, args.input, args.strict)
    except (EncodeError, DecodeError, AamvaError, OcrError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    raise RuntimeError(f"unknown command {args.command}")


def _roundtrip(output: Path | None) -> int:
    if output is not None:
        matched = verify_barcode(output, SAMPLE_PAYLOAD)
    else:
        with tempfile.TemporaryDirectory() as temporary:
            matched = verify_barcode(Path(temporary) / "roundtrip.png", SAMPLE_PAYLOAD)
    if matched:
        print("round trip matched the original payload")
        return 0
    print("round trip did not match the original payload", file=sys.stderr)
    return 1


def _generate(output: Path, sample: bool, input_path: Path | None, text: str | None) -> int:
    if sample:
        payload = SAMPLE_PAYLOAD
    elif input_path is not None:
        payload = input_path.read_bytes().decode("iso-8859-1")
    else:
        payload = text if text is not None else ""
    print(generate_barcode(payload, output))
    return 0


def _decode(
    image: Path,
    raw: bool,
    box: tuple[int, int, int, int] | None = None,
) -> int:
    text = decode_barcode(image, box=box)
    if raw:
        sys.stdout.buffer.write(text.encode("iso-8859-1"))
        return 0
    print(repr(text))
    return 0


def _compare(front_image: Path, back_image: Path) -> int:
    front = read_front_details(front_image)
    payload = decode_barcode(back_image)
    barcode = inspect_barcode_payload(payload)
    comparison = compare_front_fields(
        front.fields, barcode, front.confidences, front.contested
    )
    issuer = barcode.issuer
    fields = dict(barcode.elements)
    statuses: dict[str, int] = {}
    for item in comparison.comparisons:
        statuses[item.status] = statuses.get(item.status, 0) + 1
    report = {
        "front_ocr": {
            "fields": front.fields,
            "confidences": front.confidences,
            "contested": list(front.contested),
            "raw_text": front.raw_text,
            "warnings": front.warnings,
        },
        "barcode": {
            "standard_format": barcode.standard_format,
            "file_type": barcode.file_type,
            "iin": barcode.iin,
            "issuer": (
                {
                    "name": issuer.name,
                    "abbreviation": issuer.abbreviation,
                    "country": issuer.country,
                }
                if issuer is not None
                else None
            ),
            "elements": fields,
            "warnings": barcode.warnings,
        },
        "comparison": [asdict(item) for item in comparison.comparisons],
        "summary": statuses,
        "ocr_confidence_review_threshold": OCR_REVIEW_THRESHOLD,
        "warnings": list(dict.fromkeys(front.warnings + comparison.warnings)),
        "note": (
            "OCR and barcode comparisons are advisory. A match does not prove "
            "that an ID is genuine."
        ),
    }
    print(json.dumps(report, indent=2))
    return 0


def _inspect(sample: bool, input_path: Path | None, strict: bool) -> int:
    if sample and input_path is not None:
        raise AamvaError("pass only one of --sample and --input")
    if input_path is not None:
        payload = input_path.read_bytes().decode("iso-8859-1")
        source = str(input_path)
    else:
        payload = SAMPLE_PAYLOAD
        source = "sample"
    record = parse_payload(payload)
    print(f"source: {source}")
    print(format_record(record), end="")
    if strict and record.warnings:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
