# The aamva_pdf417 library

This is the detailed reference for the `aamva_pdf417` package. For the
identity verification service built on top of it, see [IDV.md](IDV.md) and
[API.md](API.md).

## What the library does and does not do

`aamva_pdf417` works with the data encoded in AAMVA driver license and
identification card PDF417 barcodes. It encodes a payload as a PNG, decodes
an image or PDF back to text, parses and builds AAMVA payloads, and reports
on the header, subfiles, data elements and warnings. It can also read the
printed fields on the front of a card with local OCR and compare them with
the decoded barcode.

It is not a card scanner or an identity verification system on its own. A
successful encode and decode round trip only means the image holds the same
payload text. A clean parse or a matching field does not show that a
physical card is genuine. The library does not create or check jurisdiction
signatures. Image insertion is for synthetic demo images only. Do not use it
to alter real identity documents.

## Capabilities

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
| Compare front-side OCR fields with the decoded barcode | Implemented (local OCR with RapidOCR or Tesseract, advisory) |
| Read PDF input for `decode` and `compare` | Implemented (pages rendered locally) |

`read_barcode_data` decodes an image and parses the result as an AAMVA
record. Reading and extraction can work on an explicitly selected region.
The decoder tries fallback readers and overlapping image regions if the
first reader finds nothing. This is best effort and does not guarantee that
a card photograph can be decoded.

## Command line

Run the commands from the repository root. There is no editable install;
`python -m aamva_pdf417` works because the root is on `sys.path`.

