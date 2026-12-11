# IDV: identity verification MVP for U.S. driver licenses and ID cards

`idv/` is a working ID-verification service built on the `aamva_pdf417`
library in this repo. It has the four parts a commercial IDV API has: a hosted
capture flow that customers embed in an iframe, a server-side verification
pipeline, a signed result delivered to the customer's backend, and an admin
portal where a person reviews what the machine could not settle.

The [framework table in the README](../README.md#the-framework) lists the
eleven functions of an ID verification system, the code for each and how far
each has got. This page is the detail behind it.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install --no-deps -r requirements-ocr.txt   # the OCR engine; the file says why --no-deps
brew install tesseract            # optional: MRZ reading and the fallback OCR engine
python -m idv fetch-models        # 39 MB, OpenCV Zoo YuNet + SFace, SHA-256 pinned
python -m idv serve --port 8000
```

Then open:

- `http://localhost:8000/demo` for a fake customer signup page that embeds the flow
- `http://localhost:8000/admin` for the review portal

The first start writes an API key, an admin password and a webhook secret to
`idv_data/secrets.json`. Set `IDV_API_KEY`, `IDV_ADMIN_PASSWORD` and
`IDV_WEBHOOK_SECRET` to supply your own.

Browsers only allow camera access on HTTPS or `localhost`. To try the capture
flow on a phone, put the server behind an HTTPS tunnel and set `IDV_BASE_URL`
to that address. Without a camera the flow falls back to choosing a photo.

To fill the admin portal without a phone, run
`examples/seed_demo_sessions.py` against a running server. It needs the IDNet
paired set (see the `brendan/idnet-paired-set` branch).

## How a customer integrates

1. Their server calls `POST /v1/sessions` with the secret key and gets back a
   session id and a one-session `url`.
2. Their page loads `embed.js` and calls `IDV.open({url})`, or puts the `url`
   in an iframe with `allow="camera; microphone; fullscreen"`.
3. The user consents, photographs the front and back of the card, and takes
   two selfie frames.
4. The customer's server receives a signed `session.completed` webhook, or
   polls `GET /v1/sessions/{id}`.

The browser never learns the decision. The iframe posts progress events to the
host page, and those are UI hints only. This is the same shape Persona, Stripe
Identity, Veriff, Onfido, Sumsub and Didit use. The webhook signature
(`IDV-Signature: t=...,v1=...`, HMAC-SHA256 over `t.body`) follows Persona's
and Stripe's scheme because the signed timestamp blocks replays. The full
contract is in [API.md](API.md).

## What the pipeline checks

Every check has an id, a status (`pass`, `warn`, `fail`, `skipped`, `error`)
and an impact (`decline`, `review` or `none`). The decision is mechanical:
any failing check with impact `decline` declines, otherwise anything with
impact `review` goes to the queue, otherwise the session is approved.

| Group | Check | What it does | If it fails |
| --- | --- | --- | --- |
| capture | `capture_quality_*` | Size, sharpness and exposure of each photo, measured at upload so the user can retake | review |
| capture | `capture_source` | Flags photos chosen from files instead of taken live | review for selfies |
| barcode | `barcode_read` | Decodes the PDF417 on the back. Marked not applicable (skipped) for a passport or non-US ID card whose MRZ was read with valid check digits, since those documents carry no PDF417 | review |
| barcode | `barcode_issuer` | Looks up the IIN on AAMVA's issuer list | review |
| barcode | `mrz_read` | Reads a TD1/TD2/TD3 machine readable zone and verifies its check digits. Among US licences only enhanced ones carry one, so the search runs only when the barcode names a state that issues them (Michigan, Minnesota, New York, Vermont, Washington), the issuer is not known, or no barcode was read (a passport or foreign ID card). Tesseract reads first; when it finds nothing or a check digit fails, the RapidOCR page text is tried, and its read is used only if every check digit passes | review |
| aamva | `aamva_structure` | Header, separators, subfile designators, version | review on fail |
| aamva | `aamva_elements` | Mandatory elements for the encoded AAMVA version, and each element's format | review on fail |
| aamva | `aamva_logic` | Date order, under-18/19/21 dates against the date of birth, country and jurisdiction consistency | review on fail |
| consistency | `front_barcode_match` | Compares what is printed on the front with what is encoded on the back | decline on two independent disagreements, review on one |
| consistency | `mrz_barcode_match` | MRZ against barcode | decline |
| consistency | `mrz_print_match` | Passports and non-US ID cards only (`idv/mrz_document.py`): looks for the MRZ date of birth and surname in the OCR text of the printed page, in the date layouts passports use. Fails when the MRZ birth date is not printed and the page shows a full date that is neither the expiry nor a plausible issue date (a whole number of years before the expiry, same day or the day after). Not finding a value is a warning, not a failure | decline on fail, review on warn |
| document | `document_expiry` | Expiration date against today | decline |
| document | `age` | Age, and an optional minimum (`IDV_MINIMUM_AGE`) | decline |
| document | `document_number_format` | Number shape for the issuing state, and the name or birth-date encoding where a state uses one | review |
| document | `duplicate_document` | Same document number submitted under a different reference | review |
| face | `face_match` | Selfie against the portrait on the card | decline below the review threshold, review in between |
| liveness | `liveness` | Randomised head-turn challenge | review (or decline with `IDV_LIVENESS_FAIL_ACTION=decline`) |

### AAMVA validation

`idv/aamva_rules.py` encodes the 2020 standard (AAMVA version 10), Annex D:
the header in Table D.1, the subfile designator in Table D.2, the mandatory
elements in Table D.3 and the optional elements in Table D.4, with the
mandatory sets for versions 1 to 9 taken from those editions. Each finding
names its rule and its table. The standard defines formats and not
cross-field rules, so the date-logic rules are derived from its definitions
and say so in their `reference`.

Version 01 payloads (AAMVA DL/ID-2000) have a 19-byte header with no
jurisdiction version, and cards of that era also used the file type `AAMVA`
and a 0x1C separator. `aamva_pdf417.parse_payload` stays strict and rejects
them; the rules engine reads them itself and reports the header as
non-standard. Only the three dates that identify the holder and the
document's validity (birth, issue, expiry) fail when malformed. Issuers
truncate or zero-fill the card revision and endorsement dates often enough
that those only warn, and an all-zero optional date is read as "none".

Warnings on structure and padding do not send a session to review, because
genuine cards carry those quirks. A clean report means the barcode is well
formed. It does not mean the card is genuine: the format is public.

### Front against barcode

The front is read by RapidOCR (PP-OCR detection and recognition models run
locally through ONNX Runtime; the models are inside the `rapidocr` wheel, so
nothing is downloaded and no image leaves the machine). Tesseract is the
fallback when `rapidocr` is not installed, and `IDV_OCR_ENGINE` forces
either one. `aamva_pdf417/ocr_engine.py` makes the choice and groups
RapidOCR's text boxes into printed rows.

Two readers run on that text. The first is the labelled-field OCR from
`aamva_pdf417.front_ocr`. The second, `idv/guided.py`, takes each value from
the barcode and looks for it anywhere in the front's OCR text, tolerating
common character confusions. The second can only confirm a field the first
could not place. It never overrides a labelled mismatch, because some cards
print the date of birth twice and a forger may alter only one.

Between the two sits `idv/plausible.py`. On a layout the labelled OCR has not
seen, the text next to a label is often a scrap ("om", "End", "Name Date of
birth") or the right value with the next label stuck to it ("LASHONDA s
Eves"). A read that cannot be a value of its field counts as not read, so it
is neither a mismatch nor a block on the guided search. A read that is a
plausible different value (another real-looking name, another valid date)
stays a mismatch. Screening never produces a match.

Two or more independent mismatches decline. One mismatch goes to review,
except a lone mismatch in weight, height, eye or hair colour with every
identity field agreeing, which is recorded and ignored. A key field that
neither reader could find goes to review, never to decline: unread is not
the same as contradicted, and real phone photos leave fields unread.

### Face match and liveness

Face detection is YuNet and face matching is SFace, both from OpenCV Zoo
(MIT and Apache-2.0) and run through OpenCV's DNN module. InsightFace's
pretrained models were ruled out because their license is non-commercial.
Face features are computed in memory and never stored.

Liveness is an active challenge. The server picks left or right at random
when the session is created, the user takes one frontal frame and one with
the head turned, and the server measures how far the nose sits from the
midpoint of the eyes in each. A flat photo rotated in front of the camera
keeps the nose centred, so a held-up print fails. This does not stop a
replayed video, a deepfake, or frames injected through a virtual camera.

## What has been measured

`examples/evaluate_examples.py` runs the checks over example IDs that are
kept outside the repository (the specimen sheets carry no reuse terms, the
parser fixtures may hold real people's data, and the face benchmark is
photographs of real people). Cards are scored as of 30 days after their own
issue date, because most examples are past their printed expiry.

### Front against barcode, synthetic cards

IDNet fronts (CC0) with generated backs, built by
`examples/build_idnet_paired_set.py` on the `brendan/idnet-paired-set` branch
and adapted copies of it for other states. Counts are approved / review /
declined by the document checks alone.

| Set | Genuine front | Front with seven text fields replaced |
| --- | --- | --- |
| California, 50 cards | 50 / 0 / 0 | 0 / 0 / 50 |
| Arizona, 60 cards | 60 / 0 / 0 | 0 / 0 / 60 |
| Arizona, 60 other cards | 59 / 1 / 0 | 0 / 0 / 60 |
| South Dakota, 40 cards (held out) | 40 / 0 / 0 | 0 / 0 / 40 |

The same sets with Tesseract as the OCR engine, everything else equal:

| Set | Genuine front | Front with seven text fields replaced |
| --- | --- | --- |
| California, 50 cards | 45 / 5 / 0 | 0 / 3 / 47 |
| Arizona, 60 cards | 59 / 1 / 0 | 0 / 38 / 22 |
| Arizona, 60 other cards | 57 / 3 / 0 | 0 / 41 / 19 |
| South Dakota, 40 cards | 0 / 39 / 1 | 0 / 28 / 12 |

With Tesseract, South Dakota was the layout it could not read: the name was
unreadable on 37 of 40 fronts, so every genuine card went to a person and
most altered fronts landed in review as "could not confirm". With RapidOCR
every key field on all 40 genuine fronts matches the barcode, and every
altered front has enough readable disagreements to decline.

How far to trust these rows. The South Dakota result came from the first
run after the engine swap, before anything was adjusted, so it is a fair
reading of an unseen layout. That first run on the second Arizona set
exposed a bug in the field extraction (on a row holding two dates, the birth
date was taken from the first date on the row and not the one after its
label). It was fixed, so the Arizona and California rows are after-the-fix
numbers and not unseen-data numbers. All four sets come from one generator
with clean, level, evenly lit images. A phone photo of a real card is a
harder input and has not been tested.

No text-replaced front was approved in any set with either engine.

The other IDNet tamper types, on the 60 second-set Arizona cards and the 40
South Dakota cards:

| Tamper | Arizona | South Dakota | Why |
| --- | --- | --- | --- |
| Portrait morphed with another face | 59 / 1 / 0 | 40 / 0 / 0 | the text is untouched; only the selfie match can object, and a morph can match both people |
| Portrait replaced | 60 / 0 / 0 | 39 / 1 / 0 | the text is untouched; the selfie match is the check for this |
| Portrait replaced and text replaced | 0 / 0 / 60 | 0 / 0 / 40 | declined on the text |
| One field reprinted with the same value in another font | 40 / 1 / 0 | 25 / 0 / 0 | the data still agrees with the barcode; catching it needs a font check, which does not exist |
| One field overprinted with a shifted copy of itself | 37 / 11 / 0 | 22 / 9 / 0 | reviewed when the smeared field becomes unreadable, approved when it stays legible |

An earlier version of this page described the last two rows as a field
"pasted in from another card". That was wrong. The dataset's annotations show
the reprinted value is identical to the original in every case (102 of 102
across the three sets), and the "crop and replace" edit smears a field in
place. Neither changes what the card says, so a comparison of printed data
against encoded data has nothing to find. They are image-forensics cases.

Generated back photos decode at 100% for the clean, mild and moderate
captures and 0% for the hard one (heavy blur and glare) in every set, with
no wrong reads.

### State specimen cards

Eleven specimen cards with fronts from DMV barcode calibration sheets
(Nebraska 2021 and 2026, Florida, Georgia 2012 and a 2019 brochure, Virginia
x6), AAMVA versions 06 to 11, plus South Carolina's version 01 barcode with
no front. Six are consistent front to back: five approved, one in review (a
specimen licence number that is not a Nebraska shape), none declined. With
Tesseract it was four approved and two in review. Two sheets pair a front
with another person's barcode (Virginia's commercial licence, Georgia's
brochure): both declined. Three carry small differences: Florida's front
shows a different expiry and issue year from its barcode (declined), one
Virginia card has a misspelt city (review), one differs only in ZIP+4
(approved).

Virginia's under-21 card is portrait format with a line of text printed up
its side. That one tall text box first pulled every row beside it into a
single line and produced two false date mismatches; sideways text is now
kept in a row of its own.

### IDV benchmark: specimen passports and licences

26 specimen images from the shared IDV benchmark folder (US licences and ID
cards, passports and two European ID cards), graded against its rubric:
approved, unable to verify (review), suspicious (declined). Scored as of the
printed issue date for expired samples: 4/26 before passports were verified
from their MRZ, 13/26 after (3/26 and 10/26 as of today). Eight of the nine
correct passports and ID cards whose MRZ read cleanly are approved, and the
one edited birth date (France) is declined. One tampered passport (a swapped
portrait) is now approved, because nothing compares portraits. Full results,
the Didit comparison and the failure patterns are in
[BENCHMARK_2026-12.md](BENCHMARK_2026-12.md).

### Barcode payloads

122 distinct payloads from open-source parser test fixtures and the AAMVA
standard's own Annex D examples, versions 01 to 12. 52 parse after undoing
text-file damage (byte order marks, CR saved as LF); the other 70 are header
fragments or have lost their separators in ways a real decode never
produces. Of the 52, four have a failing rule, all in fixtures that are
missing mandatory elements or have an issue date before the birth date.
Before this round nothing with a version 01 header parsed, and five more
fixtures failed on truncated card revision dates.

### Licence numbers

100 commercial licence numbers from 30 states recorded in 2026: 98 of 99 US
numbers matched a known shape. The miss was Montana's current
three-letter format, now added.

### Face match

SFace on Labeled Faces in the Wild, all 6,000 standard pairs, with faces
found by YuNet as in the pipeline. "Card portrait" pastes one photo of the
pair over a synthetic card's portrait at card size, blurs it and
JPEG-compresses it before matching.

| Threshold | Photo to photo: wrongly rejected / wrongly matched | Card portrait to photo |
| --- | --- | --- |
| 0.25 (review line) | 0.4% / 3.1% | 0.5% / 3.2% |
| 0.30 | 0.8% / 0.8% | 1.2% / 0.9% |
| 0.363 (match line) | 1.5% / 0.07% | 2.8% / 0.10% |
| 0.40 | 2.4% / 0.03% | 4.3% / 0.03% |

So the defaults hold on this benchmark: about one different-person pair in a
thousand reaches the match line, and about 3% of same-person pairs fall into
review. Real licence portraits are harder than this proxy (laminate glare,
security print over the face, photos up to eight years old), so expect more
genuine users in review, not more false matches.

An earlier version of this page reported that 27% of different-person pairs
matched. That figure compared two synthetic card portraits with each other.
Both sit on the same card template and the template dominates the score;
against real photographs the same card portraits wrongly match 0.07% of the
time. It was never a selfie-to-card figure.

Sixteen full sessions through the HTTP API with these photographs as selfies:
all eight different-person selfies were declined on face match, all eight
same-person selfies matched (0.53 to 0.81).

## Known limits

Read these before putting real users through it.

- **Face match is checked on a benchmark, not on real licences.** The
  thresholds hold on LFW and on a pasted-portrait proxy. There are still no
  real selfie-and-licence pairs in the test data. Collect some before
  trusting the automatic approval rate.
- **A swapped portrait is not detected.** Nothing compares the main
  portrait with the ghost image. A passport whose MRZ and printed page agree
  is approved by the document checks even if its photo was replaced; only the
  selfie face match stands in the way, and only when the fraudster is not the
  person in the new photo.
- **A morphed portrait is not detected.** A 50% blend of two faces on the
  card can match both people.
- **Liveness is basic.** Commercial vendors certify presentation attack
  detection to ISO 30107-3 through iBeta. Nothing open source reaches that
  bar. The head-turn check stops printed photos and little else.
- **No screen or photocopy detection.** A photo of a genuine card displayed
  on a screen is not detected.
- **No visual template check.** Nothing compares fonts, layout, holograms or
  microprint with the issuing state's real design. A well-made fake with a
  consistent barcode passes the document checks.
- **No issuer lookup.** Nothing asks the DMV whether the license exists.
  That is AAMVA's DLDV service, which needs AAMVA approval or a reseller.
- **Front OCR has only seen clean images.** RapidOCR reads every synthetic
  and specimen card here well enough that almost nothing goes to review for
  OCR reasons. Those images are flat, sharp and evenly lit. Glare, blur,
  tilt and worn laminate on real phone photos will leave fields unread, and
  unread fields go to review. Measure the review rate on real captures
  before quoting one.
- **Edits that keep the data pass.** A field reprinted in another font, or a
  field the comparison does not read (class, restrictions, endorsements),
  is not caught. Nothing inspects fonts or pixels for tampering.
- **The live camera path has only been tested by code review and a mocked
  run.** The upload fallback was exercised in a real browser end to end. The
  camera view, quality hints and head-turn countdown need a pass on real iOS
  and Android phones.
- **One process, SQLite, local disk.** Images are stored unencrypted under
  `idv_data/`. There is one admin password and no per-reviewer accounts.
- **`pdf417decoder` licensing.** The existing barcode reader depends on a
  package derived from CPOL-licensed code. Get a legal read, or drop it and
  rely on zxing-cpp (Apache-2.0), before shipping commercially.

## Privacy and compliance defaults

- A consent screen precedes any capture. The server refuses uploads until it
  has recorded the consent with its text, version, time, IP and user agent.
  The wording follows what Illinois BIPA section 15(b) asks for. Have counsel
  review it, and publish a retention policy, before serving Illinois, Texas
  or Washington residents.
- Uploads are re-encoded on arrival, which strips EXIF data including GPS.
- Images and personal fields are deleted after `IDV_RETENTION_DAYS` (30 by
  default). The decision and audit trail are kept. `POST
  /v1/sessions/{id}/redact` does the same on demand.
- Face feature vectors are never written to disk.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `IDV_DATA_DIR` | `idv_data` | Database, images and generated secrets |
| `IDV_BASE_URL` | `http://localhost:<port>` | Public address used in session URLs |
| `IDV_API_KEY`, `IDV_ADMIN_PASSWORD`, `IDV_WEBHOOK_SECRET` | generated | Secrets |
| `IDV_WEBHOOK_URL` | none | Default webhook target |
| `IDV_FACE_MATCH_THRESHOLD` | 0.363 | At or above: match |
| `IDV_FACE_REVIEW_THRESHOLD` | 0.25 | Below: decline. Between the two: review |
| `IDV_LIVENESS_FAIL_ACTION` | `review` | Or `decline` |
| `IDV_MINIMUM_AGE` | none | Decline below this age |
| `IDV_MAX_ATTEMPTS` | 4 | Retakes per photo before it is accepted and flagged |
| `IDV_RETENTION_DAYS` | 30 | Days before images and personal data are deleted |
| `IDV_SESSION_TTL_HOURS` | 24 | Lifetime of a session link |
| `IDV_DEMO` | 1 | Set to 0 to disable `/demo` |
| `IDV_OCR_ENGINE` | `auto` | `rapidocr`, `tesseract`, or `auto` (RapidOCR when installed) |
| `IDV_MRZ_STATES` | `MI,MN,NY,VT,WA` | States whose cards are searched for an MRZ; `all` searches every card (about 3 seconds more per verification) |
| `IDV_OCR_THREADS` | all cores | ONNX Runtime threads per process for OCR; set it low when running several workers |

## Layout

- `idv/app.py`: HTTP API (server, capture and admin) and page routes
- `idv/pipeline.py`: the checks and the decision
- `idv/aamva_rules.py`: AAMVA standard validation
- `aamva_pdf417/ocr_engine.py`: OCR engine choice and the RapidOCR adapter
- `idv/guided.py`: barcode-guided reading of the front
- `idv/plausible.py`: screens out front reads that cannot be a field value
- `idv/face.py`: face detection, matching and the head-turn measurement
- `idv/mrz.py`: ICAO 9303 MRZ reading
- `idv/license_formats.py`: per-state document number shapes
- `idv/quality.py`: upload pre-checks
- `idv/store.py`: SQLite and image storage
- `idv/webhooks.py`: signed delivery, and `verify` for receivers to copy
- `idv/static/capture/`, `idv/static/embed.js`: the iframe app and its loader
- `idv/static/admin/`: the review portal
- `idv/static/demo/`: the sample customer page
- `examples/evaluate_examples.py`: runs the checks over example IDs kept outside the repo
