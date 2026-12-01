from dataclasses import replace
from datetime import date

import numpy as np
import pytest

from idv import face as facelib
from idv import pipeline
from idv.config import Settings
from idv.pipeline import check, decide, document_key
from idv.store import Store
from tests.idv_helpers import fake_face


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, base_url="http://localhost:8000", api_key="sk_test_x",
                    admin_password="pw", webhook_secret="whsec_x")


# -- check / decide -----------------------------------------------------------


def test_check_drops_impact_for_passing_and_skipped_results():
    assert check("a", "g", "pass", "A", impact="decline")["impact"] == "none"
    assert check("a", "g", "skipped", "A", impact="review")["impact"] == "none"
    for status in ("fail", "warn", "error"):
        assert check("a", "g", status, "A", impact="decline")["impact"] == "decline"
    item = check("a", "g", "pass", "A")
    assert item == {"id": "a", "group": "g", "status": "pass", "title": "A", "detail": "",
                    "data": {}, "impact": "none"}


def test_decide_all_passing_is_approved():
    decision, reasons = decide([check("a", "g", "pass", "A"), check("b", "g", "skipped", "B")])
    assert decision == "approved" and reasons == []


def test_decide_decline_beats_review_beats_approve():
    review = check("r", "g", "warn", "R", "needs a look", impact="review")
    decline = check("d", "g", "fail", "D", "bad", impact="decline")
    ok = check("p", "g", "pass", "P")
    assert decide([ok, review])[0] == "needs_review"
    assert decide([review, decline, ok])[0] == "declined"
    assert decide([decline, review])[0] == "declined"


def test_impact_none_does_not_affect_decision_or_reasons():
    checks = [check("w", "g", "warn", "W", impact="none"),
              check("f", "g", "fail", "F", impact="none"),
              check("p", "g", "pass", "P")]
    assert decide(checks) == ("approved", [])


def test_reasons_are_fail_first_and_use_detail_or_title():
    checks = [
        check("w1", "g", "warn", "Warn one", "first warning", impact="review"),
        check("f1", "g", "fail", "Fail one", "", impact="review"),
        check("e1", "g", "error", "Error one", "crashed", impact="review"),
        check("w2", "g", "warn", "Warn two", "second warning", impact="review"),
    ]
    decision, reasons = decide(checks)
    assert decision == "needs_review"
    assert [r["code"] for r in reasons] == ["f1", "e1", "w1", "w2"]
    assert [r["severity"] for r in reasons] == ["fail", "fail", "warn", "warn"]
    assert reasons[0]["message"] == "Fail one"  # empty detail falls back to the title
    assert reasons[1]["message"] == "crashed"


# -- document_key ---------------------------------------------------------------


def test_document_key_normalises_case_and_punctuation():
    assert document_key("ca", "d12-345 67") == document_key("CA", "D1234567")
    assert document_key(None, "D1234567") == document_key("", "d1234567")
    assert document_key("CA", "D1234567") != document_key("NV", "D1234567")
    assert document_key("CA", "D1234567") != document_key("CA", "D1234568")
    assert document_key("CA", None) is None and document_key("CA", "") is None
    assert len(document_key("CA", "D1234567")) == 64


# -- liveness -----------------------------------------------------------------

IMG = np.zeros((10, 10, 3), np.uint8)


def run_liveness(settings, challenge, turned, *, frontal=0.02, source="camera",
                 features=None):
    checks = []
    loaded = {"selfie": (IMG, fake_face(frontal) if frontal is not None else None),
              "selfie_turn": (IMG, fake_face(turned) if turned is not None else None)}
    out = pipeline._liveness(settings, {"liveness_challenge": challenge},
                             {"selfie_turn": {"source": source}}, loaded,
                             features or {}, checks)
    [result] = [c for c in checks if c["id"] == "liveness"]
    return out, result


def test_fake_face_turn_follows_documented_sign_convention():
    # Positive = the subject's own left: nose right of the eye midpoint.
    assert fake_face(0.4).turn == pytest.approx(0.4)
    face = fake_face(0.4)
    (ax, _), (bx, _), (nx, _) = face.landmarks[:3]
    assert nx > (ax + bx) / 2


@pytest.mark.parametrize("challenge, turn", [("left", 0.4), ("right", -0.4)])
def test_turn_in_the_requested_direction_passes(settings, challenge, turn):
    out, result = run_liveness(settings, challenge, turn)
    assert result["status"] == "pass" and out["passed"] is True
    assert out["turn_turned"] == pytest.approx(turn)
    assert out["required_turn"] == facelib.TURN_REQUIRED_MIN


@pytest.mark.parametrize("challenge, turn", [("left", -0.4), ("right", 0.4)])
def test_turn_in_the_wrong_direction_fails_for_camera(settings, challenge, turn):
    out, result = run_liveness(settings, challenge, turn)
    assert result["status"] == "fail" and result["impact"] == "review"
    assert out["passed"] is False
    assert "not turned" in result["detail"]