Install the pinned packages, then the OCR engine without its dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install --no-deps -r requirements-ocr.txt
```

`requirements-ocr.txt` installs `rapidocr` with `--no-deps` because it
declares `opencv-python-headless`, which would overwrite the pinned
`opencv-python` that the barcode and face code use. Its other dependencies
are pinned in `requirements.txt`. The PP-OCR models ship inside the wheel.

The Tesseract executable is only needed for the Tesseract fallback engine
and for MRZ reading in `idv/mrz.py`. On Debian or Ubuntu:
`sudo apt-get install tesseract-ocr`. On headless Linux, importing OpenCV can
fail if the system library `libGL.so.1` is missing.

`python -m aamva_pdf417 --help` lists the subcommands. Append `--help` to a
subcommand for its arguments.

### roundtrip

```bash
python -m aamva_pdf417 roundtrip [--output PATH]
```

Generates a PNG from the built-in sample, decodes it, and compares the text
exactly. Without `--output` it uses a temporary file. If the output path
already exists, that file is replaced. Exits 1 if the text does not match.

### generate

```bash
python -m aamva_pdf417 generate --output PATH (--sample | --input PATH | --text TEXT)
```

Encodes one source to a PNG and prints the output path. The three source
options are mutually exclusive and one is required. Input files are read as
ISO-8859-1.

### decode

```bash
python -m aamva_pdf417 decode IMAGE [--crop-box LEFT TOP RIGHT BOTTOM] [--raw]
```

Decodes the first PDF417 symbol. `IMAGE` may be a PDF; its pages are
rendered locally and tried in order. Use `--crop-box` when the symbol is
inside a larger image and decoding the whole image fails. Coordinates are
pixels from the image's top-left corner; right and bottom are exclusive. By
default the command prints a Python repr of the text so control characters
stay visible. `--raw` writes ISO-8859-1 bytes to standard output.

### compare

```bash
python -m aamva_pdf417 compare --front PATH --back PATH
```

Runs local OCR on the front, decodes the barcode on the back, compares the
fields it can read, and prints JSON. Either path may be an image or a PDF.
Pass the same path for both when one photo or document shows both sides.
The back is decoded without a crop box. See
[Comparing printed and encoded fields](#comparing-printed-and-encoded-fields).

### inspect

```bash
python -m aamva_pdf417 inspect [--sample | --input PATH] [--strict]
```

Parses a payload and prints the header, warnings and elements. With no
source option it inspects the built-in sample. Passing both `--sample` and
`--input` is an error. Input files are read as ISO-8859-1.

`inspect` prints warnings but exits 0 by default. `--strict` makes it exit 1
when there are warnings. The built-in sample always warns, so
`inspect --strict` fails on it by design.

### Common errors

Every subcommand prints the message and exits 1 on an encode, decode,
payload, OCR or file error.

## Python modules

`aamva_pdf417.aamva` parses (`parse_payload`) and builds (`build_payload`)
AAMVA payload strings, formats parsed records (`format_record`), and
compares selected fields exactly (`compare_elements`). Import it when you
only need payload text; it does not load OpenCV.

`aamva_pdf417.barcode` generates PNGs (`generate_barcode`), decodes images,
photos and PDFs (`decode_barcode`, with an optional crop box), and checks
round trips (`verify_barcode`). It raises `EncodeError` and `DecodeError`.

`aamva_pdf417.library` holds the processing steps:
`create_barcode_from_text`, `verify_barcode_image`, `read_barcode_data`
(optional crop box), `extract_barcode_image` (requires a crop box and saves
it as PNG), `insert_barcode_into_image` (synthetic/demo images only), and
`exercise_functions`, which runs all five steps and collects the results.

`aamva_pdf417.xml_parser` provides `parse_xml_payload` for AAMVA XML that
contains a DL subfile. It returns two dicts: required fields keyed by a
readable name, and the remaining fields. `print_fields` prints them.
`aamva_pdf417.sample_xml_data` holds a small `SAMPLE_XML` for trying it.

`aamva_pdf417.iin` holds the issuer table (`ISSUERS`) and the
`jurisdiction_for_iin` lookup.

`aamva_pdf417.comparison` provides `compare_front_fields`, which compares
OCR-read front fields with decoded barcode elements and reports format
warnings, and `inspect_barcode_payload`, which reads a decoded payload for
comparison, including one older, non-standard header.

`aamva_pdf417.front_ocr` provides `read_front_details(path, *, engine=None)`,
which reads front-side fields locally and returns a `FrontOcrResult`
(`fields`, `confidences`, `raw_text`, `warnings`, `contested`). It raises
`OcrError` when OCR cannot run. The field extraction is the same whichever
engine read the picture.

`aamva_pdf417.ocr_engine` selects the OCR engine. RapidOCR runs the PP-OCR
detection and recognition models through ONNX Runtime. The models are inside
the `rapidocr` wheel, so nothing is downloaded at run time and no image
leaves the machine. Tesseract is the fallback. The choice comes from the
`engine` argument, else the `IDV_OCR_ENGINE` environment variable
(`rapidocr`, `tesseract` or `auto`), else `auto`. `auto` uses RapidOCR when
the `rapidocr` package is installed, else Tesseract. Asking for `rapidocr`
when it is not installed raises an error. `IDV_OCR_THREADS` caps the ONNX
Runtime threads, which matters when several worker processes run at once.
The module turns RapidOCR's text boxes into the same word table that
Tesseract's `image_to_data` returns.

`aamva_pdf417.document` provides `render_pdf_pages`, which renders PDF pages
to PNGs locally with pymupdf.

`aamva_pdf417.sample_data` holds `SAMPLE_PAYLOAD`. See
[The built-in sample](#the-built-in-sample).

Importing `aamva_pdf417.barcode` or `aamva_pdf417.library` loads the decoder
and OpenCV. The package's `__init__` does not import these modules.

## Library processing steps

`exercise_functions(images, output_dir, *, payload=SAMPLE_PAYLOAD)` requires
exactly five image paths. For each path it:

1. Generates a barcode PNG from `payload`.
2. Verifies that generated PNG without regenerating it.
3. Decodes the generated PNG and parses it as an AAMVA record.
4. Tries to extract a barcode from the supplied picture. The exercise passes
   no crop box, so this step reports a placeholder. Call
   `extract_barcode_image` directly with a box to get a crop.
5. Tries to insert the generated barcode into the supplied picture.

The generated barcode is written as `image-<n>-barcode.png` in `output_dir`.
Each attempt is reported as `ok`, `placeholder` or `error`. A failed step
does not stop later steps. Insertion only supports synthetic/demo images.

`insert_barcode_into_image(base, barcode, output, *, box=None)` centres the
barcode at its own size when no box is given. With a box it resizes the
barcode to fill `(left, top, right, bottom)`. The covered area is replaced
opaquely.

## Payload and barcode behaviour

Payload parsing follows the header and subfile layout of the 2026 AAMVA
DL/ID Card Design Standard. It keeps the input as it is and does not repair
it. A malformed or inconsistent designator produces a warning. If no
designator yields a subfile, the parser scans for a DL, ID or jurisdiction
subfile and warns that it did. A missing or invalid header raises
`AamvaError`.

`build_payload` creates one subfile with a 21-byte header, a 10-byte
designator, and a matching offset (31) and length. Element values must be
ISO-8859-1 and cannot contain LF, RS or CR. `parse_payload` accepts a string
or bytes; bytes are read as ISO-8859-1.

Barcode text is encoded as ISO-8859-1. The default PDF417 settings are six
columns, error-correction level 3, scale 4, ratio 3 and padding 20. These
are generic defaults, not a card layout. Verification compares the complete
decoded text, including LF, RS and CR. `verify_barcode` deletes and
regenerates the image by default; pass `regenerate=False` to check an
existing image without writing to it. Encode and decode failures raise
`EncodeError` and `DecodeError`. A text mismatch returns `False`.

With no crop box, `decode_barcode` turns the picture upright from its EXIF
orientation and then tries, in order: `pdf417decoder`, the same reader after
adding a white quiet zone, zxing-cpp, a 2x enlargement for small pictures,
overlapping tiles of larger pictures, small rotations of up to eight degrees
at a few scales, and finally crops of detected likely AAMVA barcode regions.
A result from a detected region is accepted only if its text looks like an
AAMVA payload. A zxing-cpp read is kept only when a second, slightly rotated
or resized view decodes to the same bytes. For a PDF, each rendered page is
tried in order.

All of this is best effort. It does not rebuild bars that are no longer
there. A failed decode must not be replaced with inferred or previously
decoded data.

## Decoding a barcode inside a larger picture

Give the barcode's pixel region:

```bash
python -m aamva_pdf417 decode card.png --crop-box 100 100 500 300
```

Replace the example coordinates with the barcode region in your image. The
four coordinates must define a non-empty region inside the image. The origin
is the top-left corner, and the right and bottom edges are exclusive. With a
box, the fallback readers run on the crop only and the region detection step
is skipped. For a PDF, the box applies to each rendered page. In Python,
`decode_barcode(path, box=(...))`, `read_barcode_data(path, box=(...))` and
`extract_barcode_image(path, output, box=(...))` use the same coordinates.

To decode and then print the parsed AAMVA fields from the command line:

```bash
python -m aamva_pdf417 decode card.png --crop-box 100 100 500 300 --raw > payload.txt
python -m aamva_pdf417 inspect --input payload.txt
```

Use the same image-specific coordinates in both places.

## Comparing printed and encoded fields

First make sure the front and back belong to the same ID. Do not compare a
barcode result from a different image just because it was decoded earlier.
If the pairing is unclear or a crop cannot be decoded, resolve that before
reporting field mismatches.

### Exact comparison

`compare_elements(record, expected)` compares exact element values. Missing
or duplicate elements count as non-matches. Supply expected values in the
encoded form: dates as `MMDDCCYY` and sex as the AAMVA code, not the printed
label. It does not run OCR, normalise values, or authenticate an ID.

```python
from aamva_pdf417.aamva import compare_elements
from aamva_pdf417.library import read_barcode_data

