"""Run every check on a submitted session and reach a decision.

Each check is a dict ``{id, group, status, title, detail, data, impact}``.
``impact`` says what a non-passing result does to the decision:
``decline``, ``review`` or ``none``. The decision is then mechanical, so a
reviewer can always trace it back to named checks.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

import cv2

from aamva_pdf417.barcode import DecodeError, decode_barcode
from aamva_pdf417.comparison import compare_front_fields
from aamva_pdf417.front_ocr import OcrError, read_front_details
from idv import face as facelib
from idv.aamva_rules import AamvaReport, validate_payload
from idv.config import Settings
from idv.guided import confirm_on_front, front_text_views, same_after_folding
from idv.plausible import screen
from idv.quality import MESSAGES, encode_jpeg
from idv.store import IMAGE_KINDS, Store, iso

log = logging.getLogger("idv.pipeline")

KEY_FIELDS = ("license_number", "date_of_birth", "expiration_date", "full_name")
_FIELD_LABELS = {
    "license_number": "Document number",
    "full_name": "Name",
    "date_of_birth": "Date of birth",
    "expiration_date": "Expiration date",
    "issue_date": "Issue date",
    "street": "Street",
    "city": "City",
    "state": "State",
    "postal_code": "Postal code",
    "sex": "Sex",
    "height": "Height",
    "eye_color": "Eye color",
    "hair_color": "Hair color",
    "weight": "Weight",
    "issuer_state": "Issuing state",
}
_ADDRESS_FIELDS = {"street", "city", "state", "postal_code", "issuer_state"}
_DESCRIPTORS = {"weight", "height", "eye_color", "hair_color"}
SAME_PERSON_MIN = 0.20  # frontal selfie vs turned selfie; a turned head scores lower


def check(
    check_id: str,
    group: str,
    status: str,
    title: str,
    detail: str = "",
    *,
    impact: str = "none",
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": check_id,
        "group": group,
        "status": status,
        "title": title,
        "detail": detail,
        "data": data or {},
        "impact": impact if status in {"fail", "warn", "error"} else "none",
    }


def decide(checks: list[dict[str, Any]]) -> tuple[str, list[dict[str, str]]]:
    """Turn check results into approved / declined / needs_review plus reasons."""
    reasons = [
        {
            "code": item["id"],
            "severity": "fail" if item["status"] in {"fail", "error"} else "warn",
            "message": item["detail"] or item["title"],
        }
        for item in checks
        if item["status"] in {"fail", "warn", "error"} and item["impact"] != "none"
    ]
    reasons.sort(key=lambda reason: reason["severity"] != "fail")
    impacts = {
        item["impact"] for item in checks if item["status"] in {"fail", "warn", "error"}
    }
    if "decline" in impacts:
        return "declined", reasons
    if "review" in impacts:
        return "needs_review", reasons
    return "approved", reasons


def process_session(store: Store, settings: Settings, session_id: str,
                    today: date | None = None) -> dict[str, Any]:
    """Analyse a session's images, store the result and return it."""
    today = today or date.today()
    session = store.get_session(session_id)
    if session is None:
        raise KeyError(session_id)
    steps = session["steps"]
    checks: list[dict[str, Any]] = []
    result: dict[str, Any] = {
        "document": None, "comparison": [], "aamva": None,
        "mrz": {"present": False, "format": None, "fields": {}, "check_digits_valid": None},
        "face": None,
    }
    try:
        checks += _capture_checks(steps)
        report = _barcode(store, session_id, steps, checks, today)
        result["aamva"] = report.to_json() if report else None
        ocr = _front_ocr(store, session_id, checks)
        if report and report.snapshot and ocr:
            result["comparison"] = _consistency(store, session_id, report, ocr, checks)
        result["mrz"] = _mrz(store, session_id, report, checks)
        _mrz_document(store, session_id, report, result["mrz"], checks)
        result["document"] = _document(store, settings, session, report, ocr, checks, today,
                                       mrz=result["mrz"])
        result["face"] = _face(store, settings, session, steps, checks)
    except Exception as exc:  # a broken check must not strand the session
        log.exception("pipeline failed for %s", session_id)
        checks.append(check("pipeline_error", "capture", "error", "Processing error",
                            f"A check crashed: {type(exc).__name__}: {exc}", impact="review"))

    decision, reasons = decide(checks)
    result.update(checks=checks, reasons=reasons)
    fields = (result["document"] or {}).get("fields") or {}
    name = " ".join(filter(None, (fields.get("first_name"), fields.get("last_name")))) or None
    number = fields.get("document_number")
    stored = store.complete_processing(
        session_id,
        status="completed",
        decision=decision,
        decision_source="auto",
        result=result,
        completed_at=iso(),
        name=name,
        state=((result["document"] or {}).get("issuer") or {}).get("state") or fields.get("state"),
        doc_number=number,
        doc_key=document_key(fields.get("state"), number),
        fail_count=sum(1 for item in checks if item["status"] in {"fail", "error"}),
        warn_count=sum(1 for item in checks if item["status"] == "warn"),
        face_similarity=(result["face"] or {}).get("similarity"),
    )
    if stored:  # a session redacted mid-run keeps nothing from this result
        store.add_event(session_id, "session.completed", {"decision": decision})
    return result