@pytest.mark.parametrize("challenge, turn", [("left", -0.4), ("right", 0.4),
                                             ("left", 0.4), ("right", -0.4)])
def test_uploads_accept_either_direction(settings, challenge, turn):
    _out, result = run_liveness(settings, challenge, turn, source="upload")
    assert result["status"] == "pass"


def test_too_small_a_turn_fails_even_for_uploads(settings):
    _out, result = run_liveness(settings, "left", 0.2, source="upload")
    assert result["status"] == "fail"


def test_non_frontal_first_frame_fails(settings):
    _out, result = run_liveness(settings, "left", 0.5, frontal=0.35)
    assert result["status"] == "fail"
    assert "not frontal" in result["detail"]


def test_missing_face_in_a_selfie_frame_fails(settings):
    out, result = run_liveness(settings, "left", None)
    assert result["status"] == "fail" and out["passed"] is False


def test_liveness_fail_action_decline_changes_impact(settings):
    strict = replace(settings, liveness_fail_action="decline")
    _out, result = run_liveness(strict, "left", -0.4)
    assert result["impact"] == "decline"
    assert decide([result])[0] == "declined"
    _out, lenient = run_liveness(settings, "left", -0.4)
    assert decide([lenient])[0] == "needs_review"


def test_turned_frame_of_a_different_person_fails(settings, monkeypatch):
    selfie = np.zeros((1, 128), np.float32)
    selfie[0, 0] = 1.0
    other = np.zeros((1, 128), np.float32)
    other[0, 1] = 1.0  # orthogonal: cosine similarity 0
    monkeypatch.setattr(facelib, "embed", lambda image, face: (IMG, other))
    out, result = run_liveness(settings, "left", 0.4, features={"selfie": selfie})
    assert out["same_person"] is False and out["same_person_similarity"] == 0.0
    assert result["status"] == "fail"
    assert "same person" in result["detail"]


def test_turned_frame_of_the_same_person_passes(settings, monkeypatch):
    vector = np.ones((1, 128), np.float32)
    monkeypatch.setattr(facelib, "embed", lambda image, face: (IMG, vector))
    out, result = run_liveness(settings, "left", 0.4, features={"selfie": vector})
    assert out["same_person"] is True and result["status"] == "pass"


# -- process_session ------------------------------------------------------------


def test_session_without_images_completes_as_needs_review(settings, monkeypatch):
    def no_detector(_image):
        raise AssertionError("no image, so no detection should run")

    monkeypatch.setattr(facelib, "detect_faces", no_detector)
    store = Store(settings.data_dir)
    try:
        session, _token = store.create_session(reference_id="u1", metadata={},
                                               redirect_url=None, webhook_url=None,
                                               ttl_hours=1)
        result = pipeline.process_session(store, settings, session["id"],
                                          today=date(2026, 11, 30))
        stored = store.get_session(session["id"])
    finally:
        store.close()
    ids = {c["id"]: c for c in result["checks"]}
    assert ids["barcode_read"]["status"] == "fail"
    assert ids["aamva_structure"]["status"] == "skipped"
    assert ids["front_text_read"]["status"] == "fail"
    assert ids["document_expiry"]["status"] == "warn"
    assert ids["liveness"]["status"] == "fail"
    assert "pipeline_error" not in ids
    assert stored["status"] == "completed"
    assert stored["decision"] == "needs_review"
    assert stored["decision_source"] == "auto"
    assert stored["fail_count"] >= 3


# -- front / barcode consistency -------------------------------------------------


def run_consistency(monkeypatch, changes, views=()):
    """Run _consistency on the clean CA barcode and a front with ``changes``."""
    from types import SimpleNamespace

    from aamva_pdf417.front_ocr import FrontOcrResult
    from idv.aamva_rules import validate_payload
    from tests.idv_helpers import CA_FRONT, payload

    monkeypatch.setattr(pipeline, "front_text_views", lambda _path: list(views))
    store = SimpleNamespace(image_path=lambda _session_id, _kind: "front.png")
    report = validate_payload(payload(), date(2026, 11, 30))
    fields = dict(CA_FRONT) | changes
    ocr = FrontOcrResult(fields=fields, confidences={k: 95.0 for k in fields},
                         raw_text="", warnings=())
    checks = []
    rows = pipeline._consistency(store, "s1", report, ocr, checks)
    [match] = [c for c in checks if c["id"] == "front_barcode_match"]
    return {row["field"]: row for row in rows}, match


