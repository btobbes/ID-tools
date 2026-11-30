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

`examples/evaluate_idv.py` on the 50-card IDNet paired set (synthetic
California licenses, CC0):

| Input | Passed | Review | Declined |
| --- | --- | --- | --- |
| Genuine front with its own barcode | 32 | 13 | 0 |
| Front with replaced text | 0 | 3 | 47 |

The decline rule was tuned on these same 50 cards, so treat the numbers as an
upper bound until they are repeated on cards the rule has not seen.

SFace similarity between portraits of different cards in that set (1,225
pairs): median 0.28, 99th percentile 0.57. At OpenCV's published threshold of
0.363, 27% of these different-person pairs score as a match. The portraits are
small (about 110 px), share the same card overlay and are GAN faces, all of
which inflate similarity, so this is not the false match rate for a real
selfie against a real card. It does show that 0.363 is not a safe
auto-approve line for card portraits.

## Known limits

Read these before putting real users through it.

- **Face match is uncalibrated.** There are no genuine selfie-and-card pairs
  in the test data, so the false match and false non-match rates are unknown.
  Calibrate `IDV_FACE_MATCH_THRESHOLD` on real pairs, or swap in a stronger
  licensed model, before trusting an automatic approval.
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
- **Front OCR is Tesseract.** It is tuned on one state's synthetic layout.
  Expect more review traffic on other states until it is tested on them.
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
- `idv/face.py`: face detection, matching and the head-turn measurement
- `idv/mrz.py`: ICAO 9303 MRZ reading
- `idv/license_formats.py`: per-state document number shapes
- `idv/quality.py`: upload pre-checks
- `idv/store.py`: SQLite and image storage
- `idv/webhooks.py`: signed delivery, and `verify` for receivers to copy
- `idv/static/capture/`, `idv/static/embed.js`: the iframe app and its loader
- `idv/static/admin/`: the review portal
- `idv/static/demo/`: the sample customer page
