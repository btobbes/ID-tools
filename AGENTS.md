# Working in this repo

This file is for an agent editing ID-tools. Read it before changing code.

The project generates PDF417 images from AAMVA DL/ID payloads, decodes those images, and reads the payload header and data elements. The processing steps live in `aamva_pdf417/library.py`. Create, verify, and read are implemented. Extract and insert raise `LibraryPlaceholder`. Fill a placeholder in by replacing that raise and updating `tests/test_library.py`. Do not add unrelated ID features.

A matching round trip means the PNG still holds the same string. It says nothing about whether a physical card is genuine. The 2026 card design standard describes an ECDSA signature stored in a SIG element. There is no code here to create or check one. Leave it that way unless the task is explicitly about that signature, and even then do not invent a private key or a fake jurisdiction signature.

## Layout

- `aamva_pdf417/library.py` is the processing-step list. Create, verify, and read call into `barcode.py`. Extract and insert are placeholders. `exercise_functions` runs every step on five images.
- `aamva_pdf417/barcode.py` encodes and decodes PNGs.
- `aamva_pdf417/aamva.py` parses and builds payload strings.
- `aamva_pdf417/iin.py` maps issuer identification numbers to jurisdictions.
- `aamva_pdf417/sample_data.py` holds the byte-exact fixture from the original script.
- `aamva_pdf417/__main__.py` is the command line.
- `tests/` is pytest.
- `requirements.txt` pins the versions the tests ran against.
- `README.md` is the short human overview.

Import `aamva_pdf417.aamva` when you only need the parser. Importing `aamva_pdf417.barcode` or `aamva_pdf417.library` loads OpenCV through `pdf417decoder`. The package `__init__` does not import those modules.

## Setup and commands

