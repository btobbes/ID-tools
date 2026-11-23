# ID-tools

ID-tools is a small Python project for working with the data encoded in
AAMVA driver license and identification card PDF417 barcodes. It can encode a
payload as an image, decode an image back to text, parse or build an AAMVA
payload, and report on its header, subfiles, elements, and warnings.

This project works with barcode payloads and images; it is not a card scanner
or an identity-verification system. In particular, a successful encode/decode
round trip only means that the image contains the same payload text. It does
not establish that a physical card is genuine. The project does not create or
verify jurisdiction signatures. Image placement is for synthetic
demonstrations only; do not use it to alter real identity documents.

## What is implemented

| Capability | Status |
| --- | --- |
| Generate PDF417 PNGs from text | Implemented |
| Decode the first PDF417 symbol in an image | Implemented |
| Compare decoded text with an expected payload | Implemented |
| Parse AAMVA headers, subfiles, and data elements | Implemented |
| Build a one-subfile AAMVA payload | Implemented |
| Parse AAMVA XML DL subfiles | Implemented as a separate helper |
| Decode or crop a known barcode region in a larger image | Implemented with an explicit crop box |
| Try fallback and tiled decoding on a larger image | Best effort |
| Extract a user-selected crop from an image | Implemented with an explicit crop box |
| Automatically find and save a barcode crop | Not implemented |
| Place a barcode onto a synthetic/demo image | Implemented |
| Compare front-side OCR fields with the decoded barcode | Implemented (local Tesseract OCR, advisory) |
| Read PDF input for `decode` and `compare` | Implemented (pages rendered locally) |

`read_barcode_data` is implemented: it decodes an image and parses the result
as an AAMVA record. Reading and extraction can process an explicitly selected
region. The decoder tries fallback readers and overlapping image regions if
the first reader finds nothing, but this is best-effort and does not guarantee
that a card photograph can be decoded. Image placement is restricted to
synthetic/demo images.

## Requirements and setup

The project was tested with Python 3.12. From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

The pinned decoder dependencies include OpenCV and can make installation
relatively large. On headless Linux systems, importing OpenCV may fail if the
system library `libGL.so.1` is missing. No editable install is required; run
the module and tests from the repository root.

Front-side OCR (the `compare` command) also needs the Tesseract executable. On
Debian or Ubuntu, install it with:

```bash
sudo apt-get install tesseract-ocr
```

## Quick start

```bash
# Run the tests
pytest

# Encode the built-in sample, decode it, and compare the exact text
python -m aamva_pdf417 roundtrip

# Generate a PNG from the built-in sample
python -m aamva_pdf417 generate --sample --output sample.png

# Decode a barcode image (prints a Python repr so control characters are visible)
python -m aamva_pdf417 decode sample.png

# Decode a photo of the back of a card, or each page of a PDF
python -m aamva_pdf417 decode card-back.jpg
python -m aamva_pdf417 decode document.pdf

# OCR the front locally and compare it with the decoded back (prints JSON)
python -m aamva_pdf417 compare --front card-front.jpg --back card-back.jpg
python -m aamva_pdf417 compare --front document.pdf --back document.pdf

# Inspect the built-in payload
python -m aamva_pdf417 inspect

# Generate a clearly synthetic, non-identification demo
python examples/generate_california_demo.py --output-dir generated-demo
```

Generated PNGs and the virtual environment are gitignored.

## Command-line commands

Run `python -m aamva_pdf417 --help` or append `--help` to a command for its
arguments.

- `roundtrip [--output PATH]` generates and decodes the built-in sample, then
  compares the result exactly. Without `--output`, it uses a temporary file.
  If the output path already exists, that file is replaced.
- `generate --output PATH` encodes one source: `--sample`, `--input PATH`, or
  `--text TEXT`. The source options are mutually exclusive. Input files are
  read as ISO-8859-1.
- `decode IMAGE [--crop-box LEFT TOP RIGHT BOTTOM] [--raw]` decodes the first
  PDF417 symbol. Use `--crop-box` when the symbol is inside a larger image and
  decoding the whole image does not work. Without a box the decoder tries
  fallback readers, overlapping regions, small rotations, and detected likely
  barcode regions, but is not guaranteed to find a symbol. Coordinates are
  pixels from the image's top-left; right and bottom are exclusive. `IMAGE`
  may also be a PDF; its pages are rendered locally and each page is tried.
  By default the command prints a Python representation of the text; `--raw`
  writes ISO-8859-1 bytes to standard output.
