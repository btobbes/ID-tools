from datetime import datetime, timedelta, timezone

import pytest

from aamva_pdf417.barcode import DecodeError
from idv import pipeline
from tests.idv_helpers import (
    CA_FRONT, MARK_FRONT, MARK_SELFIE, MARK_TURN, accept_consent, bearer, capture_all,
    card_back_png, close_env, completed_session, create_session, make_env, payload,
    textured_png, upload, wait_completed,
)

# starlette's TestClient warns that it wants httpx2; that is the environment, not idv.
pytestmark = pytest.mark.filterwarnings("ignore:Using `httpx` with `starlette.testclient`")

VALID_PAYLOAD = payload()
EXPIRED_PAYLOAD = payload(overrides={"DBD": "01012016", "DBA": "01012020"})


@pytest.fixture(scope="module")
def back_png(tmp_path_factory):
    return card_back_png(VALID_PAYLOAD, tmp_path_factory.mktemp("back"))


@pytest.fixture(scope="module")
def expired_back_png(tmp_path_factory):
    return card_back_png(EXPIRED_PAYLOAD, tmp_path_factory.mktemp("expired"))


@pytest.fixture
def env(tmp_path, monkeypatch):
    env = make_env(tmp_path, monkeypatch)
    yield env
    close_env(env)


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]


def login(env):
    response = env.client.post("/admin/api/login",
                               json={"password": env.settings.admin_password})
    assert response.status_code == 200, response.text
    return response


def result(env, session_id):
    response = env.client.get(f"/v1/sessions/{session_id}", headers=env.api)
    assert response.status_code == 200, response.text
    return response.json()


# -- auth ---------------------------------------------------------------------


def test_server_api_rejects_missing_and_wrong_keys(env):
    assert_error(env.client.post("/v1/sessions", json={}), 401, "unauthorized")
    assert_error(env.client.post("/v1/sessions", json={}, headers=bearer("sk_test_wrong")),
                 401, "unauthorized")
    assert_error(env.client.get("/v1/sessions", headers={"Authorization": "Basic x"}),
                 401, "unauthorized")


def test_capture_api_rejects_bad_client_token(env):
    assert_error(env.client.get("/capture/v1/session"), 401, "unauthorized")
    assert_error(env.client.get("/capture/v1/session", headers=bearer("vct_nope")),
                 401, "unauthorized")
    # The secret key is not a client token either.
    assert_error(env.client.get("/capture/v1/session", headers=env.api), 401, "unauthorized")


def test_capture_token_cannot_reach_server_or_admin_api(env):
    created = create_session(env)
    token = bearer(created["client_token"])
    assert_error(env.client.post("/v1/sessions", json={}, headers=token), 401, "unauthorized")
    assert_error(env.client.get(f"/v1/sessions/{created['id']}", headers=token),
                 401, "unauthorized")
    assert_error(env.client.post(f"/v1/sessions/{created['id']}/redact", headers=token),
                 401, "unauthorized")
    assert_error(env.client.get("/admin/api/sessions", headers=token), 401, "unauthorized")
    assert_error(env.client.get(f"/admin/api/sessions/{created['id']}", headers=token),
                 401, "unauthorized")


# -- server API -----------------------------------------------------------------


