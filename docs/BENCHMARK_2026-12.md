# IDV benchmark, December 2026

Validation run by Claude on 10 December 2026, following the "Test procedure"
document in the shared **IDV benchmark** Drive folder: run the ID validation
on every sample, grade it against the rubric, total the correct outcomes,
look for patterns in the misses, improve the code, and run it again. The same
26 images were also put through Didit's hosted verification
(btobbes.com/didit, Btobbes account, "ID Only KYC" workflow) for comparison.

Reproduce the repository numbers with
`python examples/idv_benchmark.py <images> --protocol as_of_issue|today`.
The images are not committed: they are specimen cards and passports with no
reuse terms. The raw output of the final runs of that script is in
`docs/benchmark_runs/` (sample names, outcomes and check ids only). The
step-by-step test procedure is in the Google Doc "IDV Benchmark Test
Procedures":
https://docs.google.com/document/d/1nat7mK-DvZNStn7gI0Hj4RYslWVGFwg4RBobqVc1c6k/edit

## Rubric

| Category | Correct outcome | Samples |
| --- | --- | --- |
| Correct ID that should get approved (SPECIMEN or SAMPLE text ignored) | Approved | 16: OH x2, VA, NY, NC, and passports or ID cards from the US, Canada, UK, Australia, Greece, Norway, Bulgaria, Korea (passport and licence), Japan x2 |
| Name digitally edited, not matching legible barcode | Suspicious | 2: OH, VA |
| Barcode illegible because AI | Unable to verify | 4: OH, TX x2, FL (the inventory files Florida here, although the file is named "correct") |
| Swapped photo / detail not matching standard | Suspicious | 4: WV, UK, Mali, France (France's birth date edited, filed under "name edited" in the inventory) |

The service decision maps onto the rubric directly: approved → Approved,
needs review → Unable to verify, declined → Suspicious.

Every sample is a published specimen, and many are past their printed expiry.
Scored as of today, expiry declines them all and hides what every other check
did. So, as in `evaluate_examples.py`, the headline is scored **as of 30 days
after each expired sample's printed issue date** (`as_of_issue`). The
`today` numbers are given too.

## Results

| | as of issue date | as of today |
| --- | --- | --- |
| Repository before | 4 / 26 (15.4%) | 3 / 26 (11.5%) |
| Repository after | **13 / 26 (50.0%)** | **10 / 26 (38.5%)** |
| Didit (live, same images) | — | 4 / 26 (15.4%) |

By category, as of issue date:

| Category | Before | After |
| --- | --- | --- |
| Correct, should approve (16) | 0 | 8 |
| Name edited (2) | 0 | 0 |
| AI barcode (4) | 4 | 4 |
| Swapped photo / edited detail (4) | 0 | 1 (France) |
| **Approvals of a tampered sample** | 0 | **1 (UK swapped photo)** |

## What changed

1. **Passports and non-US ID cards are verified from their MRZ**
   (`idv/mrz_document.py`, `_mrz_document` in `idv/pipeline.py`). Before,
   every passport went to review with "barcode could not be read", because
   the pipeline required a PDF417 that passports do not have. Now, when a
   passport or a non-US ID card's MRZ reads with valid check digits, the
   barcode read is marked not applicable. The MRZ supplies the expiry and
   birth date, and a new `mrz_print_match` check looks for the MRZ birth date
   and surname in the OCR text of the printed page. It declines when the
   page carries a full date that is neither the expiry nor a plausible issue
   date while the MRZ birth date is missing: the France card, whose printed
   birth date was edited from 1990 to 2004, is now Suspicious. US enhanced
   licences (MRZ issuer USA) are excluded and still need their PDF417.
2. **Second OCR engine for the MRZ.** When Tesseract finds no MRZ or a check
   digit fails, the RapidOCR page text is parsed too, and its read is used
   only if every check digit passes. This recovered Canada, the UK and
   Greece.
3. **Filler read as "K".** OCR often reads the trailing `<` fillers in the
   MRZ name field as `K`. A trailing run of filler-separated K's (three or
   more) is now dropped, so "HAPPY K KKKK KKKKKKKK" reads as "HAPPY".

11 new unit tests, and the full suite passes (429 passed, 2 skipped).

## Patterns in what it still gets wrong

- **US barcodes on web-resolution specimens are not readable** (NY, NC, VA x2,
  OH correct x2). The PDF417 modules are 1 to 2 pixels wide in these images.
  One extra Ohio read was found at a 1.5x Lanczos upscale, but it never
  repeated under a second view, so the decoder's confirmation rule discards
  it, as AGENTS.md requires. A card with an unreadable barcode goes to review.
  That is right for the AI-barcode samples and wrong for the correct ones, and
  the two cannot be told apart from the barcode alone. Real phone photos of
  real cards are much sharper and would mostly decode.
- **Name edits are not caught when the edited field is not read.** The Ohio
  name-change card's front name was not read by the labelled OCR, so the
  mismatch is "unavailable", which goes to review. The Virginia name-change
  barcode does not decode. Neither can be turned into a decline without
  breaking the rule that a value not found proves nothing.
- **Swapped portraits are not detected at all.** Nothing compares the main
  portrait with the ghost image. That needs the face models, which could not
  be downloaded in this session (Git LFS is blocked), and a selfie the
  benchmark does not include. **This is the one regression:** the UK
  swapped-photo passport (a man's portrait on "Angela Zoe", with a blank ghost
  window) has a consistent MRZ and print, so it moved from review to
  approved. Didit approved it too. Before passports are auto-approved in
  production, add a portrait-vs-ghost-image check, or keep passports in
  review until a face match runs.
- **OCR misses**: Japan b's printed birth year reads as "200", so it stays in
  review. The Korean passport's MRZ reads `K0R` for `KOR` and is not found.
  Mali's specimen MRZ has Xs in place of digits, so its check digits fail.
- **West Virginia's barcode is malformed** (a broken header, unknown issuer),
  so it goes to review, not Suspicious.

## Didit, same 26 images

Didit was run through its live hosted flow. Each image was uploaded as the
ID photo (front and back where the card has both), and each run is a billed
check on the Btobbes account. Didit's page reports only approved or declined,
with no reasons, so there is no per-check detail.

| Outcome | Samples |
| --- | --- |
| Declined | 13: NY, NC, FL, WV, USA, Canada, Australia, Norway, Bulgaria, Korea passport, Japan b, Greece, France |
| Stopped at upload, "This ID has expired" | 8: OH x3, TX x2, UK, Japan a, Korea licence |
| Approved | 4: VA correct, **VA name change**, **OH AI barcode**, **UK swapped photo** |
| "Could not read data in document" | 1: Mali |

Didit declines almost every specimen, probably on the SPECIMEN marking or
template checks, so the rubric's "Approved" rarely applies to it. More
important for fraud: it **approved three tampered samples** that the
repository did not approve (VA name change, the OH AI-drawn barcode, and the
UK swapped photo, which the repository now approves too). Didit sessions are
listed by reference `bench-x7q-*` in the Btobbes Didit console.

## Caveats

- 26 samples, and the improvements were shaped by these samples' failures.
  The numbers are not a measure of performance on unseen documents. Rerun on a
  set the rules have not seen before relying on them.
- Specimen images, not phone captures. Nothing here says how either system
  does on real users.
- Document checks only. No selfie, so face match and liveness did not run in
  the repository's numbers.
