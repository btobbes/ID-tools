# ID-tools

ID-tools checks US driver licenses and ID cards. It has two parts that live in
one repository:

1. `aamva_pdf417/` is a Python library for the PDF417 barcode on the back of
   a card. It decodes the barcode from a photo, parses the AAMVA payload,
   reads the printed text on the front with OCR, and compares the two.
2. `idv/` is an identity-verification service built on that library. A
   customer embeds a capture flow in an iframe, the user photographs their
   card and takes a selfie, the server runs its checks, and the customer's
   backend gets an approved, declined or needs-review decision. A reviewer
   settles the needs-review cases in an admin portal.

Status: a working MVP, tested on synthetic cards, state specimen cards and a
public face benchmark. It has not been tested on real phone photos of real
cards. Read [Known limits](#known-limits) before relying on a decision.

If you are an AI agent or a new contributor, read this file first, then
[AGENTS.md](AGENTS.md) before changing code. The
[repository map](#repository-map) below lists every tracked file (the
front-end files are listed by folder).

## Where to look

| You want to | Read |
| --- | --- |
| Understand what the project is and where everything lives | this file |
| See the eleven functions of an ID verification system, the code for each and how far each has got | [The framework](#the-framework) below |
| Run the verification service, see what each check does, see the test results | [docs/IDV.md](docs/IDV.md) |
| Integrate with the service (endpoints, iframe events, result object, webhooks) | [docs/API.md](docs/API.md) |
| Use the barcode library or its command line on its own | [docs/LIBRARY.md](docs/LIBRARY.md) |
| Change the code (rules that must not be broken, fixtures, test commands) | [AGENTS.md](AGENTS.md) |

## The framework

An ID verification system has eleven jobs. This table is the frame for the
whole project: what each job has to cope with, where its code lives, and how
far this repository has got. "Built" means it runs and has tests. It does not
mean it has been proven on real users; the last column says what the evidence
is.

| # | Function | Must perform well on | Code | Where it stands |
| --- | --- | --- | --- | --- |
| 1 | Capture: an iframe that collects the card photos and selfies | Many phones and browsers, with retake prompts for bad photos | [idv/static/capture/](idv/static/capture/), [idv/static/embed.js](idv/static/embed.js), [idv/quality.py](idv/quality.py), upload endpoints in [idv/app.py](idv/app.py) | Built. The upload fallback was run end to end in a real browser. The live camera path has only had a mocked run and has not been tried on real iOS or Android phones |
| 2 | Front OCR: read the printed fields off the front | Poor images: glare, blur, tilt, worn laminate | [aamva_pdf417/front_ocr.py](aamva_pdf417/front_ocr.py), [aamva_pdf417/ocr_engine.py](aamva_pdf417/ocr_engine.py), [idv/guided.py](idv/guided.py), [idv/plausible.py](idv/plausible.py) | Built. Reads 209 of 210 clean synthetic fronts well enough to approve. Not tested on poor images at all |
| 3 | Barcode and MRZ reading: decode the PDF417 and any machine readable zone on the back | Distorted, blurred and partly hidden barcodes | [aamva_pdf417/barcode.py](aamva_pdf417/barcode.py), [idv/mrz.py](idv/mrz.py) | Built. Generated back photos decode 100% at clean, mild and moderate distortion and 0% at heavy blur and glare, with no wrong reads. MRZ reading has unit tests and no real enhanced licence to try |
| 4 | Validity checks: is the encoded data well formed for the standard and the state | Every AAMVA version and every state's formats | [idv/aamva_rules.py](idv/aamva_rules.py), [aamva_pdf417/aamva.py](aamva_pdf417/aamva.py), [aamva_pdf417/iin.py](aamva_pdf417/iin.py), [idv/license_formats.py](idv/license_formats.py), `_document` in [idv/pipeline.py](idv/pipeline.py) | Built for the barcode data: AAMVA versions 01 to 10 each have a table (11 and 12 use the version 10 table), plus licence number shapes per state, expiry and age. US only; the one international standard covered is ICAO 9303 for the MRZ. The printed layout rules of the [AAMVA card design standard](https://www.aamva.org/assets/best-practices,-guides,-standards,-manuals,-whitepapers/aamva-dl-id-card-design-standard-(2020)) are not checked (see 6) |
| 5 | Cross-checks: do the front, the barcode and the MRZ describe the same person and document | OCR slips that must not read as fraud, and edits that must | [aamva_pdf417/comparison.py](aamva_pdf417/comparison.py), [idv/mrz_document.py](idv/mrz_document.py), `_consistency`, `_mrz` and `_mrz_document` in [idv/pipeline.py](idv/pipeline.py) | Built. This is the check that catches altered cards today: all 210 synthetic fronts with replaced text were declined. For passports and non-US ID cards the MRZ is checked against the printed page; on the IDV benchmark it caught the one edited birth date and confirmed 8 of 9 correct passports whose MRZ read cleanly ([docs/BENCHMARK_2026-12.md](docs/BENCHMARK_2026-12.md)) |
| 6 | Document authenticity: is this a real card of that state's design, unaltered, and physically present | Fonts, layout, security features, reprinted fields, screens and photocopies | none | Not built. A consistent forgery, a field reprinted in another font and a photo of a card on a screen all pass |
| 7 | Face comparison: selfie against the portrait on the card | Low light, small laminated portraits, old photos | [idv/face.py](idv/face.py), `_face` in [idv/pipeline.py](idv/pipeline.py) | Built. On the Labeled Faces in the Wild benchmark, 0.07% of different-person pairs match and 1.5% of same-person pairs fall short. No low-light test and no real selfie-and-licence pairs |
| 8 | Liveness: is a live person in front of the camera | Printed photos, replayed video, deepfakes, injected camera feeds | head-turn challenge in [idv/static/capture/capture.js](idv/static/capture/capture.js), `_liveness` in [idv/pipeline.py](idv/pipeline.py), head-turn measurement in [idv/face.py](idv/face.py) | Basic. A randomised head turn stops a printed photo. It does not stop video replay, deepfakes or an injected feed, and it is not certified to ISO 30107-3 |
| 9 | Database verification: did the government issue this ID | As many states and countries as possible | none | Not built. For US licences this is AAMVA's DLDV service, which needs AAMVA approval or a reseller |
| 10 | Risk signals beyond the one document | Repeat submissions, velocity, device and network signals, watchlists | `document_key` and the `duplicate_document` check in [idv/pipeline.py](idv/pipeline.py) | Only the duplicate-document check is built |
| 11 | Decision, review and delivery: turn checks into a result, send the unsure ones to a person, tell the customer | Decisions a reviewer can trace to named checks | `decide` in [idv/pipeline.py](idv/pipeline.py), [idv/static/admin/](idv/static/admin/), [idv/app.py](idv/app.py), [idv/webhooks.py](idv/webhooks.py), [idv/store.py](idv/store.py) | Built as a single-process demo: fixed rules, an admin portal with one password, signed webhooks |

Two things cut across all eleven. Privacy and compliance (consent text,
retention and deletion, biometric data rules) is handled in
[idv/app.py](idv/app.py) and [idv/config.py](idv/config.py) with defaults
described in [docs/IDV.md](docs/IDV.md#privacy-and-compliance-defaults); it
has had no legal review. Measurement is
[examples/evaluate_examples.py](examples/evaluate_examples.py), which
produces every number quoted here.

The gaps that matter most, in order: nothing has been tested on real phone
photos of real cards (functions 1, 2, 3 and 7), and functions 6 and 9 do not
exist, so a careful forgery with a consistent barcode is approved.

## What it does

The library (`aamva_pdf417`):

- Decodes the PDF417 barcode from an image, a photo or a PDF page, with
  fallback readers for tilted, small or cropped pictures.
- Parses the AAMVA DL/ID payload (header, subfiles, data elements) and
  reports anything that departs from the standard, without repairing it.
- Builds a payload and encodes it as a PDF417 image, for tests and demos.
- Reads the printed fields on the front of a card with local OCR.
- Compares the printed fields with the encoded ones, field by field.

The service (`idv`):

- Serves a capture flow that runs in an iframe on a customer's page: consent,
  front photo, back photo, selfie, and a second selfie with the head turned.
- Validates the barcode against the AAMVA standard for the version it
  declares. Versions 01 to 10 each have their own table of mandatory
  elements; versions 11 and 12 are checked against the version 10 table.
- Checks that the front and the barcode describe the same person and
  document.
- Checks expiry, the licence number's shape for the issuing state, and
  whether the same document was submitted before under another reference.
  It computes age, and declines under a minimum age when one is configured.
- Matches the selfie to the portrait on the card and runs a head-turn
  liveness challenge.
- Decides approved, declined or needs review by fixed rules. The customer's
  server polls for the result, or receives it in a signed webhook when a
  webhook address is set.
- Gives reviewers an admin portal showing the images, every check and the
  field comparison, where they approve or decline what the rules could not
  settle.

The checks run locally. OCR, barcode decoding and face matching use models
and libraries on the machine, and no image is sent to a third party. The
result, which includes the fields read from the card, goes only to the
customer's own server (the API response and the webhook). The one download
is `python -m idv fetch-models`, which fetches two face model files and
checks their SHA-256.

## Intended use

Use it to:

- Evaluate what open-source components can and cannot do for US licence
  verification, with measured results.
- Demo an end-to-end verification flow (capture, checks, decision, review).
- Parse, validate or generate AAMVA barcode payloads in other tools.
- Compare the front and back of a card as a review aid.

Do not use it to:

- Decide that a physical card is genuine. A well-formed barcode that agrees
  with the front shows the card is internally consistent. The barcode format
  is public, so a careful forgery is consistent too.
- Verify real users in production without first testing on real card photos,
  getting legal review of the consent text and retention rules, and reading
  the limits below.
- Alter real identity documents. Barcode generation and image insertion are
  for synthetic test and demo images only.

## Quick start

Developed on Python 3.12; the tests currently run on 3.14. From the
repository root:

```bash
python3 -m venv .venv && source .venv/bin/activate
```

```bash
pip install -r requirements.txt
```

```bash
pip install --no-deps -r requirements-ocr.txt
```

```bash
pytest
```

The second install adds the OCR engine (RapidOCR). It is installed without
its dependencies on purpose; [requirements-ocr.txt](requirements-ocr.txt)
says why. Without it the code falls back to Tesseract, which reads card
fronts much less well. The `tesseract` executable is needed for that
fallback and for reading the machine readable zone on enhanced licences
(`brew install tesseract` or `sudo apt-get install tesseract-ocr`); the
other checks run without it.

Run the verification service:

```bash
python -m idv fetch-models
```

```bash
python -m idv serve --port 8000
```

Then open `http://localhost:8000/demo` (a sample customer page that embeds
the flow) and `http://localhost:8000/admin` (the review portal). The first
start writes an API key, an admin password and a webhook secret to
`idv_data/secrets.json`.

Use the library on its own:

```bash
python -m aamva_pdf417 decode card-back.jpg
```

```bash
python -m aamva_pdf417 compare --front card-front.jpg --back card-back.jpg
```

```bash
python -m aamva_pdf417 inspect --input payload.txt
```

## How a verification runs

```text
customer server                 browser (iframe)                  idv server
---------------                 ----------------                  ----------
POST /v1/sessions  ------------------------------------------->   creates session
      <------------------------- session url ------------------
page embeds the url  ------->   consent
                                front photo  ------------------>  quality pre-check
                                back photo   ------------------>  barcode pre-check
                                selfie, turned selfie  -------->  face pre-check
                                submit  ----------------------->  pipeline runs:
                                                                    decode barcode
                                                                    validate AAMVA
                                                                    OCR front, compare
                                                                    expiry, age, number
                                                                    face match, liveness
                                                                    decide
      <------------- session.completed: approved / declined / needs_review
                                                                  needs_review waits
                                                                  in the admin portal
      <------------- session.reviewed: approved / declined        reviewer decides
```

Both results reach the customer's server as signed webhooks when a webhook
address is set; otherwise the server polls `GET /v1/sessions/{id}`. A
`needs_review` result is not final: the reviewer's decision follows in
`session.reviewed`.

The browser is never told the decision. Every upload gets a quality
pre-check so the user can retake a bad photo. Each check carries an impact of
decline, review or none, and the decision follows from those mechanically:
any failed decline check declines, otherwise any review check sends the
session to a person, otherwise it is approved.

## Repository map

```text
README.md                 this file: what the project is and where things are
AGENTS.md                 rules for changing the code; read before editing
requirements.txt          pinned dependencies
requirements-ocr.txt      the OCR engine, installed with --no-deps
pyproject.toml            pytest settings (there is no installable package)
.gitignore                keeps images, models, data and the virtual environment out of git

aamva_pdf417/             the barcode library
  __init__.py             package docstring; imports nothing heavy
  aamva.py                parse and build AAMVA payloads; element names; version table
  barcode.py              encode PDF417 images; decode from images, photos and PDFs
  library.py              stable step functions (create, verify, read, extract, insert)
  comparison.py           compare front fields with barcode elements; value normalising
  front_ocr.py            read labelled fields off the front; several passes and a vote
  ocr_engine.py           picks the OCR engine (RapidOCR or Tesseract) and adapts its output
  document.py             render PDF pages to images
  iin.py                  issuer identification numbers to jurisdictions
  xml_parser.py           parse AAMVA XML DL subfiles
  sample_data.py          byte-exact sample payload used by tests (deliberately flawed)
  sample_xml_data.py      sample XML payload
  __main__.py             command line: roundtrip, generate, decode, compare, inspect

idv/                      the verification service
  __init__.py             empty package marker
  __main__.py             command line: serve, fetch-models
  app.py                  FastAPI app: server, capture and admin APIs, page routes, upload
                          pre-checks for face and barcode, redaction, retention purge
  pipeline.py             every check, and the decision rule
  aamva_rules.py          AAMVA standard validation per version, with rule references
  guided.py               looks for each barcode value anywhere in the front text
  plausible.py            discards front reads that cannot be a value of their field
  license_formats.py      licence number shapes per state
  face.py                 face detection, face match, head-turn measurement
  mrz.py                  machine readable zone reading (enhanced licences, passports, ID cards)
  mrz_document.py         passports and non-US ID cards: MRZ against the printed page
  quality.py              size, blur and exposure checks at upload; strips EXIF
  store.py                SQLite and image storage
  webhooks.py             signed webhook delivery and a verify function
  config.py               settings from environment variables
  static/capture/         the capture app served in the iframe
  static/embed.js         loader a customer page includes
  static/admin/           the review portal
  static/demo/            sample customer page
  models/                 face models, downloaded by fetch-models (not in git)

docs/
  IDV.md                  the service: running it, checks, measured results, limits, privacy
  BENCHMARK_2026-12.md    IDV benchmark run: rubric scores before and after, Didit comparison
  benchmark_runs/         raw output of examples/idv_benchmark.py for that run
  API.md                  the contract between customer server, capture app and admin portal
  LIBRARY.md              the library and its command line in detail

examples/
  evaluate_examples.py    runs the checks over example IDs and prints the tallies
  idv_benchmark.py        grades the checks against the IDV benchmark rubric
  seed_demo_sessions.py   fills a running server with sessions for the admin portal
  generate_california_demo.py   writes a clearly synthetic demo barcode and card graphic

tests/                    pytest suite
  test_aamva.py, test_barcode.py, test_library.py, test_cli.py, test_xml_parser.py
                          the library: parsing, encode and decode, steps, command line
  test_comparison.py, test_specimen_cases.py, test_ocr_engine.py
                          front OCR, the OCR engine adapter, field comparison
  test_idv_api.py, test_idv_pipeline.py, test_idv_webhooks.py
                          the service: HTTP API, checks and decisions, webhooks
  test_idv_aamva_rules.py, test_idv_guided.py, test_idv_plausible.py,
  test_license_formats.py, test_mrz.py, test_mrz_document.py
                          one file per service module
  idv_helpers.py          shared fixtures for the service tests
```

Not in git: `.venv/`, `idv_data/` (database, uploaded images, generated
secrets), `idv/models/*.onnx`, and every `*.png`.

## What has been measured

`examples/evaluate_examples.py` runs the document checks (everything except
the selfie) over example cards kept outside the repository. Each card is
judged as of 30 days after its own issue date, because most examples are
past their printed expiry. Counts are approved / review / declined.

| Example set | Genuine front | Front with seven text fields replaced |
| --- | --- | --- |
| California, 50 synthetic cards | 50 / 0 / 0 | 0 / 0 / 50 |
| Arizona, 120 synthetic cards in two sets | 119 / 1 / 0 | 0 / 0 / 120 |
| South Dakota, 40 synthetic cards | 40 / 0 / 0 | 0 / 0 / 40 |

- State specimen cards: of six that are consistent front to back, five are
  approved and one goes to review; both specimens that pair a front with
  another person's barcode are declined.
- Face match on the Labeled Faces in the Wild benchmark (6,000 pairs): at
  the match threshold, 0.07% of different-person pairs match and 1.5% of
  same-person pairs fall short.
- Tampering that leaves the printed data unchanged is approved by the
  document checks: a swapped or morphed portrait (the selfie match is the
  check for a swap), or a field reprinted in a different font.

These are clean, flat, evenly lit images from one generator. They show the
checks work as designed. They do not predict the approval rate on phone
photos of real cards.

The full numbers, the barcode payload and licence number tests, and the face
benchmark are in [docs/IDV.md](docs/IDV.md#what-has-been-measured).

## Known limits

- No real phone photo of a real card has been tested. Every card image is
  synthetic or a specimen from a DMV sheet.
- A consistent forgery passes. Nothing checks fonts, layout, holograms or
  microprint against the state's real design, and nothing asks the DMV
  whether the licence exists.
- A swapped portrait is caught only by the selfie match. A portrait morphed
  from two faces can match both people and is not detected.
- Liveness is a head-turn challenge. It stops a printed photo held up to the
  camera. It does not stop a replayed video, a deepfake or an injected
  camera feed.
- The service is one process with SQLite and local disk, one admin password,
  and images stored unencrypted. It is a demo deployment, not a production
  one.
- Two dependencies need a licence review before commercial use:
  `pdf417decoder` derives from CPOL-licensed code, and `pymupdf` is AGPL
  unless a commercial licence is bought.

The complete list is in [docs/IDV.md](docs/IDV.md#known-limits).

## Example data

No ID images are committed. The evaluation uses data that stays on the
developer's machine:

- IDNet synthetic licence fronts (CC0, from Zenodo) for California, Arizona
  and South Dakota, paired with generated barcodes.
- State DMV barcode calibration sheets with specimen cards.
- Barcode payload fixtures from open-source AAMVA parsers. Some may hold
  real people's data, which is why they are not in the repository.
- Labeled Faces in the Wild, for the face match.

The docstring at the top of `examples/evaluate_examples.py` describes the
folder layout each subcommand (`paired`, `specimens`, `payloads`, `faces`)
expects. Its output lists file names, check ids and rule ids only, never
personal field values.

## Dependencies worth knowing about

| Purpose | Package | Notes |
| --- | --- | --- |
| Barcode decode | `pdf417decoder`, `zxing-cpp` | a zxing read is accepted only when a second view agrees |
| Barcode encode | `pdf417gen` | tests and demos |
| Front OCR | `rapidocr` on `onnxruntime` | PP-OCR models inside the wheel; Tesseract is the fallback |
| Face | OpenCV Zoo YuNet and SFace | MIT and Apache-2.0; fetched by `python -m idv fetch-models`, SHA-256 pinned |
| Service | `fastapi`, `uvicorn`, SQLite | no front-end framework and no build step |
| PDF input | `pymupdf` | pages rendered locally; AGPL or commercial licence |
