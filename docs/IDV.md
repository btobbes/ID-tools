# IDV: identity verification MVP for U.S. driver licenses and ID cards

`idv/` is a working ID-verification service built on the `aamva_pdf417`
library in this repo. It has the four parts a commercial IDV API has: a hosted
capture flow that customers embed in an iframe, a server-side verification
pipeline, a signed result delivered to the customer's backend, and an admin
portal where a person reviews what the machine could not settle.

## Run it

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
brew install tesseract            # or: sudo apt-get install tesseract-ocr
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
| barcode | `barcode_read` | Decodes the PDF417 on the back | review |
| barcode | `barcode_issuer` | Looks up the IIN on AAMVA's issuer list | review |
| barcode | `mrz_read` | Reads a TD1/TD2/TD3 machine readable zone and verifies its check digits. Only enhanced licenses carry one | review |
| aamva | `aamva_structure` | Header, separators, subfile designators, version | review on fail |
| aamva | `aamva_elements` | Mandatory elements for the encoded AAMVA version, and each element's format | review on fail |
| aamva | `aamva_logic` | Date order, under-18/19/21 dates against the date of birth, country and jurisdiction consistency | review on fail |
| consistency | `front_barcode_match` | Compares what is printed on the front with what is encoded on the back | decline on two independent disagreements, review on one |
| consistency | `mrz_barcode_match` | MRZ against barcode | decline |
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

Two readers run on the front. The first is the labelled-field OCR from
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
| California, 50 cards | 45 / 5 / 0 | 0 / 3 / 47 |
| Arizona, 60 cards | 59 / 1 / 0 | 0 / 38 / 22 |
| Arizona, 60 other cards (held out) | 57 / 3 / 0 | 0 / 41 / 19 |
| South Dakota, 40 cards (held out) | 0 / 39 / 1 | 0 / 28 / 12 |

The rules were shaped by failures on the first two sets, so only the two
held-out rows say anything about unseen cards. Before this round of fixes
the same held-out sets gave 39 / 20 / 1 genuine on Arizona and 0 / 31 / 9 on
South Dakota. No text-replaced front was approved in any set, before or
after.

Read the South Dakota row plainly: on a layout Tesseract reads badly, every
genuine card goes to a human. The name was unreadable on 37 of 40 fronts.
The check is safe there and not useful for straight-through approval.

Arizona prints seven replaced fields in a different font that the OCR mostly
fails to read, so most altered fronts land in review as "could not confirm"
and not in decline. That is deliberate (see "Front against barcode").

The other IDNet tamper types, on the 60 held-out Arizona cards: a swapped or
morphed portrait leaves the text intact, so the document checks approve it
(57 and 53 of 60) and only the selfie match can catch it; one field redrawn
with the same value is approved 39 of 41 times, correctly as far as the data
goes; one field pasted in from another card is approved 37 of 48 times,
because the pasted field is often one the comparison does not read.

Generated back photos decode at 100% for the clean, mild and moderate
captures and 0% for the hard one (heavy blur and glare) in every set, with
no wrong reads.

### State specimen cards

Eleven specimen cards with fronts from DMV barcode calibration sheets
(Nebraska 2021 and 2026, Florida, Georgia 2012 and a 2019 brochure, Virginia
x6), AAMVA versions 06 to 11, plus South Carolina's version 01 barcode with
no front. Six are consistent front to back: four approved, two in review
(one unreadable name on a small image, one specimen licence number that is
not a Nebraska shape), none declined. Before this round two of the six were
declined on junk OCR reads. Two sheets pair a front with another person's
barcode (Virginia's commercial licence, Georgia's brochure): both declined.
Three carry small differences (a misspelt city, a different expiry year, a
different ZIP+4): one declined, one in review, one approved (ZIP+4 only).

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
- **Front OCR is Tesseract, and it decides how much goes to review.** On
  layouts it reads well, 90% or more of genuine cards pass the front check.
  On South Dakota's it read no card well enough. Nothing has been tested on
  a real phone photo of a real card. A stronger OCR engine is the single
  change most likely to cut review volume.
- **Single-field edits mostly pass.** Changing one field the comparison does
  not read (class, restrictions, a descriptor) is not caught.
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

## Layout

- `idv/app.py`: HTTP API (server, capture and admin) and page routes
- `idv/pipeline.py`: the checks and the decision
- `idv/aamva_rules.py`: AAMVA standard validation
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