- `compare --front PATH --back PATH` runs local Tesseract OCR on the front,
  decodes the barcode on the back, compares the fields it can read, and
  prints JSON. Either path may be an image or a PDF, and the same path can be
  passed for both when one photo or document shows both sides. See
  "Comparing printed and encoded fields" below.
- `inspect [--sample | --input PATH] [--strict]` parses and prints a payload
  report. With no source option, it inspects the built-in sample. Input files
  are read as ISO-8859-1.

`inspect` prints warnings but exits successfully by default. `--strict` makes
it exit with status 1 when warnings are present. The built-in sample has known
header/designator inconsistencies and an issuer-versus-jurisdiction mismatch,
so `inspect --strict` is expected to fail for that sample.

## Python modules

- `aamva_pdf417.aamva` parses (`parse_payload`) and builds (`build_payload`)
  AAMVA payload strings, formats parsed records (`format_record`), and
  compares selected fields (`compare_elements`). Import this module when
  working with payload text only; it does not load OpenCV.
- `aamva_pdf417.barcode` generates PNGs (`generate_barcode`), decodes barcode
  images (`decode_barcode`, with an optional crop box), and verifies round
  trips (`verify_barcode`).
- `aamva_pdf417.library` provides processing-step wrappers, including
  `read_barcode_data` (accepts an optional crop box) and
  `extract_barcode_image` (requires a crop box and saves it as PNG),
  `insert_barcode_into_image` for synthetic/demo images, and `exercise_functions`
  for running the steps and collecting results.
- `aamva_pdf417.xml_parser` provides `parse_xml_payload` for AAMVA XML
  containing a DL subfile, plus `print_fields` for displaying its results.
- `aamva_pdf417.iin` contains the issuer table and
  `jurisdiction_for_iin` lookup.
- `aamva_pdf417.comparison` provides `compare_front_fields`, which compares
  OCR-read front fields with decoded barcode elements and reports format
  warnings, and `inspect_barcode_payload`, which reads a decoded payload for
  comparison (including one older, non-standard header).
- `aamva_pdf417.front_ocr` provides `read_front_details`, which runs local
  Tesseract OCR on a front-side image, and raises `OcrError` when OCR cannot
  run.
- `aamva_pdf417.document` provides `render_pdf_pages`, which renders PDF pages
  to images locally with pymupdf.

Importing `aamva_pdf417.barcode` or `aamva_pdf417.library` loads the decoder
and OpenCV. The package's `__init__` does not import these modules.

### Library processing steps

`exercise_functions(images, output_dir, payload=SAMPLE_PAYLOAD)` requires
exactly five image paths. For each path it:

1. Generates a barcode PNG from `payload`.
2. Verifies that generated PNG without regenerating it.
3. Decodes the generated PNG and parses it as an AAMVA record.
4. Tries to extract a barcode from the supplied picture. This exercise call
   has no crop box, so extraction reports a placeholder until one is supplied
   through the library function directly.
5. Tries to insert the generated barcode into the supplied picture.

The generated barcode is written as `image-<n>-barcode.png` in `output_dir`.
Each attempt is reported as successful, a placeholder, or an error; a failed
step does not prevent later steps from being attempted. Insertion only
supports synthetic/demo images; do not use it to modify real identity
documents.

## Payload and barcode behavior

Payload parsing follows the 2026 AAMVA DL/ID Card Design Standard header and
subfile layout. It preserves the input rather than repairing it. A malformed
or inconsistent designator can produce a warning; if no designator yields a
subfile, the parser attempts to recover one by scanning for a DL, ID, or
jurisdiction subfile. Invalid or missing required header fields raise
`AamvaError`.

`build_payload` creates one subfile with a 21-byte header, a 10-byte
designator, and a matching byte offset and length. Element values must be
ISO-8859-1 and cannot contain LF, RS, or CR. `parse_payload` accepts either a
string or bytes; bytes are interpreted as ISO-8859-1.