def test_junk_reads_do_not_decline_a_matching_card(monkeypatch):
    rows, match = run_consistency(monkeypatch, {"eye_color": "End", "state": "DD"})
    assert match["impact"] != "decline"
    assert match["status"] == "pass"
    for field in ("eye_color", "state"):
        assert rows[field]["status"] == "unavailable"
        assert rows[field]["method"] == "screened"
    assert match["data"]["mismatched"] == []


def test_plausible_mismatches_still_decline(monkeypatch):
    rows, match = run_consistency(monkeypatch, {"full_name": "IMA GEORGIA SAMPLE",
                                                "date_of_birth": "11/05/1987"})
    assert match["status"] == "fail" and match["impact"] == "decline"
    assert decide([match])[0] == "declined"
    assert rows["full_name"]["status"] == "mismatch"
    assert rows["date_of_birth"]["status"] == "mismatch"


def test_junk_name_found_elsewhere_on_front_becomes_a_match(monkeypatch):
    rows, match = run_consistency(monkeypatch, {"full_name": "om"},
                                  views=["DL D1234567\nDOE\nJANE QUINN"])
    assert rows["full_name"]["status"] == "match"
    assert rows["full_name"]["method"] == "found_on_front"
    assert match["status"] == "pass"


def test_junk_name_not_on_front_stays_unavailable(monkeypatch):
    rows, match = run_consistency(monkeypatch, {"full_name": "om"}, views=["NOTHING"])
    assert rows["full_name"]["status"] == "unavailable"
    assert rows["full_name"]["method"] == "screened"
    assert match["status"] == "warn" and match["impact"] == "review"


def test_single_descriptor_mismatch_does_not_need_review(monkeypatch):
    rows, match = run_consistency(monkeypatch, {"weight": "174"})
    assert rows["weight"]["status"] == "mismatch"
    assert (match["status"], match["impact"]) == ("warn", "none")


def test_descriptor_mismatch_still_counts_towards_a_decline(monkeypatch):
    _rows, match = run_consistency(monkeypatch, {"weight": "174",
                                                 "date_of_birth": "11/05/1987"})
    assert match["impact"] == "decline"


def test_single_identity_mismatch_still_needs_review(monkeypatch):
    _rows, match = run_consistency(monkeypatch, {"date_of_birth": "11/05/1987"})
    assert (match["status"], match["impact"]) == ("fail", "review")


def test_lookalike_licence_number_is_a_match(monkeypatch):
    rows, match = run_consistency(monkeypatch, {"license_number": "01234567"})
    assert rows["license_number"]["status"] == "match"
    assert rows["license_number"]["method"] == "lookalike"
    assert match["status"] == "pass"


# -- MRZ search gate -------------------------------------------------------------


def run_mrz(monkeypatch, state, configured=None):
    """Run the MRZ step for a card from ``state``; return (searched, check)."""
    from types import SimpleNamespace

    import idv.mrz

    calls = []
    monkeypatch.setattr(idv.mrz, "read_mrz", lambda path, today=None: calls.append(path))
    if configured is None:
        monkeypatch.delenv("IDV_MRZ_STATES", raising=False)
    else:
        monkeypatch.setenv("IDV_MRZ_STATES", configured)
    report = None
    if state is not None:
        issuer = SimpleNamespace(abbreviation=state) if state != "unknown" else None
        report = SimpleNamespace(snapshot=SimpleNamespace(issuer=issuer))
    store = SimpleNamespace(image_path=lambda _sid, _kind: "back.png")
    checks: list[dict] = []
    out = pipeline._mrz(store, "sid", report, checks)
    assert out["present"] is False
    assert [c["id"] for c in checks] == ["mrz_read"]
    assert checks[0]["status"] == "skipped"
    return bool(calls), checks[0]


@pytest.mark.parametrize("state", ["SD", "CA", "AZ", "TX"])
def test_mrz_is_not_searched_for_states_without_enhanced_licences(monkeypatch, state):
    searched, row = run_mrz(monkeypatch, state)
    assert not searched
    assert row["data"] == {"searched": False, "issuer_state": state}
    assert state in row["detail"]


@pytest.mark.parametrize("state", ["MI", "MN", "NY", "VT", "WA"])
def test_mrz_is_searched_for_enhanced_licence_states(monkeypatch, state):
    assert run_mrz(monkeypatch, state)[0]


@pytest.mark.parametrize("state", [None, "unknown"])
def test_mrz_is_searched_when_the_issuer_is_not_known(monkeypatch, state):
    # No barcode, or a barcode from an issuer we cannot name: nothing rules an MRZ out.
    assert run_mrz(monkeypatch, state)[0]


def test_mrz_states_setting_replaces_the_list(monkeypatch):
    assert run_mrz(monkeypatch, "CA", configured="all")[0]
    assert run_mrz(monkeypatch, "OH", configured="oh, wa")[0]
    assert not run_mrz(monkeypatch, "NY", configured="OH,WA")[0]
