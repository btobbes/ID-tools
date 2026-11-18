# ID-tools

Code for PDF417 barcodes used on AAMVA driver license and identification cards. It writes a payload to a PNG, reads that PNG back, and splits the payload into its header and data elements.

`aamva_pdf417/library.py` is the function list. Creating, verifying, and reading structured data are implemented. Extracting a barcode from a larger picture and inserting a barcode into an image remain placeholders. `exercise_functions` runs every step on five images and records which calls are still placeholders.

The checked-in sample string round-trips through the barcode. Its header counts disagree with the bytes that follow, and the parser reports that mismatch while leaving the string unchanged. Read `AGENTS.md` before changing this repo.

## Setup

Developed and tested on Python 3.12.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Run commands from the repository root. `pdf417decoder` pulls in OpenCV, so the install is large.
Front-side OCR also needs the Tesseract executable. On Debian or Ubuntu, install it with:

```bash
sudo apt-get install tesseract-ocr
```

## Use

```bash
pytest
python -m aamva_pdf417 roundtrip
python -m aamva_pdf417 inspect
python -m aamva_pdf417 generate --sample --output sample.png
python -m aamva_pdf417 decode sample.png
python -m aamva_pdf417 decode card-back.jpg
python -m aamva_pdf417 compare --front card-front.jpg --back card-back.jpg
python -m aamva_pdf417 decode document.pdf
python -m aamva_pdf417 compare --front document.pdf --back document.pdf
```

`inspect` prints warnings and still exits 0. `inspect --strict` exits 1 when any warning is present. The built-in sample has warnings, so strict mode fails on it on purpose.

A matching round trip means the image still holds the same string. It does not say anything about a physical card.

`decode` can also read PDF417 symbols in photos; it retries with ZXing,
small image rotations, and crops likely AAMVA barcode regions when the symbol
is small within a larger photo.
PDF files are rendered locally, and each page is tried for the barcode or front fields.
`compare` performs local Tesseract OCR on the front image, decodes the back
barcode, compares the fields it can read, and prints JSON with OCR confidence
and data-format warnings. Statuses are `match`, `mismatch`, `partial_match`,
`low_confidence`, and `unavailable`; OCR confidence below 40 is marked for
review. If one photo contains both sides, pass the same path for `--front` and
`--back`. OCR runs locally; images are not uploaded. A field marked unavailable
needs manual review.
For wide side-by-side scans, front OCR evaluates each half separately and can
make a focused read around a detected DOB label. Sex, height, and weight values
are normalized when compared (for example, `2` and `F`, or `064 IN` and
`5'-04"`).

The comparison reader recognizes one older, non-standard barcode header to
recover fields for comparison. It does not change `parse_payload`'s strict
standard checks. OCR and field matches are advisory; they do not establish
that an ID is genuine.