record = read_barcode_data("back.png", box=(100, 100, 500, 300))
expected = {"DAQ": "TEST123", "DBB": "01011990"}
for comparison in compare_elements(record, expected):
    actual = ", ".join(comparison.actual_values) or "(missing)"
    print(comparison.element_id, comparison.expected_value, actual, comparison.matches)
```

The crop and expected values above are examples.

### OCR comparison

The `compare` command, and `read_front_details` with `compare_front_fields`
in Python, is the OCR-based comparison. It reads the front locally with the
engine `ocr_engine` selects, decodes the back barcode, compares the fields it
can read after normalisation, and prints JSON. The report has `front_ocr`,
`barcode`, `comparison`, `summary`, `ocr_confidence_review_threshold`,
`warnings` and `note`. Images are not uploaded.

Statuses are `match`, `mismatch`, `partial_match`, `low_confidence` and
`unavailable`. OCR confidence below 40 (on a 0 to 100 scale) is marked
`low_confidence` for review. A field marked `unavailable` needs manual
review. When the barcode IIN maps to an issuer, an extra `issuer_state` row
compares the printed state with that issuer. PDFs are rendered locally and
each page is tried for the barcode or front fields.

Each front field is read several times: the whole picture plus a sharpened
view and a smoothed, smaller view, and with Tesseract also some fixed crops.
The value read most often wins. A date that is not a real calendar date
loses to one that is. When the reads disagree, the field is listed under
`contested`, and a difference from the barcode is reported as
`low_confidence`, never as `mismatch` or `match`.

A wide side-by-side scan (more than 2.3 times as wide as it is tall) is
split, and each half is read separately instead. If no pass finds the date
of birth, front OCR makes a focused read around a detected DOB label.

OCR also recognises common international date forms and labels, such as
dot-separated European dates, `Geburtsdatum`, `Gültig bis`,
`Fecha de nacimiento` and `Vencimiento`. These rules are advisory.

Normalisation rules:

| Case | Behaviour |
| --- | --- |
| Barcode value `NONE`, `UNAVL` or `UNAVAILABLE` | Treated as not encoded |
| Eye and hair colours printed as words | Compared with their ANSI D-20 codes (`BROWN` and `BRO`) |
| ZIP+4 ending `0000` | Treated as a 5-digit ZIP |
| Same first five ZIP digits, different +4 | `partial_match` |
| Older `DAA` name in `LAST,FIRST,MIDDLE` form | Compared in printed order |
| Front name that drops middle names | `partial_match` |
| License number missing one leading letter, or differing by up to two OCR look-alike characters such as `1` and `T` | `partial_match` |
| Year-first barcode dates | Warned for US issuers, not for Canadian issuers (which use `CCYYMMDD`) |
| Sex, height and weight | Normalised, for example `2` and `F`, or `064 IN` and `5'-04"` |