Barcode text is encoded as ISO-8859-1. The default PDF417 settings are six
columns, error-correction level 3, scale 4, ratio 3, and padding 20.
Verification compares the complete decoded text, including control
characters such as LF, RS, and CR. `verify_barcode` regenerates the image by
default; pass `regenerate=False` to check an existing image without writing
to it. Encoding and decoding failures raise `EncodeError` and `DecodeError`;
a text mismatch returns `False`.

For a barcode inside a larger picture, provide its pixel region:

```bash
python -m aamva_pdf417 decode card.png --crop-box 100 100 500 300
```

Replace the example coordinates with the barcode region in your image. The
four coordinates must define a non-empty region inside the image. The origin
is the top-left corner, and the right and bottom edges are exclusive. Without
a box the decoder tries fallback readers and overlapping image regions, but
this best-effort search is not guaranteed. In Python, `decode_barcode(path, box=(...))` and
`read_barcode_data(path, box=(...))` use the same coordinates.

To decode and then print the parsed AAMVA fields from the command line:

```bash
python -m aamva_pdf417 decode card.png --crop-box 100 100 500 300 --raw > payload.txt
python -m aamva_pdf417 inspect --input payload.txt
```

Use the same image-specific coordinates in both commands; replace the example
values with the barcode's actual bounds.

### Comparing printed and encoded fields

First make sure the front and back belong to the same ID; do not compare a
barcode result from a different image just because it was decoded earlier.
If the pairing is unclear or a crop cannot be decoded, resolve that before
reporting field mismatches.

`compare_elements(record, expected)` compares exact element values and reports
missing or duplicate elements as non-matches. Supply expected values in the
encoded form: for example, dates as `MMDDCCYY` and sex using the AAMVA code,
not the printed label. It does not OCR the card, normalize values, or
authenticate an ID.

```python
from aamva_pdf417.aamva import compare_elements
from aamva_pdf417.library import read_barcode_data

record = read_barcode_data("back.png", box=(100, 100, 500, 300))
expected = {"DAQ": "TEST123", "DBB": "01011990"}
for comparison in compare_elements(record, expected):
    actual = ", ".join(comparison.actual_values) or "(missing)"
    print(comparison.element_id, comparison.expected_value, actual, comparison.matches)
```

The crop and expected values above are examples; replace them with values for
the paired images.

`compare_elements` is the exact comparison. The `compare` command (and
`compare_front_fields` in Python) is the OCR-based one: it performs local
Tesseract OCR on the front image, decodes the back barcode, compares the
fields it can read with normalization, and prints JSON with OCR confidence and
data-format warnings. Statuses are `match`, `mismatch`, `partial_match`,
`low_confidence`, and `unavailable`; OCR confidence below 40 is marked for
review. If one photo contains both sides, pass the same path for `--front` and
`--back`. PDF files are rendered locally, and each page is tried for the
barcode or front fields. OCR runs locally; images are not uploaded. A field
marked unavailable needs manual review.

Each front field is read several times and the most frequent value is used. When
the reads disagree, the field is listed under `contested` and a difference from
the barcode is reported as `low_confidence` for review, not as `mismatch`.

Barcode values of `NONE` (or `UNAVL`) are treated as not encoded. Eye and hair
colours printed as words are compared with their ANSI D-20 codes (`BROWN` and
`BRO`). A ZIP+4 of `0000` is treated as a 5-digit ZIP. An older `DAA` name in
`LAST,FIRST,MIDDLE` form is compared in printed order, and a front name that
drops middle names is a `partial_match`. Year-first dates are not flagged for
Canadian issuers, which use `CCYYMMDD`. `tests/test_specimen_cases.py` holds
ten synthetic specimen cases covering these rules and deliberate tampering.

For wide side-by-side scans, front OCR evaluates each half separately and can
make a focused read around a detected DOB label. Sex, height, and weight values
are normalized when compared (for example, `2` and `F`, or `064 IN` and
`5'-04"`).

The comparison reader recognizes one older, non-standard barcode header to
recover fields for comparison. It does not change `parse_payload`'s strict
standard checks. OCR and field matches are advisory; they do not establish
that an ID is genuine.

## Built-in sample

`SAMPLE_PAYLOAD` is retained as a byte-exact development fixture. Its header
declares two subfile designators although only one is present; its DL
designator points beyond the end of the payload; and its IIN is New York while
its address jurisdiction is Nevada. The parser reports these conditions and
recovers the data elements by scanning. The sample is useful for demonstrating
warnings and exact barcode round trips, but it is intentionally not a clean
payload.