Python 3.12 is the version this was tested on. From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pytest
python -m aamva_pdf417 roundtrip
python -m aamva_pdf417 inspect
python -m aamva_pdf417 generate --sample --output sample.png
python -m aamva_pdf417 decode sample.png
python -m aamva_pdf417 inspect --input payload.txt --strict
```

`python -m aamva_pdf417` works from the repo root because that directory is on `sys.path`. `pytest` adds it too, via `pyproject.toml`. There is no editable install.

`decode` prints a Python repr so control characters stay visible. `--raw` writes ISO-8859-1 bytes to stdout.

`inspect` exits 0 even when it prints warnings. `--strict` exits 1 if `warnings` is non-empty. The built-in sample always warns, so `inspect --strict` fails on that sample on purpose.

Generated PNGs and `.venv/` are gitignored.

## Library steps

These names are the library surface. Keep them stable.

`create_barcode_from_text(data, output_path) -> Path` is implemented. It calls `generate_barcode`. The keyword defaults are the test script's defaults. A barcode for a card has to pass `columns`, `security_level`, and `ratio` from the rule in the Barcode API section.

`verify_barcode_image(image_path, original_data, regenerate=True) -> bool` is implemented. It calls `verify_barcode`.

`read_barcode_data(image_path) -> AamvaRecord` is implemented. It calls `decode_barcode`, then `parse_payload`. `DecodeError` means no symbol was read. `AamvaError` means the text is not an AAMVA payload. Do not replace this with a call that returns the raw string.

`extract_barcode_image(picture_path, output_path) -> Path` is a placeholder. It will crop the PDF417 symbol out of a larger picture. It does not search the picture yet.

`insert_barcode_into_image(base_image, barcode_image, output_path, box=None) -> Path` is a placeholder. `box` is `(left, top, right, bottom)` in pixels on the base image. No placement is chosen yet.

`exercise_functions(images, output_dir, payload=SAMPLE_PAYLOAD) -> tuple[ExerciseStep, ...]` requires exactly five image paths (`EXERCISE_IMAGE_COUNT`). For each path it calls the five steps above, in the order listed in `LIBRARY_STEPS`. Create, verify, and read use `payload` and the barcode written under `output_dir`. Extract and insert receive the picture path. `LibraryPlaceholder` is caught and stored as `status="placeholder"`. Other exceptions are stored as `status="error"`. The rest of that image's steps still run. A placeholder that starts working must change `tests/test_library.py`, which currently expects extract and insert to report `placeholder`.

## Barcode API

`generate_barcode(data, output_path) -> Path` is the original `generate_asset_barcode`.

`decode_barcode(image_path) -> str`

`verify_barcode(image_path, original_data, regenerate=True) -> bool` keeps the original name.

`verify_barcode` with `regenerate=True` deletes an existing file, writes a new barcode, decodes it, and returns whether the text equals `original_data`. That is the original script. `regenerate=False` decodes the file already at that path and does not write. Encode and decode failures raise `EncodeError` or `DecodeError`. A text mismatch returns False.

Comparison is exact, including LF, RS, and CR.

Encoding is ISO-8859-1, which is the character set named in the standard. `pdf417decoder.PDF417Decoder.binary_data_to_string` defaults to that same decoding. For bytes 0 through 127, UTF-8 and ISO-8859-1 are the same, so the original script's default UTF-8 encode happened to round-trip the sample. Bytes 128 through 255 must stay single bytes. Do not switch the encoder back to UTF-8.

Defaults, from the original script: `columns=6`, `security_level=3`, `scale=4`, `ratio=3`, `padding=20`. The AAMVA standard requires error correction of at least 3 and recommends 5 when the symbol fits. These defaults are what the tests decode. They do not set the X dimension, a quiet zone in millimetres, or a print grade. If you change them, re-run `pytest`. A payload that does not fit raises `ValueError` inside pdf417gen, and `generate_barcode` turns that into `EncodeError`. pdf417gen's error text says the security level must be between 1 and 8, but its check allows 0. Keep AAMVA output at 3 or higher.

Those defaults are the original script. They are not a card layout. When generating a barcode that replaces one on a card, use that symbol's format: its data-column count, its error-correction level, and its row-height ratio. When there is no source symbol, use the settings for that jurisdiction's own ID. Do not leave a state card on 6 columns, level 3, and ratio 3. Row count is not an input. It follows from the payload, the column count, and the error-correction level, and from how the encoder compacts the bytes. `ratio` is an integer row height in modules. Scale and padding are the PNG render, not the symbol format.

The California card measured here (IIN `636014`) is 13 data columns, error-correction level 5, and a row height of about 1.9 modules, so `ratio=2`. That symbol has 34 rows. Level 5 is 64 error-correction codewords, about 14% of those 442 codewords. This is a measurement of that card, not a published California specification. Record another jurisdiction from its own symbol or from a cited specification. Do not copy the California numbers onto a different issuer.

`decode_barcode` returns the first symbol when an image contains more than one. It tries `pdf417decoder` on the opened file, then that reader again after a white quiet zone is added, then `zxing-cpp` on the picture, on a 2x nearest-neighbor enlargement when the picture is small, and on overlapping crops when the picture is large. The clean PNGs from `render_image` hit the first attempt. Call this function instead of writing another decoder.

A decoded string is the symbol text. It does not mean a physical card is genuine, and it does not mean damaged codewords were reconstructed. Level 4 has 32 error-correction codewords and can repair about 16 misread ones, or 32 whose positions are already known. Level 5 has 64. If the narrow bars are smeared, stop. A chunk can look as sharp as its neighbor and still be one module off, because the data is the bar width and a 1-module bar is only a few pixels. Do not guess the missing text.

If the text does not start with `@`, that byte is part of what the symbol returned. Do not drop it and then trust the designator offsets. `zxing-cpp` reports error correction as a percentage of the symbol's codewords, not as the level number. Level 5 on the measured California symbol is about 14%.

## Payload API

`parse_payload(data: str | bytes) -> AamvaRecord`

`build_payload(*, iin, aamva_version, jurisdiction_version, elements, subfile_type="DL") -> str`

`format_record(record) -> str`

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

It is 304 bytes. The separators are the standard ones. The header says IIN `636001`, AAMVA version `01`, jurisdiction version `00`, and 2 subfile designators. One designator is present: `DL`, offset 41, length 278. `41 + 278` is 319, past the end of the file. The element text starts at byte 31, right after that designator, and the subfile has no closing CR. `DAJ` is `NV`, which is Nevada, while the IIN is New York.

`parse_payload` returns the elements and these warnings, in this order:

1. `header declares 2 subfile designators, parsed 1`
2. `DL designator points at bytes 41:319, which is outside the 304-byte payload`
3. `no subfile fit the designators; recovered a DL subfile by scanning at byte 31`
4. `DL subfile does not end with the segment terminator`
5. `IIN 636001 is New York (NY) but DAJ is NV`

The scan runs only when no designator produced a subfile. An in-range designator is trusted even if the body looks wrong. Element ids, in order, are `DAQ`, `DCS`, `DDE`, `DAC`, `DDF`, `DAD`, `DDG`, `DCA`, `DCB`, `DCD`, `DBD`, `DBB`, `DBA`, `DBC`, `DAU`, `DAY`, `DAG`, `DAI`, `DAJ`, `DAK`, `DCF`, `DCG`, `DAW`, `DAZ`, `DCK`, `DDA`, `DDB`. The values are asserted in `tests/test_aamva.py`. Run `python -m aamva_pdf417 inspect` to see them with names.

## When you change something

Run `pytest` from the repo root before you stop. Barcode tests and `exercise_functions` call the real encoder and decoder. Parser tests do not. `tests/test_library.py` expects extract and insert to raise `LibraryPlaceholder`. Update that test in the same change that fills one of them in.

If you change a warning string, update `tests/test_aamva.py` and the list in this file together. If you change encode defaults, the barcode tests have to pass with the new values. If a library upgrade changes decoded text, pin the old version back or show the byte difference. Do not loosen an equality check to hide it.