def document_key(state: str | None, number: str | None) -> str | None:
    if not number:
        return None
    normal = re.sub(r"[^A-Z0-9]", "", number.upper())
    return hashlib.sha256(f"{(state or '').upper()}:{normal}".encode()).hexdigest()


# -- capture ---------------------------------------------------------------


def _capture_checks(steps: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for kind in IMAGE_KINDS:
        step = steps.get(kind) or {}
        issues = [code for code in step.get("issues", []) if code in MESSAGES]
        label = kind.replace("_", " ")
        if issues:
            out.append(check(
                f"capture_quality_{kind}", "capture", "warn", f"Photo quality: {label}",
                f"Accepted after {step.get('attempts', 0)} attempts with unresolved "
                f"issues: {', '.join(issues)}.",
                impact="review", data={"issues": issues, "metrics": step.get("metrics", {})}))
        else:
            out.append(check(
                f"capture_quality_{kind}", "capture", "pass", f"Photo quality: {label}",
                f"Accepted on attempt {step.get('attempts', 0)}.",
                data={"metrics": step.get("metrics", {})}))
    uploaded = [kind for kind in IMAGE_KINDS if (steps.get(kind) or {}).get("source") == "upload"]
    if uploaded:
        selfie = any(kind.startswith("selfie") for kind in uploaded)
        out.append(check(
            "capture_source", "capture", "warn", "Capture source",
            f"Chosen from files, not taken with the live camera: {', '.join(uploaded)}.",
            impact="review" if selfie else "none", data={"uploaded": uploaded}))
    else:
        out.append(check("capture_source", "capture", "pass", "Capture source",
                         "All photos were taken with the live camera."))
    return out


# -- barcode and AAMVA -------------------------------------------------------


def _barcode(store: Store, session_id: str, steps: dict[str, Any],
             checks: list[dict[str, Any]], today: date) -> AamvaReport | None:
    payload = (steps.get("back") or {}).get("payload")
    path = store.image_path(session_id, "back")
    if payload is None and path is not None:
        try:
            payload = decode_barcode(path)
        except DecodeError:
            payload = None
    if payload is None:
        checks.append(check(
            "barcode_read", "barcode", "fail", "Barcode read",
            "No PDF417 barcode could be decoded from the back of the card, so the "
            "encoded data could not be compared with the front.", impact="review"))
        for check_id, title in (("aamva_structure", "AAMVA structure"),
                                ("aamva_elements", "AAMVA data elements"),
                                ("aamva_logic", "AAMVA date and issuer logic")):
            checks.append(check(check_id, "aamva", "skipped", title, "No barcode data."))
        return None
    checks.append(check("barcode_read", "barcode", "pass", "Barcode read",
                        f"PDF417 decoded, {len(payload)} bytes."))

    report = validate_payload(payload, today)
    groups = {
        "aamva_structure": ("AAMVA structure", ("header.", "structure.", "issuer.unknown")),
        "aamva_elements": ("AAMVA data elements", ("mandatory.", "format.", "element.")),
        "aamva_logic": ("AAMVA date and issuer logic", ("logic.", "issuer.")),
    }
    claimed: set[int] = set()
    for check_id, (title, prefixes) in groups.items():
        mine = [
            finding for index, finding in enumerate(report.findings)
            if index not in claimed and finding.rule.startswith(prefixes)
            and not claimed.add(index)  # type: ignore[func-returns-value]
        ]
        fails = [f for f in mine if f.severity == "fail"]
        warns = [f for f in mine if f.severity == "warn"]
        status = "fail" if fails else "warn" if warns else "pass"
        shown = fails or warns
        detail = (
            " ".join(f.message for f in shown[:3])
            + (f" (+{len(shown) - 3} more)" if len(shown) > 3 else "")
            if shown else "No deviations from the AAMVA standard."
        )
        # Structural quirks (designator offsets, padding) are common on genuine
        # cards, so warnings alone do not send a session to review.
        impact = "review" if fails else "none"
        checks.append(check(check_id, "aamva", status, title, detail, impact=impact,
                            data={"findings": [asdict(f) for f in mine]}))
    version = report.header.get("aamva_version")
    issuer = report.issuer
    checks.append(check(
        "barcode_issuer", "barcode", "pass" if issuer else "fail", "Issuer",
        f"{issuer.name} ({issuer.abbreviation}), IIN {issuer.iin}, AAMVA version "
        f"{version:02d}." if issuer else "The issuer identification number is not recognised.",
        impact="review"))
    return report


def _front_ocr(store: Store, session_id: str, checks: list[dict[str, Any]]):
    path = store.image_path(session_id, "front")
    if path is None:
        checks.append(check("front_text_read", "consistency", "fail", "Front text read",
                            "No front image.", impact="review"))
        return None
    try:
        return read_front_details(path)
    except OcrError as exc:
        checks.append(check("front_text_read", "consistency", "error", "Front text read",
                            f"OCR could not run: {exc}", impact="review"))
        return None


def _consistency(store: Store, session_id: str, report: AamvaReport, ocr,
                 checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    comparison = compare_front_fields(ocr.fields, report.snapshot, ocr.confidences, ocr.contested)
    rows = [asdict(row) | {"method": "labelled"} for row in comparison.comparisons]

    # A labelled read that cannot be a value of its field (a neighbouring label,
    # a scrap of background print) is not evidence about the card. Treat it as
    # not read, so it neither counts as a mismatch nor blocks the search below.
    for row in rows:
        if row["status"] in {"mismatch", "low_confidence"}:
            verdict = screen(row["field"], row["front"], row["barcode"])
            if verdict:
                row.update(status=verdict, method="screened")

    # A number that differs from the barcode only by characters OCR confuses
    # on card fonts (I and 1, O and 0) is the same number.
    for row in rows:
        if (row["field"] == "license_number" and row["status"] == "partial_match"
                and row["front"] and row["barcode"]
                and same_after_folding(row["front"], row["barcode"])):
            row.update(status="match", method="lookalike")

    # Second chance for fields the labelled OCR could not place: look for the
    # barcode's value anywhere on the front. This only ever confirms.
    open_fields = [row["field"] for row in rows
                   if row["status"] == "unavailable" and row["barcode"]]
    path = store.image_path(session_id, "front")
    if open_fields and path is not None:
        elements = dict(report.snapshot.elements)
        guided = confirm_on_front(front_text_views(path), {
            "license_number": elements.get("DAQ", ""),
            "date_of_birth": elements.get("DBB", ""),
            "expiration_date": elements.get("DBA", ""),
            "issue_date": elements.get("DBD", ""),
            "last_name": report.fields.get("last_name") or "",
            "first_name": report.fields.get("first_name") or "",
            "city": elements.get("DAI", ""),
        })
        for row in rows:
            if row["field"] in open_fields and guided.get(row["field"]):
                row.update(status="match", front=row["barcode"], method="found_on_front")

    mismatched = [row["field"] for row in rows if row["status"] == "mismatch"]
    uncertain = [row["field"] for row in rows
                 if row["status"] in {"low_confidence", "partial_match"}]
    compared = [row["field"] for row in rows if row["status"] != "unavailable"]
    unread_keys = [field for field in KEY_FIELDS if field not in compared]
    labels = lambda fields: ", ".join(_FIELD_LABELS.get(f, f) for f in fields)  # noqa: E731
    data = {"mismatched": mismatched, "uncertain": uncertain, "compared": compared,
            "key_fields_not_read": unread_keys}

    if len(compared) < 3:
        checks.append(check("front_text_read", "consistency", "warn", "Front text read",
                            f"Only {len(compared)} fields could be read from the front.",
                            impact="review", data={"fields": compared}))
    else:
        checks.append(check("front_text_read", "consistency", "pass", "Front text read",
                            f"Read {len(compared)} fields from the front.",
                            data={"fields": compared}))

    # The address prints on one or two lines, so one misread line can throw
    # several address fields at once. Count them as a single disagreement.
    groups = {"address" if field in _ADDRESS_FIELDS else field for field in mismatched}
    data["mismatch_groups"] = sorted(groups)
    if len(groups) >= 2:
        checks.append(check(
            "front_barcode_match", "consistency", "fail", "Front matches barcode",
            f"The front does not match the barcode on: {labels(mismatched)}.",
            impact="decline", data=data))
    elif mismatched and groups <= _DESCRIPTORS and not unread_keys:
        # Nobody alters only the weight. One misread digit in a physical
        # descriptor, with every identity field agreeing, is not worth a queue slot.
        checks.append(check(
            "front_barcode_match", "consistency", "warn", "Front matches barcode",
            f"Identity fields match. {labels(mismatched)} reads differently on the "
            "front, which is most likely an OCR misread.", impact="none", data=data))
    elif mismatched:
        checks.append(check(
            "front_barcode_match", "consistency", "fail", "Front matches barcode",
            f"The front does not match the barcode on: {labels(mismatched)}. One field "
            "can be an OCR misread, so this needs a look.", impact="review", data=data))
    elif unread_keys:
        checks.append(check(
            "front_barcode_match", "consistency", "warn", "Front matches barcode",
            f"Nothing contradicts the barcode, but these could not be confirmed on the "
            f"front: {labels(unread_keys)}.", impact="review", data=data))
    elif uncertain:
        checks.append(check(
            "front_barcode_match", "consistency", "warn", "Front matches barcode",
            f"{len(compared) - len(uncertain)} fields match; uncertain reads on "
            f"{labels(uncertain)}.",
            impact="review" if any(f in KEY_FIELDS for f in uncertain) else "none", data=data))
    else:
        checks.append(check(
            "front_barcode_match", "consistency", "pass", "Front matches barcode",
            f"All {len(compared)} fields readable on both sides match, including "
            "name, date of birth, document number and expiry.", data=data))
    return rows


# States that issue enhanced driver's licenses, which carry an MRZ on the back.
ENHANCED_LICENSE_STATES = frozenset({"MI", "MN", "NY", "VT", "WA"})


def _issuer_state(report: AamvaReport | None) -> str | None:
    issuer = report.snapshot.issuer if report and report.snapshot else None
    return (issuer.abbreviation or None) if issuer else None


def _mrz_expected(state: str) -> bool:
    """Whether to look for an MRZ on a card the barcode says ``state`` issued.

    ``IDV_MRZ_STATES`` replaces the built-in list: state codes separated by
    commas, or ``all`` to search every card.
    """
    configured = os.environ.get("IDV_MRZ_STATES", "").strip().upper()
    if configured == "ALL":
        return True
    states = ({code.strip() for code in configured.split(",") if code.strip()}
              if configured else ENHANCED_LICENSE_STATES)
    return state.upper() in states


def _mrz(store: Store, session_id: str, report: AamvaReport | None,
         checks: list[dict[str, Any]]) -> dict[str, Any]:
    empty = {"present": False, "format": None, "fields": {}, "check_digits_valid": None}
    path = store.image_path(session_id, "back")
    try:
        from idv.mrz import read_mrz
    except ImportError:
        return empty
    state = _issuer_state(report)
    if state and not _mrz_expected(state):
        # The search is 16 OCR runs over the back, most of a verification's
        # time, and it can only find something on an enhanced licence.
        checks.append(check("mrz_read", "barcode", "skipped", "Machine readable zone",
                            f"Not searched: {state} does not issue enhanced licenses, "
                            "the only ones that carry an MRZ.",
                            data={"searched": False, "issuer_state": state}))
        return empty
    found = read_mrz(path) if path else None
    if path and (found is None or not found.valid):
        # Tesseract misses some MRZs or misreads a check digit; the page
        # text from the second OCR engine is used only when its own read
        # passes every check digit.
        from idv.mrz import mrz_from_texts

        found = mrz_from_texts(_page_text(path)) or found
    if found is None:
        checks.append(check("mrz_read", "barcode", "skipped", "Machine readable zone",
                            "No MRZ on this document. Only enhanced licenses carry one."))
        return empty
    fields = {
        "document_number": found.document_number, "surname": found.surname,
        "given_names": found.given_names, "date_of_birth": found.date_of_birth,
        "expiration_date": found.expiration_date, "sex": found.sex,
        "issuing_state": found.issuing_state, "nationality": found.nationality,
        "optional_data": found.optional_data,
    }
    out = {"present": True, "format": found.format, "fields": fields,
           "check_digits_valid": found.valid, "check_digits": found.check_digits,
           "lines": list(found.lines)}
    if not found.valid:
        bad = [name for name, ok in found.check_digits.items() if not ok]
        checks.append(check("mrz_read", "barcode", "warn", "Machine readable zone",
                            f"{found.format} MRZ read, but check digits failed for "
                            f"{', '.join(bad)}. This is often an OCR misread.",
                            impact="review", data=out))
        return out
    checks.append(check("mrz_read", "barcode", "pass", "Machine readable zone",
                        f"{found.format} MRZ read; all check digits are valid.", data=out))
    if report and report.fields:
        differing = [
            name for name in ("date_of_birth", "expiration_date")
            if fields[name] and report.fields.get(name) and fields[name] != report.fields[name]
        ]
        surname = re.sub(r"[^A-Z]", "", (report.fields.get("last_name") or "").upper())
        if surname and found.surname and re.sub(r"[^A-Z]", "", found.surname) != surname:
            differing.append("surname")
        checks.append(check(
            "mrz_barcode_match", "consistency", "fail" if differing else "pass",
            "MRZ matches barcode",
            f"The MRZ and the barcode disagree on: {', '.join(differing)}." if differing
            else "The MRZ agrees with the barcode on name, date of birth and expiry.",
            impact="decline", data={"differing": differing}))
    return out


def _page_text(path) -> list[str]:
    """Whole-page OCR text, cached on the file's bytes: the MRZ fallback and the
    printed-page check read the same image."""
    path = Path(path)
    if not path.is_file():
        return []
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest not in _PAGE_TEXT:
        if len(_PAGE_TEXT) > 64:
            _PAGE_TEXT.clear()
        _PAGE_TEXT[digest] = front_text_views(path)
    return _PAGE_TEXT[digest]


_PAGE_TEXT: dict[str, list[str]] = {}


def _mrz_document(store: Store, session_id: str, report: AamvaReport | None,
                  mrz: dict[str, Any], checks: list[dict[str, Any]]) -> None:
    """Passports and non-US ID cards: the MRZ is the encoded record.

    Such a document has no PDF417, so the failed barcode read is marked not
    applicable (its impact goes, it is not special-cased in ``decide``), and
    the printed page is checked against the MRZ instead.
    """
    from idv.mrz_document import check_printed, is_mrz_document

    if report is not None or not is_mrz_document(mrz):
        return
    for item in checks:
        if item["id"] == "barcode_read" and item["status"] == "fail":
            item.update(status="skipped", impact="none",
                        detail="Not applicable: this document's machine-readable data is "
                               "its MRZ, which was read with valid check digits.")
    texts: list[str] = []
    seen: set[str] = set()
    for kind in ("front", "back"):
        path = store.image_path(session_id, kind)
        if path is None or not Path(path).is_file():
            continue
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        if digest in seen:
            continue
        seen.add(digest)
        texts += _page_text(path)
    found = check_printed(mrz.get("fields") or {}, texts)
    impact = "decline" if found.status == "fail" else "review"
    checks.append(check("mrz_print_match", "consistency", found.status,
                        "MRZ matches the printed page", found.detail,
                        impact=impact, data=found.data))


# -- document ----------------------------------------------------------------


def _parse_printed_date(value: str | None) -> date | None:
    match = re.search(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})", value or "")
    if not match:
        return None
    try:
        return date(int(match.group(3)), int(match.group(1)), int(match.group(2)))
    except ValueError:
        return None


def _document(store: Store, settings: Settings, session: dict[str, Any],
              report: AamvaReport | None, ocr, checks: list[dict[str, Any]],
              today: date, mrz: dict[str, Any] | None = None) -> dict[str, Any]:
    from idv.mrz_document import is_mrz_document

    if report and report.parsed and report.fields:
        fields, source = dict(report.fields), "barcode"
    elif mrz and is_mrz_document(mrz):
        encoded = mrz.get("fields") or {}
        given = (encoded.get("given_names") or "").split()
        fields = {
            "first_name": given[0] if given else None,
            "last_name": encoded.get("surname"),
            "document_number": encoded.get("document_number"),
            "date_of_birth": encoded.get("date_of_birth"),
            "expiration_date": encoded.get("expiration_date"),
            "issue_date": None, "sex": encoded.get("sex"),
            "country": encoded.get("issuing_state"), "state": None,
        }
        source = "mrz"
    else:
        printed = ocr.fields if ocr else {}
        dates = {key: _parse_printed_date(printed.get(key))
                 for key in ("date_of_birth", "issue_date", "expiration_date")}
        name = (printed.get("full_name") or "").split()
        fields = {
            "first_name": name[0] if name else None,
            "last_name": name[-1] if len(name) > 1 else None,
            "document_number": printed.get("license_number"),
            "street": printed.get("street"), "city": printed.get("city"),
            "state": printed.get("state"), "postal_code": printed.get("postal_code"),
            "sex": printed.get("sex"), "height": printed.get("height"),
            "eye_color": printed.get("eye_color"), "hair_color": printed.get("hair_color"),
            "weight_lbs": printed.get("weight"), "real_id": None,
            **{key: value.isoformat() if value else None for key, value in dates.items()},
        }
        source = "ocr"
    issuer = report.issuer if report else None
    born = _iso_date(fields.get("date_of_birth"))
    expires = _iso_date(fields.get("expiration_date"))
    age = None
    if born:
        age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    document = {
        "type": report.document_type if report else "unknown",
        "issuer": {"iin": issuer.iin, "state": issuer.abbreviation, "name": issuer.name,
                   "country": issuer.country} if issuer else None,
        "aamva_version": report.header.get("aamva_version") if report else None,
        "fields": fields, "age": age,
        "expired": (expires < today) if expires else None, "field_source": source,
    }

    if expires is None:
        checks.append(check("document_expiry", "document", "warn", "Document not expired",
                            "The expiration date could not be read.", impact="review"))
    elif expires < today:
        checks.append(check("document_expiry", "document", "fail", "Document not expired",
                            f"The document expired on {expires.isoformat()}.", impact="decline"))
    else:
        checks.append(check("document_expiry", "document", "pass", "Document not expired",
                            f"Valid until {expires.isoformat()}."))

    if age is None:
        checks.append(check("age", "document", "warn", "Age",
                            "The date of birth could not be read.", impact="review"))
    elif settings.minimum_age is not None and age < settings.minimum_age:
        checks.append(check("age", "document", "fail", "Age",
                            f"Age {age} is below the minimum of {settings.minimum_age}.",
                            impact="decline", data={"age": age}))
    else:
        minimum = f" Minimum is {settings.minimum_age}." if settings.minimum_age else ""
        checks.append(check("age", "document", "pass", "Age", f"Age {age}.{minimum}",
                            data={"age": age}))

    state = (issuer.abbreviation if issuer else None) or fields.get("state")
    number = fields.get("document_number")
    _license_format(state, number, fields, born, checks)

    key = document_key(fields.get("state"), number)
    others = store.sessions_with_document(key, session["id"]) if key else []
    other_users = [o for o in others if o["reference_id"] != session["reference_id"]
                   or o["reference_id"] is None]
    if other_users:
        checks.append(check(
            "duplicate_document", "document", "warn", "Document not seen before",
            f"This document number was submitted in {len(other_users)} other "
            "session(s) under a different reference.", impact="review",
            data={"sessions": [o["id"] for o in other_users]}))
    else:
        checks.append(check("duplicate_document", "document", "pass",
                            "Document not seen before",
                            "No other user has submitted this document number."))
    return document


def _iso_date(value: str | None) -> date | None:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date() if value else None
    except ValueError:
        return None


def _license_format(state, number, fields, born, checks) -> None:
    try:
        from idv.license_formats import check_license_number
    except ImportError:
        return
    if not state or not number:
        checks.append(check("document_number_format", "document", "skipped",
                            "Document number format", "No state or number to check."))
        return
    found = check_license_number(
        state, number, last_name=fields.get("last_name"), first_name=fields.get("first_name"),
        middle_name=fields.get("middle_name"), date_of_birth=born, sex=fields.get("sex"),
        issue_date=_iso_date(fields.get("issue_date")))
    encoded = [asdict(item) for item in found.encoded_checks]
    data = {"matched_pattern": found.matched_pattern, "encoded_checks": encoded,
            "notes": list(found.notes)}
    notes = (" " + " ".join(found.notes)) if found.notes else ""
    if not found.known_state:
        checks.append(check("document_number_format", "document", "skipped",
                            "Document number format",
                            f"No number format on file for {state}.", data=data))
    elif found.shape_ok is False:
        checks.append(check(
            "document_number_format", "document", "fail", "Document number format",
            f"{found.number} is not a number shape {state} is known to issue.{notes}",
            impact="review", data=data))
    elif any(item.ok is False for item in found.encoded_checks):
        bad = ", ".join(item.name for item in found.encoded_checks if item.ok is False)
        checks.append(check(
            "document_number_format", "document", "warn", "Document number format",
            f"The number has a valid shape, but the parts {state} derives from the "
            f"holder's details do not agree ({bad}).{notes}", impact="review", data=data))
    else:
        checks.append(check(
            "document_number_format", "document", "pass", "Document number format",
            f"Matches {state} format: {found.matched_pattern}.{notes}", data=data))


# -- face and liveness -------------------------------------------------------


def _face(store: Store, settings: Settings, session: dict[str, Any],
          steps: dict[str, Any], checks: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "match": None, "similarity": None, "threshold": settings.face_match_threshold,
        "review_threshold": settings.face_review_threshold, "liveness": None,
    }
    session_id = session["id"]
    try:
        loaded = {kind: _largest_face(store, session_id, kind)
                  for kind in ("front", "selfie", "selfie_turn")}
    except facelib.FaceModelError as exc:
        checks.append(check("face_match", "face", "error", "Face match", str(exc),
                            impact="review"))
        return out

    features = {}
    for kind, crop_name, title in (("front", "front_face", "Portrait found on ID"),
                                   ("selfie", "selfie_face", "Face found in selfie")):
        image, found = loaded[kind]
        if found is None:
            checks.append(check(f"{kind}_face_detected", "face", "fail", title,
                                "No face was detected.", impact="review"))
            continue
        _aligned, features[kind] = facelib.embed(image, found)
        store.save_image(session_id, crop_name,
                         encode_jpeg(facelib.display_crop(image, found)), ".jpg")
        small = kind == "front" and found.box[3] < 80
        checks.append(check(
            f"{kind}_face_detected", "face", "warn" if small else "pass", title,
            f"Face {found.box[2]}x{found.box[3]} px, detector confidence {found.score:.2f}."
            + (" The portrait is small, which lowers match accuracy." if small else ""),
            data={"box": list(found.box)}))

    if len(features) == 2:
        score = round(facelib.similarity(features["front"], features["selfie"]), 4)
        out["similarity"] = score
        out["match"] = score >= settings.face_match_threshold
        data = {"similarity": score, "threshold": settings.face_match_threshold,
                "review_threshold": settings.face_review_threshold, "model": "SFace"}
        if out["match"]:
            checks.append(check("face_match", "face", "pass", "Selfie matches ID portrait",
                                f"Similarity {score:.3f}, at or above the match threshold "
                                f"{settings.face_match_threshold:.3f}.", data=data))
        elif score >= settings.face_review_threshold:
            checks.append(check("face_match", "face", "warn", "Selfie matches ID portrait",
                                f"Similarity {score:.3f} is between the review threshold "
                                f"{settings.face_review_threshold:.3f} and the match "
                                f"threshold {settings.face_match_threshold:.3f}.",
                                impact="review", data=data))
        else:
            checks.append(check("face_match", "face", "fail", "Selfie matches ID portrait",
                                f"Similarity {score:.3f} is below the review threshold "
                                f"{settings.face_review_threshold:.3f}.",
                                impact="decline", data=data))
    else:
        checks.append(check("face_match", "face", "skipped", "Selfie matches ID portrait",
                            "A face is needed on both the ID and the selfie."))

    out["liveness"] = _liveness(settings, session, steps, loaded, features, checks)
    return out


def _largest_face(store: Store, session_id: str, kind: str):
    path = store.image_path(session_id, kind)
    image = cv2.imread(str(path)) if path else None
    if image is None:
        return None, None
    faces = facelib.detect_faces(image)
    return image, (faces[0] if faces else None)


def _liveness(settings: Settings, session, steps, loaded, features, checks) -> dict[str, Any]:
    challenge = session["liveness_challenge"]
    _, frontal = loaded["selfie"]
    turned_image, turned = loaded["selfie_turn"]
    out: dict[str, Any] = {"challenge": challenge, "passed": False, "turn_frontal": None,
                           "turn_turned": None, "same_person": None,
                           "required_turn": facelib.TURN_REQUIRED_MIN}
    impact = "decline" if settings.liveness_fail_action == "decline" else "review"
    if frontal is None or turned is None:
        checks.append(check("liveness", "liveness", "fail", "Head-turn liveness",
                            "A face was not found in both selfie frames.", impact=impact))
        return out
    out["turn_frontal"] = round(frontal.turn, 3)
    out["turn_turned"] = round(turned.turn, 3)
    uploaded = (steps.get("selfie_turn") or {}).get("source") == "upload"
    signed = turned.turn if challenge == "left" else -turned.turn
    # A file chosen from a phone's gallery may be mirrored, so only the amount
    # of turn is checked for uploads. The upload itself is already flagged.
    amount = abs(turned.turn) if uploaded else signed
    turned_enough = amount >= facelib.TURN_REQUIRED_MIN
    started_frontal = abs(frontal.turn) <= facelib.TURN_FRONTAL_MAX * 1.5
    same = None
    if "selfie" in features:
        _aligned, turned_feature = facelib.embed(turned_image, turned)
        same_score = round(facelib.similarity(features["selfie"], turned_feature), 4)
        same = same_score >= SAME_PERSON_MIN
        out["same_person"] = same
        out["same_person_similarity"] = same_score
    out["passed"] = bool(turned_enough and started_frontal and same is not False)
    if out["passed"]:
        checks.append(check(
            "liveness", "liveness", "pass", "Head-turn liveness",
            f"The user turned their head {challenge} as asked (turn {turned.turn:+.2f}, "
            f"frontal frame {frontal.turn:+.2f}).", data=out))
    else:
        problems = []
        if not turned_enough:
            problems.append(f"the head was not turned {challenge} far enough "
                            f"(turn {turned.turn:+.2f}, need {facelib.TURN_REQUIRED_MIN:.2f})")
        if not started_frontal:
            problems.append(f"the first frame was not frontal (turn {frontal.turn:+.2f})")
        if same is False:
            problems.append("the two selfie frames do not look like the same person")
        checks.append(check("liveness", "liveness", "fail", "Head-turn liveness",
                            "Liveness challenge not met: " + "; ".join(problems) + ".",
                            impact=impact, data=out))
    return out
