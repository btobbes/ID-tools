"""Grade the document checks against the IDV benchmark rubric.

The benchmark images live in a shared Drive folder, not in this repository
(they are specimen cards and passports with no reuse terms). Download them,
split every two-sided picture into ``<name>_front.jpg`` and ``<name>_back.jpg``
(single-page passports stay as ``<name>.jpg``), and run:

    python examples/idv_benchmark.py /path/to/benchmark_images --protocol as_of_issue

Rubric (the "Test procedure" document in the benchmark folder):

- Approved: a normal ID with no tampering (SPECIMEN or SAMPLE text is ignored)
- Unable to verify: part of the ID cannot be read (an AI-drawn barcode)
- Suspicious: details indicate tampering (a name edited away from the barcode,
  a birth date edited away from the MRZ, a swapped portrait)

The service decision maps onto it directly: approved -> Approved,
needs_review -> Unable to verify, declined -> Suspicious.

``--protocol as_of_issue`` scores the samples that are already past their
printed expiry as of 30 days after their printed issue date, the same
convention as ``evaluate_examples.py``: otherwise expiry declines every old
specimen and hides what the other checks did. ``--protocol today`` scores
everything as of today.

Output never includes field values, only sample names, outcomes and check ids.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Expected outcome per sample, from the benchmark inventory sheet and file names.
EXPECTED = {
    "OH_correct_3": "Approved", "OH_correct_4": "Approved", "VA_correct_1": "Approved",
    "NY_correct": "Approved", "NC_correct": "Approved",
    # Filed under "barcode illegible because AI" in the inventory, although the
    # file is named "Florida (correct)".
    "FL_correct": "Unable to verify",
    "OH_name_change_1": "Suspicious", "VA_name_change_barcode": "Suspicious",
    "OH_wrong_bar_2": "Unable to verify", "TX_bad_bar": "Unable to verify",
    "TX_bad_barcode": "Unable to verify",
    "WV_bad_picture": "Suspicious",
    "USA": "Approved", "Canada": "Approved", "UK": "Approved", "Australia": "Approved",
    "Greece_card": "Approved", "Norway": "Approved", "Bulgaria": "Approved",
    "Korea_passport": "Approved", "Japan_a": "Approved", "Japan_b": "Approved",
    "Korea_DL": "Approved",
    "France_wrong_birthday": "Suspicious", "Mali_wrong_photo_bday": "Suspicious",
    "UK_swapped_photo": "Suspicious",
}
# Printed issue date + 30 days, for the samples already past their printed expiry.
AS_OF = {
    "OH_correct_3": "2018-08-01", "OH_correct_4": "2018-08-01", "OH_name_change_1": "2018-08-01",
    "TX_bad_bar": "2020-01-09", "TX_bad_barcode": "2017-04-05", "UK": "2015-10-28",
    "Japan_a": "2013-10-02", "Korea_DL": "2025-03-05",
}
OUTCOME = {"approved": "Approved", "needs_review": "Unable to verify", "declined": "Suspicious"}


def _files(folder: Path, name: str) -> tuple[str, str]:
    front, back = folder / f"{name}_front.jpg", folder / f"{name}_back.jpg"
    if front.exists():
        return str(front), str(back)
    single = folder / f"{name}.jpg"
    return str(single), str(single)


def _grade(job: tuple[str, str, str]) -> tuple[str, dict]:
    from examples.evaluate_examples import document_checks

    name, folder, protocol = job
    front, back = _files(Path(folder), name)
    today = AS_OF.get(name) if protocol == "as_of_issue" else None
    row = document_checks((name, front, back, today))
    outcome = OUTCOME[row["decision"]]
    return name, {"expected": EXPECTED[name], "outcome": outcome,
                  "correct": outcome == EXPECTED[name], "reasons": row["reasons"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("images", type=Path)
    parser.add_argument("--protocol", choices=("as_of_issue", "today"), default="as_of_issue")
    parser.add_argument("--json", type=Path, help="write per-sample results here")
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    os.environ.setdefault("IDV_OCR_THREADS", "1")
    jobs = [(name, str(args.images), args.protocol) for name in sorted(EXPECTED)]
    with ProcessPoolExecutor(args.workers) as pool:
        rows = dict(pool.map(_grade, jobs))
    for name, row in rows.items():
        mark = "OK" if row["correct"] else "XX"
        print(f"{mark} {name:24s} expected={row['expected']:17s} got={row['outcome']:17s} "
              f"{row['reasons']}")
    correct = sum(row["correct"] for row in rows.values())
    print(f"\nscore {correct}/{len(rows)} = {100 * correct / len(rows):.1f}%")
    if args.json:
        args.json.write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
