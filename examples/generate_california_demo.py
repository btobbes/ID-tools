"""Generate a synthetic California AAMVA barcode and labeled demo graphic."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pdf417gen import encode, render_image

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _demo_payload() -> str:
    from aamva_pdf417.aamva import build_payload

    return build_payload(
        iin="636014",
        aamva_version=12,
        jurisdiction_version=0,
        subfile_type="ID",
        elements=(
            ("DAQ", "DEMO0001"),
            ("DCS", "SAMPLE"),
            ("DDE", "U"),
            ("DAC", "TEST"),
            ("DDF", "U"),
            ("DAD", "NONE"),
            ("DDG", "U"),
            ("DCA", "NONE"),
            ("DCB", "NONE"),
            ("DCD", "NONE"),
            ("DBD", "01012026"),
            ("DBB", "01012000"),
            ("DBA", "01012030"),
            ("DBC", "9"),
            ("DAU", "NONE"),
            ("DAY", "NONE"),
            ("DAG", "NONE"),
            ("DAI", "NONE"),
            ("DAJ", "CA"),
            ("DAK", "00000"),
            ("DCF", "DEMO0001"),
            ("DCG", "USA"),
            ("DDA", "N"),
        ),
    )


def _verify_barcode(image_path: Path, payload: str) -> None:
    import zxingcpp

    with Image.open(image_path) as image:
        results = zxingcpp.read_barcodes(
            image,
            formats=zxingcpp.BarcodeFormat.PDF417,
        )
    if not results:
        raise RuntimeError(f"no PDF417 barcode found in {image_path}")
    decoded = bytes(results[0].bytes).decode("iso-8859-1")
    if decoded != payload:
        raise RuntimeError(f"decoded payload did not match in {image_path}")


def _make_barcode(payload: str, output_path: Path) -> Image.Image:
    # These are generic demo settings, not a measured California card layout.
    codes = encode(
        payload,
        columns=6,
        security_level=3,
        encoding="iso-8859-1",
    )
    barcode = render_image(codes, scale=4, ratio=3, padding=20).convert("RGB")
    barcode.save(output_path, format="PNG")
    _verify_barcode(output_path, payload)
    return barcode


def _make_demo_graphic(barcode: Image.Image, output_path: Path) -> None:
    width, height = 1100, 700
    canvas = Image.new("RGB", (width, height), "#f5f2e9")
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default(size=27)
    label_font = ImageFont.load_default(size=25)
    title_font = ImageFont.load_default(size=43)

    draw.rounded_rectangle(
        (22, 22, 1078, 678),
        radius=28,
        fill="#fffdf8",
        outline="#293d52",
        width=5,
    )
    draw.rounded_rectangle(
        (22, 22, 1078, 145),
        radius=25,
        fill="#18334c",
    )
    draw.rectangle((22, 104, 1078, 145), fill="#18334c")
    draw.text((58, 49), "CALIFORNIA  |  TEST EXAMPLE", font=title_font, fill="white")
    draw.text((60, 170), "SYNTHETIC AAMVA PDF417", font=label_font, fill="#18334c")
    draw.text(
        (60, 211),
        "Dummy data only - not a California ID design",
        font=font,
        fill="#293d52",
    )
    draw.text(
        (60, 260),
        "DEMO ONLY - NOT VALID ID",
        font=label_font,
        fill="#a3212b",
    )

    barcode.thumbnail((950, 330), Image.Resampling.LANCZOS)
    x = (width - barcode.width) // 2
    y = 310 + (330 - barcode.height) // 2
    canvas.paste(barcode, (x, y))

    draw.line((55, 636, 1045, 636), fill="#d3d8dc", width=2)
    draw.text(
        (60, 647),
        "SYNTHETIC TEST FIXTURE - NOT VALID FOR IDENTIFICATION",
        font=label_font,
        fill="#a3212b",
    )
    canvas.save(output_path, format="PNG")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("generated-demo"),
        help="directory for the barcode and demo graphic (default: generated-demo)",
    )
    args = parser.parse_args(argv)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    payload = _demo_payload()
    from aamva_pdf417.aamva import parse_payload

    record = parse_payload(payload)
    if (
        record.warnings
        or record.header.iin != "636014"
        or dict(record.elements).get("DAJ") != "CA"
    ):
        raise RuntimeError(f"unexpected synthetic California payload: {record.warnings}")

    barcode_path = args.output_dir / "california_aamva_demo_barcode.png"
    graphic_path = args.output_dir / "california_id_back_demo.png"
    barcode = _make_barcode(payload, barcode_path)
    _make_demo_graphic(barcode, graphic_path)
    _verify_barcode(graphic_path, payload)

    print(f"Barcode: {barcode_path}")
    print(f"Demo graphic: {graphic_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