def test_create_session_shape(env):
    before = datetime.now(timezone.utc)
    body = create_session(env, reference_id="user_123", metadata={"plan": "pro"})
    assert set(body) == {"id", "object", "status", "client_token", "url", "expires_at"}
    assert body["id"].startswith("vs_")
    assert body["object"] == "verification_session"
    assert body["status"] == "created"
    assert body["client_token"].startswith("vct_")
    assert body["url"] == f"{env.settings.base_url}/verify?token={body['client_token']}"
    expires = datetime.strptime(body["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc)
    assert timedelta(hours=23) < expires - before <= timedelta(hours=24, seconds=5)

    full = result(env, body["id"])
    assert full["reference_id"] == "user_123" and full["metadata"] == {"plan": "pro"}
    assert full["status"] == "created" and full["decision"] is None
    assert full["events"][0]["type"] == "session.created"
    listed = env.client.get("/v1/sessions", headers=env.api).json()
    assert listed["total"] == 1 and listed["items"][0]["id"] == body["id"]


def test_create_session_validates_body(env):
    assert_error(env.client.post("/v1/sessions", json={"redirect_url": "javascript:alert(1)"},
                                 headers=env.api), 400, "invalid_request")
    assert_error(env.client.post("/v1/sessions", json={"metadata": [1, 2]}, headers=env.api),
                 400, "invalid_request")
    assert_error(env.client.post("/v1/sessions", content=b"{not json", headers=env.api),
                 400, "invalid_request")
    assert_error(env.client.get("/v1/sessions/vs_doesnotexist", headers=env.api),
                 404, "not_found")


# -- capture API ------------------------------------------------------------------


def test_capture_session_shape_and_consent(env):
    created = create_session(env, redirect_url="https://shop.example/done")
    token = bearer(created["client_token"])
    body = env.client.get("/capture/v1/session", headers=token).json()
    assert set(body) == {"id", "status", "consent", "steps", "liveness_challenge",
                         "redirect_url"}
    assert body["id"] == created["id"] and body["status"] == "created"
    assert body["consent"]["required"] is True and body["consent"]["accepted"] is False
    assert body["consent"]["text_version"] == "2026-11" and body["consent"]["text"]
    assert set(body["steps"]) == {"front", "back", "selfie", "selfie_turn"}
    for step in body["steps"].values():
        assert step == {"captured": False, "attempts": 0, "attempts_left": 4}
    assert body["liveness_challenge"] in {"left", "right"}
    assert body["redirect_url"] == "https://shop.example/done"

    assert_error(env.client.post("/capture/v1/consent", headers=token,
                                 json={"accepted": False}), 400, "consent_required")
    accept_consent(env, created["client_token"])
    after = env.client.get("/capture/v1/session", headers=token).json()
    assert after["consent"]["accepted"] is True and after["status"] == "in_progress"


def test_upload_before_consent_is_403(env):
    token = create_session(env)["client_token"]
    assert_error(upload(env, token, "front", textured_png(marker=MARK_FRONT)),
                 403, "consent_required")


def test_unknown_image_kind_is_404(env):
    token = create_session(env)["client_token"]
    accept_consent(env, token)
    assert_error(upload(env, token, "passport", textured_png()), 404, "not_found")


def test_unreadable_upload_is_rejected_with_unreadable_image(env):
    token = create_session(env)["client_token"]
    accept_consent(env, token)
    body = upload(env, token, "front", b"this is not an image").json()
    assert body["accepted"] is False
    assert body["kind"] == "front" and body["attempt"] == 1 and body["attempts_left"] == 3
    assert [i["code"] for i in body["issues"]] == ["unreadable_image"]


def test_small_image_is_too_small(env):
    token = create_session(env)["client_token"]
    accept_consent(env, token)
    body = upload(env, token, "front", textured_png(400, 300, marker=MARK_FRONT)).json()
    assert body["accepted"] is False
    assert [i["code"] for i in body["issues"]] == ["too_small"]
    assert all(i["message"] for i in body["issues"])


def test_attempts_count_down_and_last_attempt_is_force_accepted(env):
    token = create_session(env)["client_token"]
    accept_consent(env, token)
    small = textured_png(400, 300, marker=MARK_FRONT)
    seen = [upload(env, token, "front", small).json() for _ in range(4)]
    assert [b["attempt"] for b in seen] == [1, 2, 3, 4]
    assert [b["attempts_left"] for b in seen] == [3, 2, 1, 0]
    assert [b["accepted"] for b in seen] == [False, False, False, True]
    assert [i["code"] for i in seen[-1]["issues"]] == ["too_small"]  # still listed
    step = env.client.get("/capture/v1/session", headers=bearer(token)).json()["steps"]["front"]
    assert step == {"captured": True, "attempts": 4, "attempts_left": 0}


def test_selfie_without_a_face_is_rejected(env):
    token = create_session(env)["client_token"]
    accept_consent(env, token)
    body = upload(env, token, "selfie", textured_png(marker=99)).json()
    assert body["accepted"] is False
    assert "no_face" in [i["code"] for i in body["issues"]]


def test_turn_in_wrong_direction_is_rejected_at_capture(env):
    token = create_session(env)["client_token"]
    accept_consent(env, token)
    challenge = env.client.get("/capture/v1/session", headers=bearer(token)).json()[
        "liveness_challenge"]
    env.faces.set_challenge("right" if challenge == "left" else "left")
    body = upload(env, token, "selfie_turn", textured_png(marker=MARK_TURN)).json()
    assert [i["code"] for i in body["issues"]] == ["head_not_turned"]
    # The same photo chosen from files may be mirrored, so it is accepted.
    body = upload(env, token, "selfie_turn", textured_png(marker=MARK_TURN),
                  source="upload").json()
    assert body["accepted"] is True and body["issues"] == []


def test_generated_pdf417_back_is_accepted_first_try(env, back_png):
    token = create_session(env)["client_token"]
    accept_consent(env, token)
    body = upload(env, token, "back", back_png).json()
    assert body == {"accepted": True, "kind": "back", "attempt": 1, "attempts_left": 3,
                    "issues": []}


def test_back_without_barcode_asks_for_retake(env):
    token = create_session(env)["client_token"]
    accept_consent(env, token)
    body = upload(env, token, "back", textured_png()).json()
    assert body["accepted"] is False
    assert [i["code"] for i in body["issues"]] == ["barcode_not_found"]


def test_expired_link_cannot_upload(env):
    created = create_session(env)
    token = created["client_token"]
    accept_consent(env, token)
    env.store.update_session(created["id"], expires_at="2000-01-01T00:00:00Z")
    assert env.client.get("/capture/v1/session", headers=bearer(token)).json()[
        "status"] == "expired"
    assert_error(upload(env, token, "front", textured_png(marker=MARK_FRONT)),
                 401, "session_expired")
    assert_error(env.client.post("/capture/v1/submit", headers=bearer(token)),
                 401, "session_expired")


def test_concurrent_uploads_to_different_steps_both_stick(env, monkeypatch):
    import threading

    import idv.app as app_module

    token = create_session(env)["client_token"]
    accept_consent(env, token)
    real_prepare = app_module.prepare_image
    barrier = threading.Barrier(2, timeout=5)

    def prepare_in_lockstep(raw):
        prepared = real_prepare(raw)
        barrier.wait()  # both requests have read the session before either writes
        return prepared

    monkeypatch.setattr(app_module, "prepare_image", prepare_in_lockstep)
    answers = {}

    def send(kind, marker):
        answers[kind] = upload(env, token, kind, textured_png(marker=marker)).json()

    threads = [threading.Thread(target=send, args=args)
               for args in (("front", MARK_FRONT), ("selfie", MARK_SELFIE))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)
    assert answers["front"]["accepted"] and answers["selfie"]["accepted"]
    steps = env.client.get("/capture/v1/session", headers=bearer(token)).json()["steps"]
    assert steps["front"]["captured"] is True
    assert steps["selfie"]["captured"] is True


@pytest.mark.parametrize("case", ["missing_file_field", "bad_query_param", "unknown_route"])
def test_framework_errors_use_the_contract_envelope(env, case):
    token = create_session(env)["client_token"]
    accept_consent(env, token)
    if case == "missing_file_field":
        response = env.client.post("/capture/v1/images/front", headers=bearer(token),
                                   files={"photo": ("a.png", textured_png(), "image/png")})
    elif case == "bad_query_param":
        response = env.client.get("/v1/sessions", params={"limit": "ten"}, headers=env.api)
    else:
        response = env.client.get("/v1/no-such-endpoint", headers=env.api)
    assert 400 <= response.status_code < 500
    body = response.json()
    assert set(body) == {"error"} and {"code", "message"} <= set(body["error"])


def test_submit_with_missing_photos_is_incomplete(env):
    token = create_session(env)["client_token"]
    accept_consent(env, token)
    upload(env, token, "front", textured_png(marker=MARK_FRONT))
    response = env.client.post("/capture/v1/submit", headers=bearer(token))
    assert_error(response, 400, "incomplete")
    assert "back" in response.json()["error"]["message"]
    assert "front" not in response.json()["error"]["message"]


# -- full pipeline ------------------------------------------------------------------


def test_happy_path_completes_with_decision_and_uses_the_upload_payload(
        env, back_png, monkeypatch):
    decode_calls = []

    def no_second_decode(path, **kwargs):
        decode_calls.append(path)
        raise DecodeError("the pipeline should use the payload read at upload")

    created = create_session(env, reference_id="user_1")
    token = created["client_token"]
    capture_all(env, token, back_png)
    monkeypatch.setattr(pipeline, "decode_barcode", no_second_decode)
    response = env.client.post("/capture/v1/submit", headers=bearer(token))
    assert response.status_code == 202 and response.json() == {"status": "processing"}
    wait_completed(env, token)
    status = env.client.get("/capture/v1/status", headers=bearer(token)).json()
    assert status == {"status": "completed", "redirect_url": None}

    body = result(env, created["id"])
    assert decode_calls == []
    assert body["status"] == "completed"
    assert body["decision_source"] == "auto"
    checks = {c["id"]: c for c in body["checks"]}
    for check_id in ("barcode_read", "aamva_structure", "document_expiry", "face_match",
                     "liveness"):
        assert check_id in checks, check_id
    assert "front_barcode_match" in checks or "front_text_read" in checks
    assert checks["barcode_read"]["status"] == "pass"
    assert checks["barcode_read"]["detail"] == f"PDF417 decoded, {len(VALID_PAYLOAD)} bytes."
    assert body["aamva"]["header"]["iin"] == "636014"
    assert body["document"]["field_source"] == "barcode"
    assert body["document"]["fields"]["document_number"] == "D1234567"
    assert body["document"]["issuer"] == {"iin": "636014", "state": "CA",
                                          "name": "California", "country": "USA"}
    assert body["document"]["type"] == "drivers_license"
    assert body["document"]["expired"] is False
    assert body["face"]["similarity"] == pytest.approx(1.0)
    assert body["face"]["liveness"]["passed"] is True
    assert all(body["images"][name] for name in
               ("front", "back", "selfie", "selfie_turn", "front_face", "selfie_face"))
    failing = [c for c in body["checks"] if c["status"] in {"fail", "error", "warn"}
               and c["impact"] != "none"]
    assert body["decision"] == "approved", failing
    assert body["reasons"] == []
    assert body["consent"]["text_version"] == "2026-11"
    assert [e["type"] for e in body["events"]].count("session.completed") == 1


def test_expired_document_is_declined(env, expired_back_png):
    env.front["fields"] = {**CA_FRONT, "issue_date": "01/01/2016",
                           "expiration_date": "01/01/2020"}
    created = completed_session(env, expired_back_png)
    body = result(env, created["id"])
    checks = {c["id"]: c for c in body["checks"]}
    assert checks["document_expiry"]["status"] == "fail"
    assert body["document"]["expired"] is True
    assert body["decision"] == "declined"
    assert body["reasons"][0]["severity"] == "fail"
    assert "document_expiry" in [r["code"] for r in body["reasons"]]


def test_same_document_under_another_reference_needs_review(env, back_png):
    first = completed_session(env, back_png, reference_id="alice")
    again = completed_session(env, back_png, reference_id="alice")
    other = completed_session(env, back_png, reference_id="mallory")
    checks = lambda sid: {c["id"]: c for c in result(env, sid)["checks"]}  # noqa: E731
    assert checks(first["id"])["duplicate_document"]["status"] == "pass"
    assert checks(again["id"])["duplicate_document"]["status"] == "pass"
    duplicate = checks(other["id"])["duplicate_document"]
    assert duplicate["status"] == "warn" and duplicate["impact"] == "review"
    assert set(duplicate["data"]["sessions"]) == {first["id"], again["id"]}
    assert result(env, other["id"])["decision"] == "needs_review"


def test_second_submit_is_idempotent(env, back_png):
    created = create_session(env)
    token = created["client_token"]
    capture_all(env, token, back_png)
    first = env.client.post("/capture/v1/submit", headers=bearer(token))
    second = env.client.post("/capture/v1/submit", headers=bearer(token))
    assert first.status_code == second.status_code == 202
    assert second.json()["status"] in {"processing", "completed"}
    wait_completed(env, token)
    third = env.client.post("/capture/v1/submit", headers=bearer(token))
    assert third.status_code == 202 and third.json() == {"status": "completed"}
    events = [e["type"] for e in result(env, created["id"])["events"]]
    assert events.count("session.submitted") == 1
    assert events.count("session.completed") == 1
    # The session is closed to further uploads.
    assert_error(upload(env, token, "front", textured_png(marker=MARK_FRONT)),
                 409, "session_closed")


# -- admin API ------------------------------------------------------------------------


def test_admin_auth(env):
    assert_error(env.client.get("/admin/api/me"), 401, "unauthorized")
    assert_error(env.client.get("/admin/api/sessions"), 401, "unauthorized")
    assert_error(env.client.post("/admin/api/login", json={"password": "wrong"}),
                 401, "unauthorized")
    assert "idv_admin" not in env.client.cookies

    response = login(env)
    assert response.json() == {"authenticated": True, "reviewer": "admin"}
    cookie_header = response.headers["set-cookie"].lower()
    assert "idv_admin=" in cookie_header and "httponly" in cookie_header
    assert "samesite=strict" in cookie_header
    assert env.client.get("/admin/api/me").json() == {"authenticated": True,
                                                      "reviewer": "admin"}
    env.client.post("/admin/api/logout")
    assert_error(env.client.get("/admin/api/me"), 401, "unauthorized")


def test_admin_list_counts_review_and_conflicts(env, back_png):
    pending = create_session(env, reference_id="pending")
    done = completed_session(env, back_png, reference_id="done")
    login(env)

    listing = env.client.get("/admin/api/sessions").json()
    assert listing["total"] == 2
    assert set(listing["counts"]) == {"needs_review", "approved", "declined", "in_progress",
                                      "all"}
    assert listing["counts"]["all"] == 2 and listing["counts"]["in_progress"] == 1
    summary = next(item for item in listing["items"] if item["id"] == done["id"])
    assert set(summary) == {"id", "reference_id", "status", "decision", "decision_source",
                            "created_at", "completed_at", "name", "state",
                            "document_number_masked", "fail_count", "warn_count",
                            "face_similarity"}
    assert summary["name"] == "JANE DOE"
    assert summary["document_number_masked"] == "****4567"
    found = env.client.get("/admin/api/sessions", params={"q": "JANE"}).json()
    assert [item["id"] for item in found["items"]] == [done["id"]]

    review = f"/admin/api/sessions/{done['id']}/review"
    assert_error(env.client.post(review, json={"decision": "declined"}),
                 400, "invalid_request")
    assert_error(env.client.post(review, json={"decision": "maybe", "note": "x"}),
                 400, "invalid_request")
    response = env.client.post(review, json={"decision": "declined", "note": "photo is a print"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["decision"] == "declined" and body["decision_source"] == "manual"
    assert body["reviews"][-1]["note"] == "photo is a print"
    assert body["reviews"][-1]["reviewer"] == "admin"
    assert "session.reviewed" in [e["type"] for e in body["events"]]
    approve = env.client.post(review, json={"decision": "approved"})
    assert approve.status_code == 200 and approve.json()["decision"] == "approved"

    assert_error(env.client.post(f"/admin/api/sessions/{pending['id']}/review",
                                 json={"decision": "approved"}), 409, "not_reviewable")
    assert_error(env.client.post("/admin/api/sessions/vs_nosuch/review",
                                 json={"decision": "approved"}), 404, "not_found")


def test_admin_images_and_redaction(env, back_png):
    done = completed_session(env, back_png, reference_id="to_redact")
    login(env)
    base = f"/admin/api/sessions/{done['id']}"

    image = env.client.get(f"{base}/images/front")
    assert image.status_code == 200 and image.content[:4] == b"\x89PNG"
    assert env.client.get(f"{base}/images/selfie_face").status_code == 200
    assert_error(env.client.get(f"{base}/images/passport"), 404, "not_found")
    traversal = env.client.get(f"{base}/images/..%2Fidv.sqlite3")
    assert traversal.status_code == 404 and b"SQLite" not in traversal.content
    before = env.client.get(base).json()
    decision = before["decision"]
    assert decision is not None

    redacted = env.client.post(f"/v1/sessions/{done['id']}/redact", headers=env.api)
    assert redacted.status_code == 200, redacted.text
    body = redacted.json()
    assert body["status"] == "redacted"
    assert body["decision"] == decision and body["decision_source"] == "auto"
    assert body["reference_id"] == "to_redact"
    assert not any(body["images"].values())
    assert body["document"] is None and body["comparison"] == [] and body["face"] is None
    assert body["aamva"] is None
    assert set(body["consent"]) == {"accepted_at", "text_version"}  # no ip or user agent
    assert [c["id"] for c in body["checks"]] == [c["id"] for c in before["checks"]]
    assert all(c["detail"] == "" and c["data"] == {} for c in body["checks"])
    assert "session.redacted" in [e["type"] for e in body["events"]]
    assert not (env.settings.data_dir / "sessions" / done["id"]).exists()
    assert_error(env.client.get(f"{base}/images/front"), 404, "not_found")

    summary = env.client.get("/admin/api/sessions").json()["items"][0]
    assert summary["name"] is None and summary["document_number_masked"] is None
    assert summary["face_similarity"] is None
    assert env.client.get("/admin/api/sessions", params={"q": "JANE"}).json()["total"] == 0
    # The capture app just sees a finished session.
    status = env.client.get("/capture/v1/status", headers=bearer(done["client_token"]))
    assert status.json()["status"] == "completed"


# -- headers ----------------------------------------------------------------------------


def test_security_headers(env):
    admin = env.client.get("/admin")
    assert admin.status_code == 200
    assert admin.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in admin.headers["Content-Security-Policy"]

    verify = env.client.get("/verify")
    assert verify.status_code == 200
    assert "X-Frame-Options" not in verify.headers
    assert "frame-ancestors" not in verify.headers.get("Content-Security-Policy", "")
    assert verify.headers["X-Content-Type-Options"] == "nosniff"

    api = env.client.post("/v1/sessions", json={}, headers=env.api)
    assert api.headers["Cache-Control"] == "no-store"
    error = env.client.get("/admin/api/me")
    assert error.headers["X-Frame-Options"] == "DENY"
    assert error.headers["Cache-Control"] == "no-store"
