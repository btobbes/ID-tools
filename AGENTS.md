# Working in this repo

This file is for an agent editing ID-tools. Read `README.md` first for what the project is and the map of every file, then this file before changing code.

The repository has two parts. `aamva_pdf417/` is a library: it generates PDF417 images from AAMVA DL/ID payloads, decodes those images, reads the payload header and data elements, reads the front of a card with OCR and compares the two. `idv/` is an identity-verification service built on it (see "The `idv/` service" at the end). The library's processing steps live in `aamva_pdf417/library.py`. Create, verify, and structured read are implemented. Extraction saves a caller-selected crop; insertion is implemented only for synthetic/demo images.

Keep the documents in step with the code. `README.md` also carries the framework table (the eleven functions of an ID verification system, the code for each, and where each stands): when a change adds a function, moves its code or produces a new measurement, update that row in the same change. `README.md` carries the repository map: when you add, move or delete a tracked file, update the map in the same change. `docs/LIBRARY.md` describes the library and its command line, `docs/IDV.md` the service and its measured results, `docs/API.md` the HTTP contract.

A matching round trip means the PNG still holds the same string. It says nothing about whether a physical card is genuine. The 2026 card design standard describes an ECDSA signature stored in a SIG element. There is no code here to create or check one. Leave it that way unless the task is explicitly about that signature, and even then do not invent a private key or a fake jurisdiction signature.

## Layout

- `aamva_pdf417/library.py` is the processing-step list. Create, verify, and read call into `barcode.py` and `aamva.py`. Extraction accepts an explicit crop box. Image insertion is only for synthetic/demo images. `exercise_functions` runs every step on five images.
- `aamva_pdf417/barcode.py` encodes PDF417 images and decodes symbols from images, photos, or PDF pages.
- `aamva_pdf417/aamva.py` parses and builds payload strings.
- `aamva_pdf417/comparison.py` compares front fields to decoded barcode elements and reports format warnings.
- `aamva_pdf417/front_ocr.py` reads labelled fields off front-side images with local OCR.
- `aamva_pdf417/ocr_engine.py` picks the OCR engine (`IDV_OCR_ENGINE`: `rapidocr`, `tesseract` or `auto`) and turns RapidOCR's text boxes into the word table the field extraction expects.
- `aamva_pdf417/document.py` renders PDF pages to images locally with pymupdf (`render_pdf_pages`).
- `aamva_pdf417/iin.py` maps issuer identification numbers to jurisdictions.
- `aamva_pdf417/sample_data.py` holds the byte-exact fixture from the original script.
- `aamva_pdf417/__main__.py` is the command line.
- `tests/` is pytest.
- `requirements.txt` pins the versions the tests ran against. `requirements-ocr.txt` holds RapidOCR, installed with `pip install --no-deps -r requirements-ocr.txt` so it cannot replace the pinned `opencv-python` with the headless build.
- `README.md` is the entry point: what the project is, intended use, and the repository map.
- `docs/` holds the detailed references (`LIBRARY.md`, `IDV.md`, `API.md`).

Import `aamva_pdf417.aamva` when you only need the parser. Importing `aamva_pdf417.barcode` or `aamva_pdf417.library` loads OpenCV through `pdf417decoder` and ZXing-C++. The package `__init__` does not import those modules.

## Setup and commands