The issuer table is based on AAMVA's published
[Issuer Identification Numbers list](https://www.aamva.org/identity/issuer-identification-numbers-(iin)).

With no crop box, `decode` tries the primary reader, a retry with added white
padding, zxing-cpp, a 2x enlargement for small pictures, overlapping tiles of
larger pictures, small rotations (up to eight degrees), and finally crops of
detected likely AAMVA barcode regions. A result from a detected region is
accepted only if its text looks like an AAMVA payload. All of this is
best-effort: it does not rebuild bars that are no longer there, and a failed decode must not be
replaced with inferred or previously decoded data.

The demo script writes a synthetic AAMVA PDF417 barcode and a clearly labeled
California test graphic. It uses California's IIN and `DAJ=CA`, but generic
barcode settings rather than a California card layout. The output is not
valid for identification.

## Test data to investigate

[IDNet](https://arxiv.org/html/2408.01690v1) is a synthetic identity document
dataset that includes driver licenses for 10 U.S. states, with labeled fraud
variants (text field replacement, face morphing, portrait substitution, and
mixed). The files are on Zenodo under CC0, split by state, for example
[part 4](https://zenodo.org/records/13852757) (`AZ.zip`, 13.3 GB, and `WI.zip`,
35.8 GB) and [part 6](https://zenodo.org/records/13855175) (`NV.zip`, 11.1 GB,
the smallest U.S. file found).

Checked on 20 November 2026: IDNet holds fronts only. The file listings of all
10 U.S. archives (47,849 entries each) have no back or barcode files, the
annotation schema has no barcode key, and three sample images that were viewed
are fronts with no barcode. No barcode reader was run over the full set. It can
test front OCR but not the front-to-barcode comparison. The text-replacement
variants are the closest match to the tampering case that `compare` is meant
to catch. `meta/basic/<id>.json` in each archive holds the per-image field
values printed on the front, so it could supply payloads for backs generated
here. The smallest U.S. archive is `SD.zip` (4.9 GB,
[part 3](https://zenodo.org/api/records/13852734)), not `NV.zip`.

[IDSpace](https://huggingface.co/datasets/cactuslab/IDSpace) is a second
synthetic source, from the same ASU group
([code](https://github.com/asu-cactus/IDSpace)), on Hugging Face under CC BY
4.0 and not gated. Its card lists 359,240 images of identity documents for 10
European countries (ALB, AZE, EST, FIN, GRC, LVA, RUS, SRB, SVK, ESP): 179,370
template images, 179,370 simulated scans, and 500 mobile captures. Each is
either genuine or one of two fraud types, inpaint-and-rewrite and
crop-and-replace, with JSON annotations. The full data is per-country
`{LOC}_template.tar.gz` and `{LOC}_scan.tar.gz` archives plus
`Mobile_images.tar`; the repository holds about 243 GB in total. The viewer
shows only a small parquet preview (10 examples per category per country).

Limits for this project: there are no U.S. or AAMVA documents, and the card
says the generated documents have no scannable barcodes or working MRZs. So
IDSpace can test front OCR and field-tampering detection on scans and phone
photos, but not PDF417 decoding or the front-to-barcode comparison. Facts here
are from the dataset card and the Hugging Face API as read on 20 November
2026; no archive has been downloaded or inspected.

### Sources for card backs with PDF417

A search on 20 November 2026 found no public dataset of U.S. or Canadian
license backs with a decodable AAMVA PDF417, paired with fronts or not. The
full findings are in `reports/ID datasets with back barcodes.md` one level
above this repository. What exists:

Official calibration sheets are the only material with a specimen front, the
matching PDF417 from the card back, and the decoded payload printed as text.
All use fictitious holders, and each barcode was decoded with zxing-cpp from a
render of the PDF:
[Nebraska 2026](https://dmv.nebraska.gov/sites/default/files/doc/dls/2026_Barcode_Calibration.pdf)
(AAMVA version 11; footer marks it Thales limited distribution, so do not
check the file in),
[Nebraska 2021](https://dmv.nebraska.gov/sites/dmv.nebraska.gov/files/doc/dls/NE_BarcodeCalibration_2021.pdf)
(version 09),
[Virginia](https://www.dmv.virginia.gov/general/news/pdf/barcode_calibration.pdf)
(version 10, six card types; two decode only at 600 dpi),
[Florida](https://www.flhsmv.gov/pdf/newdl/fl_2dbarcodecalibration.pdf)
(version 09),
[Georgia](https://dds.georgia.gov/document/document/barcode-sheet-printed-after-october-2012pdf/download)
(version 06), and
[South Carolina](https://dc.statelibrary.sc.gov/server/api/core/bitstreams/d4856302-d1cc-401b-93d8-1d8075482401/content)
(version 01). Virginia's second sheet is printed as one person but its barcode
encodes another, which makes it a ready front-to-barcode mismatch case. That
is about a dozen cards in total. The
[AAMVA 2025 standard](https://aamva.org/getmedia/81af105d-8b1b-45e1-aa46-f1800a259ed1/AAMVADLIDCardDesignStandard2025.pdf),
Annex D.13, also prints one full sample data stream.

General PDF417 test images with expected text (mostly clean renders, some
camera shots), none of them AAMVA: the
[ZXing](https://github.com/zxing/zxing/tree/master/core/src/test/resources/blackbox)
`pdf417-1` to `pdf417-4` folders (62 images) and the
[zxing-cpp](https://github.com/zxing-cpp/zxing-cpp/tree/master/test/samples)
`pdf417-*` folders (Apache-2.0 both).

Raw AAMVA payload text per state and province, no images:
[c0shea/IdParser](https://github.com/c0shea/IdParser) (MIT, 65 files). Its
provenance is not stated and some files look like real people's data. Treat
the set as possibly real and do not copy it into this repository.

Ruled out: [sugiv/synthetic_cards](https://huggingface.co/datasets/sugiv/synthetic_cards)
has 3,888 U.S. license backs, but the barcode area is a square of random
modules that does not decode (8 backs tested), the backs cannot be paired with
fronts, and its terms prohibit fraud-detection training.
[DocXPand-25k](https://github.com/QuickSign/docxpand) has paired fronts and
backs for fictitious European designs with a Data Matrix on one back, not a
PDF417.

The practical route to a large paired set is to generate it, which
`examples/build_idnet_paired_set.py` does for California.

### Generated paired set

```bash
python examples/build_idnet_paired_set.py build --count 50 --output-dir ../idnet-paired
python examples/build_idnet_paired_set.py evaluate ../idnet-paired
```

`build` takes IDNet California cards and writes, for each one, a folder with:

- `front_genuine.png`, the IDNet genuine front.
- `front_text_replaced.png`, IDNet's `fraud1_copy_and_move` front, where the
  name, date of birth, issue date, address, and license number were replaced.
- `payload.txt`, an AAMVA payload built from the values IDNet printed on the
  genuine front (`build_payload`, IIN `636014`, AAMVA version 10 by choice).
- `back_clean.png`, a labeled synthetic back carrying that payload as a PDF417
  in the symbol format measured on one California card (13 data columns,
  error-correction level 5, row height 2 modules). The script checks that it
  decodes to the payload.
- `back_mild.jpg`, `back_moderate.jpg`, and `back_hard.jpg`, camera-like views
  of the back (skew, resize, blur, glare, noise, JPEG) made with Pillow and
  OpenCV. They are deterministic for a given `--seed`.

`manifest.json` lists every card with its elements, the printed values of each
front, the fields in which the text-replaced front differs from the barcode,
and whether each back decoded (`decoded`, `not_read`, or `wrong_text`). The
genuine front agrees with the back by construction.

The fronts are fetched as single files from the Zenodo archive with HTTP range
requests, so the 15 GB `CA.zip` is not downloaded; `--zip` reads a local copy.
`evaluate` runs front OCR and the comparison on both fronts of every card
against the clean back, prints how many fields came out as expected, and
writes `evaluation.json`. It needs the Tesseract executable.

Limits: the back is a test graphic, not a California card design, and the
payload is unsigned. Only California is supported, because it is the only
state whose symbol format has been measured here. IDNet's values are not
always plausible (heights over seven feet occur); they are encoded as printed.
The capture views are simulations, not photographs.
