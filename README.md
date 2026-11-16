# ID-tools

Code for PDF417 barcodes used on AAMVA driver license and identification cards. It writes a payload to a PNG, reads that PNG back, and splits the payload into its header and data elements.

`aamva_pdf417/library.py` is the function list. Creating a barcode, verifying it, reading the structured record, and placing a barcode onto a synthetic/demo image are implemented. Extracting a barcode from a larger picture is still a placeholder. Placement centers the barcode at native size by default, or resizes it to a supplied pixel box. Use this helper only with synthetic/demo images, not real identity-card photos. `exercise_functions` runs every step on five images and records placeholder and error results.

The checked-in sample string round-trips through the barcode. Its header counts disagree with the bytes that follow, and the parser reports that mismatch while leaving the string unchanged. Read `AGENTS.md` before changing this repo.

## Setup

Developed and tested on Python 3.12.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Run commands from the repository root. `pdf417decoder` pulls in OpenCV, so the install is large.

## Use

```bash
pytest
python -m aamva_pdf417 roundtrip
python -m aamva_pdf417 inspect
python -m aamva_pdf417 generate --sample --output sample.png
python -m aamva_pdf417 decode sample.png
python examples/generate_california_demo.py --output-dir generated-demo
```

`inspect` prints warnings and still exits 0. `inspect --strict` exits 1 when any warning is present. The built-in sample has warnings, so strict mode fails on it on purpose.

A matching round trip means the image still holds the same string. It does not say anything about a physical card. `decode` tries a second reader, and searches overlapping parts of a larger picture, when the first reader finds no symbol. It does not rebuild bars that are no longer there.

The demo script writes a synthetic AAMVA PDF417 barcode and a clearly labeled California test graphic. It uses California's IIN and `DAJ=CA`, but generic barcode settings rather than a California card layout. The output is not valid for identification.