The project was developed on Python 3.12; the tests currently run on 3.14. From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install --no-deps -r requirements-ocr.txt
pytest
python -m aamva_pdf417 roundtrip
python -m aamva_pdf417 inspect
python -m aamva_pdf417 generate --sample --output sample.png
python -m aamva_pdf417 decode sample.png
python -m aamva_pdf417 decode card.png --crop-box 100 100 500 300
python -m aamva_pdf417 compare --front front.jpg --back back.jpg
python -m aamva_pdf417 inspect --input payload.txt --strict
```

Front OCR uses RapidOCR when it is installed (PP-OCR models inside the wheel, run locally through ONNX Runtime). Without it the code falls back to Tesseract, which needs the system executable (`sudo apt-get install tesseract-ocr` on Debian or Ubuntu). MRZ reading in `idv/mrz.py` always uses Tesseract.

`python -m aamva_pdf417` works from the repo root because that directory is on `sys.path`. `pytest` adds it too, via `pyproject.toml`. There is no editable install.

`decode` prints a Python repr so control characters stay visible. `--raw` writes ISO-8859-1 bytes to stdout.

For a barcode embedded in a larger picture, use `decode --crop-box L T R B` or pass `box=(left, top, right, bottom)` to `decode_barcode` or `read_barcode_data`. Coordinates are pixels from the image's top-left; right and bottom are exclusive. The box must be non-empty and fully inside the image. `extract_barcode_image(..., box=...)` saves the same selected region as a PNG. Without a box the decoder makes best-effort fallback attempts, including overlapping regions, but is not guaranteed to find a barcode. To inspect decoded fields from the CLI, send `decode ... --raw` to a payload file and pass it to `inspect --input`.

When comparing printed and encoded fields, first establish that the front and back are from the same ID. In conversations with multiple images or earlier decode results, associate each result with its exact source; never reuse a successful decode from another image. If the pairing is ambiguous, ask which images correspond. If a crop cannot be decoded, report that rather than substituting data or inferring the barcode contents. Keep extracted values and visually expected values in separate columns, normalize printed dates/sex/height to the exact AAMVA representation, and mark fields that are not visible as unknown. Use `compare_elements(record, expected_elements)` for exact field comparisons; duplicates and missing fields are non-matches. A clean parse or matching visible data does not authenticate a card.

On headless Linux, OpenCV can fail to import when `libGL.so.1` is unavailable. Diagnose the actual import error before changing dependencies. A temporary `opencv-python-headless` install on `PYTHONPATH` worked in the current environment; keep such a workaround isolated and do not change the pinned requirements just to accommodate one runtime.

`inspect` exits 0 even when it prints warnings. `--strict` exits 1 if `warnings` is non-empty. The built-in sample always warns, so `inspect --strict` fails on that sample on purpose.

Generated PNGs and `.venv/` are gitignored.

## Library steps

These names are the library surface. Keep them stable.

`create_barcode_from_text(data, output_path) -> Path` is implemented. It calls `generate_barcode`. The keyword defaults are the test script's defaults. A barcode for a card has to pass `columns`, `security_level`, and `ratio` from the rule in the Barcode API section.

`verify_barcode_image(image_path, original_data, regenerate=True) -> bool` is implemented. It calls `verify_barcode`.

`read_barcode_data(image_path, *, box=None) -> AamvaRecord` is implemented. It calls `decode_barcode` (optionally on the selected crop), then `parse_payload`. `DecodeError` means no symbol was read. `AamvaError` means the text is not an AAMVA payload. Do not replace this with a call that returns the raw string.
Use `comparison.inspect_barcode_payload` when a comparison report needs to recover fields from its narrowly supported non-standard legacy header; do not weaken `parse_payload`.

`extract_barcode_image(picture_path, output_path, *, box=None) -> Path` saves the selected crop as PNG when `box=(left, top, right, bottom)` is supplied. Right and bottom are exclusive pixel coordinates. Omitting `box` raises `LibraryPlaceholder`; automatic localization is not implemented.

`insert_barcode_into_image(base_image, barcode_image, output_path, box=None) -> Path` is implemented for synthetic/demo images only. It centers the barcode at native size when no box is supplied, or resizes it to `(left, top, right, bottom)` on the base image. Do not use it to alter real identity documents.

`exercise_functions(images, output_dir, payload=SAMPLE_PAYLOAD) -> tuple[ExerciseStep, ...]` requires exactly five image paths (`EXERCISE_IMAGE_COUNT`). For each path it calls the five steps above, in the order listed in `LIBRARY_STEPS`. Create and verify use `payload` and write `image-<n>-barcode.png` under `output_dir`; read parses that generated barcode. Extract and insert receive the picture path. Since the exercise does not supply an extraction box, extract reports `placeholder`. Insertion is exercised only with synthetic/demo backgrounds. `LibraryPlaceholder` is caught and stored as `status="placeholder"`. Other exceptions are stored as `status="error"`. The rest of that image's steps still run.

## Comparing front and back

`python -m aamva_pdf417 compare --front front.jpg --back back.jpg` runs local
OCR on the front, decodes the PDF417 barcode on the back, and emits a
JSON field-by-field comparison with OCR confidence and format warnings. A
single photo containing both sides can be passed for both arguments. Either
argument may be a PDF; its pages are rendered locally with pymupdf and each
page is tried. Comparison statuses
are `match`, `mismatch`, `partial_match`, `low_confidence`, and `unavailable`;
confidence below 40 is flagged for review. This command (and
`comparison.compare_front_fields`) normalizes values such as sex, height, and
weight before comparing; `compare_elements` is the exact comparison and does
no OCR or normalization.

`aamva_pdf417.comparison.inspect_barcode_payload` can recover fields from a
narrowly recognized older, non-standard header for comparison, but never
rewrites or relaxes `parse_payload`. Treat OCR and matches as review aids only:
they are not an authenticity verdict. The project does not validate document
signatures or determine whether a physical card is genuine.
Front OCR reads each field several times (the whole picture, a sharpened view, and a smoothed smaller view; with Tesseract also crops) and takes the value read most often. The field extraction in `_extract_fields` is shared by both engines: a change made for one engine's output must be rerun on the paired sets with the other. A date that is not a real calendar date loses to one that is. A field whose passes disagreed is listed in `FrontOcrResult.contested`; `compare_front_fields` reports a mismatch on a contested field as `low_confidence`, never as `mismatch` and never as `match`. Do not turn a contested mismatch into a match, and do not drop the extra passes to save time.

## Barcode API

`generate_barcode(data, output_path) -> Path` is the original `generate_asset_barcode`.

`decode_barcode(image_path, *, box=None) -> str` returns the first symbol in the image or, when supplied, the selected crop. Without a box it tries the configured decoder and fallback searches in overlapping image regions; this remains best-effort.

`verify_barcode(image_path, original_data, regenerate=True) -> bool` keeps the original name.

`verify_barcode` with `regenerate=True` deletes an existing file, writes a new barcode, decodes it, and returns whether the text equals `original_data`. That is the original script. `regenerate=False` decodes the file already at that path and does not write. Encode and decode failures raise `EncodeError` or `DecodeError`. A text mismatch returns False.

Comparison is exact, including LF, RS, and CR.

Encoding is ISO-8859-1, which is the character set named in the standard. `pdf417decoder.PDF417Decoder.binary_data_to_string` defaults to that same decoding. For bytes 0 through 127, UTF-8 and ISO-8859-1 are the same, so the original script's default UTF-8 encode happened to round-trip the sample. Bytes 128 through 255 must stay single bytes. Do not switch the encoder back to UTF-8.

Defaults, from the original script: `columns=6`, `security_level=3`, `scale=4`, `ratio=3`, `padding=20`. The AAMVA standard requires error correction of at least 3 and recommends 5 when the symbol fits. These defaults are what the tests decode. They do not set the X dimension, a quiet zone in millimetres, or a print grade. If you change them, re-run `pytest`. A payload that does not fit raises `ValueError` inside pdf417gen, and `generate_barcode` turns that into `EncodeError`. pdf417gen's error text says the security level must be between 1 and 8, but its check allows 0. Keep AAMVA output at 3 or higher.

Those defaults are the original script. They are not a card layout. When generating a barcode that replaces one on a card, use that symbol's format: its data-column count, its error-correction level, and its row-height ratio. When there is no source symbol, use the settings for that jurisdiction's own ID. Do not leave a state card on 6 columns, level 3, and ratio 3. Row count is not an input. It follows from the payload, the column count, and the error-correction level, and from how the encoder compacts the bytes. `ratio` is an integer row height in modules. Scale and padding are the PNG render, not the symbol format.

The California card measured here (IIN `636014`) is 13 data columns, error-correction level 5, and a row height of about 1.9 modules, so `ratio=2`. That symbol has 34 rows. Level 5 is 64 error-correction codewords, about 14% of those 442 codewords. This is a measurement of that card, not a published California specification. Record another jurisdiction from its own symbol or from a cited specification. Do not copy the California numbers onto a different issuer.

`decode_barcode` returns the first symbol when an image contains more than one. With no crop box, it tries `pdf417decoder` on the opened file, then that reader again after a white quiet zone is added, then `zxing-cpp` on the picture, on a 2x nearest-neighbor enlargement when the picture is small, and on overlapping crops when the picture is large, then rotations of up to eight degrees, and finally crops of detected likely AAMVA barcode regions. A result from a detected region is accepted only if the text looks like an AAMVA payload. For a PDF, each rendered page is tried. A caller-supplied crop box limits the reader to that region. All of this is best-effort and does not guarantee success on blurred or obscured symbols. The clean PNGs from `render_image` hit the first attempt. Call this function instead of writing another decoder.

A `zxing-cpp` read is returned only after a second view of the same picture (rotated two degrees or resized) decodes to the same bytes. `zxing-cpp` can mark a soft or skewed symbol as valid after error correction lands on the wrong codewords, and that wrong text carries no error. A read seen only once is discarded. Do not remove this check to raise the decode rate.

A decoded string is the symbol text. It does not mean a physical card is genuine, and it does not mean damaged codewords were reconstructed. Level 4 has 32 error-correction codewords and can repair about 16 misread ones, or 32 whose positions are already known. Level 5 has 64. If the narrow bars are smeared, stop. A chunk can look as sharp as its neighbor and still be one module off, because the data is the bar width and a 1-module bar is only a few pixels. Do not guess the missing text.

If the text does not start with `@`, that byte is part of what the symbol returned. Do not drop it and then trust the designator offsets. `zxing-cpp` reports error correction as a percentage of the symbol's codewords, not as the level number. Level 5 on the measured California symbol is about 14%.

## Payload API

`parse_payload(data: str | bytes) -> AamvaRecord`

`build_payload(*, iin, aamva_version, jurisdiction_version, elements, subfile_type="DL") -> str`

`format_record(record) -> str`

`compare_elements(record, expected_elements) -> tuple[ElementComparison, ...]` compares caller-normalized expected values with the selected DL/ID element list. It uses exact string equality; it does not normalize printed values, inspect parser warnings, or determine authenticity. A field matches only when the parsed element occurs exactly once and equals the expected value.

`AamvaRecord.elements` is the DL or ID subfile, or the first subfile if neither type is present. `format_record` prints every subfile.

`parse_payload` raises `AamvaError` when the 21-byte header is missing, does not start with `@`, or does not contain the file type `ANSI ` with the trailing space. Designator problems become warnings. The parser does not rewrite the caller's string.

`build_payload` writes one subfile. The header is 21 bytes, the designator is 10, and the subfile offset is 31. Each element is the 3-letter id, the value, and LF. The subfile then ends with CR, and that CR is included in the length. Values may not contain LF, CR, or RS, and must be ISO-8859-1. This builder exists so tests can use a header that matches its body.

## Payload layout

This is Annex D of the 2026 AAMVA DL/ID Card Design Standard, sections D.12.3 and D.12.4. Offsets are zero-based. The first byte is offset 0.

The header is 21 bytes:

1. `@`
2. LF (`0x0A`), the data element separator
3. RS (`0x1E`), the record separator
4. CR (`0x0D`), the segment terminator
5. `ANSI ` (five bytes, trailing space)
6. Six-digit issuer identification number
7. Two-digit AAMVA version
8. Two-digit jurisdiction version
9. Two-digit count of subfile designators

Each designator is 10 bytes: a 2-character type, a 4-digit offset, and a 4-digit length. `DL` is a driver license subfile. `ID` is an identification card subfile. A jurisdiction subfile starts with `Z` and that jurisdiction's initial. The offset is the byte index of the subfile. The length includes the 2-character type and the trailing segment terminator.

With one subfile the offset is 31. `build_payload` writes that. A field may end with CR on its own. The builder always writes LF after each element and then CR.

US dates in these elements are `MMDDCCYY`. `DBC` is sex: `1` male, `2` female, `9` not specified. `DDE`, `DDF`, and `DDG` are truncation flags: `T`, `N`, or `U`. `DDA` is compliance type: `F` or `N`. A mandatory element with no value is the word `NONE`.

`version_name` uses the version table from that standard:

| Code | Standard |
| --- | --- |
| 00 | pre-DL/ID-2000 |
| 01 | DL/ID-2000 |
| 02 | Card Design Specification 1.0, September 2003 |
| 03 | Card Design Specification 2.0, March 2005 |
| 04 | July 2009 |
| 05 | July 2010 |
| 06 | July 2011 |
| 07 | June 2012 |
| 08 | August 2013 |
| 09 | September 2016 |
| 10 | October 2020 |
| 11 | June 2025 |
| 12 | the 2026 document |

Issuer numbers live in `iin.py`. The source is AAMVA's list at https://www.aamva.org/identity/issuer-identification-numbers-(iin) as fetched on 6 November 2026. `636001` is New York. `636049` is Nevada. Two cells on that page were wrong and are corrected in the file: Northern Mariana Islands was misspelled, and Colorado's abbreviation was printed as `GM`. This repo uses `CO`. Newfoundland stays `NF` and Hidalgo stays `HL`, because that is what the page published. The diplomatic State Department entry has an empty abbreviation. `tests/test_aamva.py` asserts there are 72 issuers. If you add one, update that count and cite the AAMVA list.

Element names in `ELEMENT_NAMES` are the ones this code prints. Add an id only with wording from the card design standard. Do not invent a name for an id you have not checked.

## The checked-in sample

`SAMPLE_PAYLOAD` is the original development string. Do not rewrap it, change its escapes, or repair the header unless the task is to replace the fixture. Tests lock the first 31 bytes, the element list, and the warning list.

It is 300 bytes. The separators are the standard ones. The header says IIN `636001`, AAMVA version `01`, jurisdiction version `00`, and 2 subfile designators. One designator is present: `DL`, offset 41, length 278. `41 + 278` is 319, past the end of the file. The element text starts at byte 31, right after that designator, and the subfile has no closing CR. `DAJ` is `NV`, which is Nevada, while the IIN is New York.

`parse_payload` returns the elements and these warnings, in this order:

1. `header declares 2 subfile designators, parsed 1`
2. `DL designator points at bytes 41:319, which is outside the 300-byte payload`
3. `no subfile fit the designators; recovered a DL subfile by scanning at byte 31`
4. `DL subfile does not end with the segment terminator`
5. `IIN 636001 is New York (NY) but DAJ is NV`

The scan runs only when no designator produced a subfile. An in-range designator is trusted even if the body looks wrong. Element ids, in order, are `DAQ`, `DCS`, `DDE`, `DAC`, `DDF`, `DAD`, `DDG`, `DCA`, `DCB`, `DCD`, `DBD`, `DBB`, `DBA`, `DBC`, `DAU`, `DAY`, `DAG`, `DAI`, `DAJ`, `DAK`, `DCF`, `DCG`, `DAW`, `DAZ`, `DCK`, `DDA`, `DDB`. The values are asserted in `tests/test_aamva.py`. Run `python -m aamva_pdf417 inspect` to see them with names.

## When you change something

Run `pytest` from the repo root before you stop. Barcode tests and `exercise_functions` call the real encoder and decoder. Parser tests do not. Structured read is implemented, extraction requires a crop box, and synthetic image insertion is implemented. Keep tests aligned with these behaviors.

If you change a warning string, update `tests/test_aamva.py` and the list in this file together. If you change encode defaults, the barcode tests have to pass with the new values. If a library upgrade changes decoded text, pin the old version back or show the byte difference. Do not loosen an equality check to hide it.

## The `idv/` service

`idv/` is a separate package: an ID-verification service (FastAPI, SQLite) that uses `aamva_pdf417` for decoding, parsing and front OCR. The rules above about `aamva_pdf417` still hold: do not weaken `parse_payload`, `decode_barcode` or the comparison statuses to make an `idv` check pass. Read `docs/IDV.md` and `docs/API.md` before changing it.

- `docs/API.md` is the contract between the backend, the capture app in `idv/static/capture/`, and the admin portal in `idv/static/admin/`. Change the contract and both sides together.
- Every check in `idv/pipeline.py` carries an `impact` of `decline`, `review` or `none`, and `decide` is mechanical. Change a decision by changing a check's impact, never by special-casing `decide`.
- `idv/guided.py` may only confirm a field. It must never turn a labelled `mismatch` into a match.
- The front-end files use no framework, no build step and no external requests, and never put API data into `innerHTML`. The data comes from OCR of images an attacker controls.
- Face features are never stored. Do not add a column or file for them.
- The model files in `idv/models/` are gitignored and pinned by SHA-256 in `idv/face.py`. Fetch them with `python -m idv fetch-models`.
- `idv/plausible.py` may only demote a doubtful read to unread or partial. It must never produce a match, and a plausible different value must stay a mismatch.
- Run `pytest` and, if the decision rules changed, `python examples/evaluate_examples.py paired <state dir>` on every paired set plus `specimens`; put the new numbers in `docs/IDV.md`. Rules shaped by a set's failures need a set they have not seen before the numbers mean anything.
- Do not claim a check proves a card genuine. The limits section of `docs/IDV.md` is part of the product description; keep it current.