`tests/test_specimen_cases.py` holds ten synthetic specimen cases covering
these rules and deliberate tampering.

The comparison reader recognises one older, non-standard barcode header so
it can recover fields. It does not change the strict standard checks in
`parse_payload`. OCR results and field matches are advisory. They do not
show that an ID is genuine.

## The built-in sample

`SAMPLE_PAYLOAD` is kept as a byte-exact development fixture. Its header
declares two subfile designators although only one is present. Its DL
designator points past the end of the payload. Its IIN is New York while its
address jurisdiction is Nevada. The parser reports these conditions and
recovers the data elements by scanning. The sample is useful for showing
warnings and exact round trips, but it is deliberately not a clean payload.

The issuer table is based on AAMVA's published
[Issuer Identification Numbers list](https://www.aamva.org/identity/issuer-identification-numbers-(iin)).

## The demo script

```bash
python examples/generate_california_demo.py [--output-dir DIR]
```

`examples/generate_california_demo.py` writes a synthetic AAMVA PDF417
barcode and a clearly labelled California test graphic to `DIR` (default
`generated-demo`): `california_aamva_demo_barcode.png` and
`california_id_back_demo.png`. It builds an ID subfile with California's IIN
(`636014`) and `DAJ=CA`, but uses the generic barcode settings, not a
California card layout. It decodes both files to check the payload. The
output is not valid for identification. Generated PNGs are gitignored.
