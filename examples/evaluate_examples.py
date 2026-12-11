"""Run the IDV checks over example IDs kept outside the repository.

None of the example data is committed: the specimen sheets carry no reuse
terms, the parser fixtures may hold real people's data, and the face benchmark
is photographs of real people. docs/IDV.md says where each set comes from.

    python examples/evaluate_examples.py paired    /path/to/idnet-paired/AZ
    python examples/evaluate_examples.py specimens /path/to/calibration
    python examples/evaluate_examples.py payloads  /path/to/payloads
    python examples/evaluate_examples.py faces     /path/to/lfw --cards /path/to/idnet-paired/CA

``paired`` expects one directory per card holding ``front_genuine.png``,
``front_text_replaced.png``, optional ``front_fraud*.png`` and the generated
backs (``back_clean.png``, ``back_mild.jpg`` ...). ``specimens`` expects one
directory per card holding ``front.png``, ``back.png`` and ``source.json``.
``payloads`` reads every ``*.txt`` below the directory as a raw barcode text.
``faces`` expects the LFW layout (``lfw/<name>/<name>_0001.jpg`` and
``pairs.txt``).

Output never includes personal field values, only file names, check ids and
rule ids.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import random
import shutil
import sys
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DOCUMENT_GROUPS = {"barcode", "aamva", "consistency", "document"}
_state: dict = {}
_DEFAULT_WORKERS = max(1, (os.cpu_count() or 4) * 3 // 4)


def _fresh_store():
    """A new empty store per case, so the duplicate-document check stays quiet."""
    from idv.config import load_settings
    from idv.store import Store

    root = Path(tempfile.mkdtemp(prefix="idv-eval-"))
    if "settings" not in _state:
        _state["settings"] = load_settings(root)
    return Store(root), _state["settings"], root


def _today(option: str | None, case: Path) -> date:
    """``issue`` scores a card as of 30 days after its own issue date.

    Specimen and synthetic cards are mostly past their printed expiry, and an
    expired card is declined, which would hide every other result.
    """
    if option and option != "issue":
        return date.fromisoformat(option)
    payload = case / "payload.txt"
    if option == "issue" and payload.exists():
        from idv.aamva_rules import validate_payload

        issued = validate_payload(payload.read_bytes()).fields.get("issue_date")
        if issued:
            return date.fromisoformat(issued) + timedelta(days=30)
    return date.today()


def document_checks(job: tuple[str, str, str, str | None]) -> dict:
    """Run every check that needs only the two card images.

    Returns the verdict the document checks alone would give, so a set with no
    selfies can still be scored.
    """
    label, front, back, today_iso = job
    from idv import pipeline

    store, settings, root = _fresh_store()
    today = _today(today_iso, Path(back).parent)
    session, _ = store.create_session(reference_id=None, metadata={}, redirect_url=None,
                                      webhook_url=None, ttl_hours=1)
    sid = session["id"]
    store.save_image(sid, "front", Path(front).read_bytes(), Path(front).suffix)
    store.save_image(sid, "back", Path(back).read_bytes(), Path(back).suffix)
    checks: list[dict] = []
    report = pipeline._barcode(store, sid, {}, checks, today)
    ocr = pipeline._front_ocr(store, sid, checks)
    comparison = []
    if report and report.snapshot and ocr:
        comparison = pipeline._consistency(store, sid, report, ocr, checks)
    mrz = pipeline._mrz(store, sid, report, checks)
    pipeline._mrz_document(store, sid, report, mrz, checks)
    pipeline._document(store, settings, store.get_session(sid), report, ocr, checks, today,
                       mrz=mrz)
    decision, reasons = pipeline.decide(checks)
    shutil.rmtree(root, ignore_errors=True)
    return {
        "label": label,
        "front": front,
        "decision": decision,
        "reasons": [reason["code"] for reason in reasons],
        "checks": {item["id"]: (item["status"], item["impact"]) for item in checks},
        "comparison": {row["field"]: row["status"] for row in comparison},
        "mismatched": next((item["data"].get("mismatched") for item in checks
                            if item["id"] == "front_barcode_match"), None),
        "decoded": report is not None,
    }


def _pool(workers: int) -> ProcessPoolExecutor:
    """One pool for the whole run, so each worker loads the OCR model once."""
    if "pool" not in _state:
        # A worker is one busy core. More than one ONNX thread per worker
        # costs more CPU for the same work once every core has a worker.
        os.environ.setdefault("IDV_OCR_THREADS", "1")
        _state["pool"] = ProcessPoolExecutor(max_workers=workers)
    return _state["pool"]


def _map(function, jobs: list, workers: int) -> list:
    if workers <= 1:
        return [function(job) for job in jobs]
    return list(_pool(workers).map(function, jobs))


def _run(jobs: list[tuple], workers: int) -> list[dict]:
    return _map(document_checks, jobs, workers)


def _decode_back(job: tuple[str, str]) -> str | None:
    """"ok", "wrong" or None (not read) for one back photo against its payload."""
    from aamva_pdf417.barcode import DecodeError, decode_barcode

    image, payload = job
    try:
        text = decode_barcode(image)
    except (DecodeError, FileNotFoundError):
        return None
    return "ok" if text == Path(payload).read_bytes().decode("iso-8859-1") else "wrong"


def _tally(rows: list[dict]) -> str:
    counts = Counter(row["decision"] for row in rows)
    return (f"approved={counts['approved']} review={counts['needs_review']} "
            f"declined={counts['declined']} (n={len(rows)})")


# -- paired IDNet sets ---------------------------------------------------------


def paired(args: argparse.Namespace) -> None:
    cards = sorted(path for path in args.dataset.iterdir()
                   if (path / "front_genuine.png").exists())
    if args.limit:
        cards = cards[: args.limit]
    today = args.today
    print(f"cards: {len(cards)}   (document checks only; today = {today or 'now'})")

    print("\nBack photo decode rate")
    for name in ("back_clean.png", "back_mild.jpg", "back_moderate.jpg", "back_hard.jpg"):
        results = _map(_decode_back, [(str(card / name), str(card / "payload.txt"))
                                      for card in cards], args.workers)
        print(f"  {name:18s} read {results.count('ok')}/{len(cards)}  "
              f"read wrongly {results.count('wrong')}")

    variants = sorted({path.name for card in cards for path in card.glob("front_*.*")})
    for variant in variants:
        back = "back_mild.jpg" if variant == "front_genuine.png" else "back_clean.png"
        jobs = [(card.name, str(card / variant), str(card / back), today)
                for card in cards if (card / variant).exists()]
        rows = _run(jobs, args.workers)
        print(f"\n{variant}: {_tally(rows)}")
        reasons = Counter(code for row in rows for code in row["reasons"])
        print("  reasons:", dict(reasons.most_common()))
        if variant == "front_genuine.png":
            fields = defaultdict(Counter)
            for row in rows:
                for name, status in row["comparison"].items():
                    fields[name][status] += 1
            for name, counter in fields.items():
                print(f"    {name:16s} {dict(counter)}")
            for row in rows:
                if row["decision"] != "approved":
                    print(f"    not approved: {row['label']} {row['decision']} {row['reasons']}"
                          f" mismatched={row['mismatched']}")
        else:
            for row in rows:
                if row["decision"] == "approved":
                    print(f"    approved: {row['label']}")


# -- DMV specimen sheets -------------------------------------------------------


def specimens(args: argparse.Namespace) -> None:
    cases = sorted(path for path in args.dataset.iterdir() if (path / "front.png").exists())
    jobs = [(case.name, str(case / "front.png"), str(case / "back.png"), args.today)
            for case in cases]
    rows = _run(jobs, args.workers)
    for case, row in zip(cases, rows):
        source = json.loads((case / "source.json").read_text())
        expected = source.get("expected_consistent")
        print(f"\n{case.name}  AAMVA v{source.get('aamva_version')}  "
              f"expected_consistent={expected}  ->  {row['decision']}")
        for check_id, (status, impact) in row["checks"].items():
            if status not in {"pass", "skipped"}:
                print(f"    {status:5s} {check_id} (impact {impact})")
        print("    comparison:", row["comparison"])
        if row["mismatched"]:
            print("    mismatched:", row["mismatched"])
    print(f"\nspecimens: {_tally(rows)}")


# -- raw payload fixtures ------------------------------------------------------


def repair_transport(raw: bytes) -> tuple[bytes, list[str]]:
    """Undo damage done by saving a barcode's text in a text file.

    These fixtures were pasted into editors, so many carry a UTF-8 byte order
    mark, UTF-8 encoded high bytes, or a carriage return turned into a line
    feed. None of that happens when the service decodes a barcode itself, so
    the repair lives here and not in the validator.
    """
    notes = []
    if raw.startswith(b"\xef\xbb\xbf"):
        raw, _ = raw[3:], notes.append("bom")
    try:
        text = raw.decode("utf-8")
        if any(ord(char) > 0x7F for char in text):
            raw, _ = text.encode("iso-8859-1", "replace"), notes.append("utf8")
    except UnicodeDecodeError:
        pass
    stripped = raw.lstrip(b" \t\r\n")
    if stripped != raw and stripped.startswith(b"@"):
        raw, _ = stripped, notes.append("leading-whitespace")
    if raw[:2] == b"@\n" and raw[2:3] in {b"\x1e", b"\x1c"} and raw[3:4] == b"\n":
        raw, _ = raw[:3] + b"\r" + raw[4:], notes.append("cr-became-lf")
    return raw, notes


def payloads(args: argparse.Namespace) -> None:
    from idv.aamva_rules import validate_payload

    today = date.today() if args.today == "issue" else date.fromisoformat(args.today)
    seen: set[str] = set()
    outcome = Counter()
    rules = Counter()
    unreadable = Counter()
    examples = defaultdict(list)
    for path in sorted(args.dataset.rglob("*.txt")):
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest in seen:
            continue
        seen.add(digest)
        fixed, _notes = repair_transport(raw)
        report = validate_payload(fixed, today)
        version = report.header.get("aamva_version")
        if not report.parsed:
            outcome["unreadable"] += 1
            unreadable[repr(fixed[:9])] += 1
            continue
        fails = [f for f in report.findings if f.severity == "fail"]
        outcome["readable, with a failing rule" if fails else "readable, no failing rule"] += 1
        outcome[f"version {version:02d}"] += 1
        for finding in report.findings:
            if finding.severity in {"fail", "warn"}:
                key = (finding.severity, finding.rule, finding.element)
                rules[key] += 1
                if len(examples[key]) < 3:
                    examples[key].append(str(path.relative_to(args.dataset)))
    print(f"unique payload files: {len(seen)}")
    for key, count in sorted(outcome.items()):
        print(f"  {key}: {count}")
    print("\nunreadable, by leading bytes:")
    for key, count in unreadable.most_common():
        print(f"  {count:3d} {key}")
    print("\nfindings (severity, rule, element): count, example files")
    for key, count in rules.most_common():
        print(f"  {count:3d} {key} {examples[key]}")


# -- face matcher --------------------------------------------------------------


def faces(args: argparse.Namespace) -> None:
    import cv2
    import numpy as np

    from idv import face

    def load(name: str, number: str):
        return cv2.imread(str(args.dataset / "lfw" / name / f"{name}_{int(number):04d}.jpg"))

    def central(image):
        found = face.detect_faces(image)
        if not found:
            return None
        height, width = image.shape[:2]
        return min(found, key=lambda f: (f.box[0] + f.box[2] / 2 - width / 2) ** 2
                   + (f.box[1] + f.box[3] / 2 - height / 2) ** 2)

    def on_card(source, source_face, card_path: Path):
        """Paste a face over a synthetic card's portrait at the card's own scale."""
        card = cv2.imread(str(card_path))
        cx, cy, cw, ch = face.detect_faces(card)[0].box
        sx, sy, sw, sh = source_face.box
        k = ch / sh
        resized = cv2.resize(source, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        x0, y0 = max(int(sx * k - 0.35 * cw), 0), max(int(sy * k - 0.35 * ch), 0)
        x1 = min(int((sx + sw) * k + 0.35 * cw), resized.shape[1])
        y1 = min(int((sy + sh) * k + 0.35 * ch), resized.shape[0])
        patch = resized[y0:y1, x0:x1]
        dx, dy = max(cx - (int(sx * k) - x0), 0), max(cy - (int(sy * k) - y0), 0)
        ph, pw = min(patch.shape[0], card.shape[0] - dy), min(patch.shape[1], card.shape[1] - dx)
        card[dy:dy + ph, dx:dx + pw] = cv2.addWeighted(
            patch[:ph, :pw], 0.85, card[dy:dy + ph, dx:dx + pw], 0.15, 0)
        card = cv2.GaussianBlur(card, (0, 0), 1.2)
        return cv2.imdecode(cv2.imencode(".jpg", card, [cv2.IMWRITE_JPEG_QUALITY, 50])[1], 1)

    pairs = []
    for line in (args.dataset / "pairs.txt").read_text().splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) == 3:
            pairs.append((True, (parts[0], parts[1]), (parts[0], parts[2])))
        elif len(parts) == 4:
            pairs.append((False, (parts[0], parts[1]), (parts[2], parts[3])))
    random.Random(0).shuffle(pairs)
    pairs = pairs[: args.pairs]
    cards = sorted(args.cards.glob("*/front_genuine.png")) if args.cards else []

    scores = {"photo to photo": ([], []), "card portrait to photo": ([], [])}
    for index, (same, first, second) in enumerate(pairs):
        a, b = load(*first), load(*second)
        fa, fb = central(a), central(b)
        if fa is None or fb is None:
            continue
        eb = face.embed(b, fb)[1]
        scores["photo to photo"][not same].append(face.similarity(face.embed(a, fa)[1], eb))
        if cards:
            card = on_card(a, fa, cards[index % len(cards)])
            found = face.detect_faces(card)
            if found:
                scores["card portrait to photo"][not same].append(
                    face.similarity(face.embed(card, found[0])[1], eb))

    for name, (genuine, impostor) in scores.items():
        if not genuine:
            continue
        g, m = np.array(genuine), np.array(impostor)
        print(f"\n{name}: {len(g)} same-person pairs, {len(m)} different-person pairs")
        print("  threshold  wrongly rejected  wrongly matched")
        for threshold in (0.25, 0.30, 0.363, 0.40, 0.45):
            print(f"  {threshold:9.3f}  {np.mean(g < threshold):16.4f}  "
                  f"{np.mean(m >= threshold):15.4f}")

    if cards:
        features = []
        for card in cards:
            image = cv2.imread(str(card))
            features.append(face.embed(image, face.detect_faces(image)[0])[1])
        between = np.array([face.similarity(a, b)
                            for a, b in itertools.combinations(features, 2)])
        print(f"\nsynthetic card portrait to synthetic card portrait, different cards: "
              f"{len(between)} pairs, {np.mean(between >= 0.363):.3f} score 0.363 or more")
        print("  (both portraits sit on the same card template, so this is not a "
              "selfie-to-card figure)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, handler in (("paired", paired), ("specimens", specimens),
                          ("payloads", payloads), ("faces", faces)):
        command = sub.add_parser(name)
        command.add_argument("dataset", type=Path)
        command.add_argument("--today", default="issue",
                             help="ISO date to judge expiry against, or 'issue' (default) "
                                  "for 30 days after each card's own issue date")
        command.add_argument("--workers", type=int, default=_DEFAULT_WORKERS,
                             help="worker processes (default: three quarters of the cores)")
        command.add_argument("--limit", type=int, default=0)
        command.set_defaults(handler=handler)
        if name == "faces":
            command.add_argument("--pairs", type=int, default=1500)
            command.add_argument("--cards", type=Path)
    args = parser.parse_args()
    args.handler(args)


if __name__ == "__main__":
    main()
