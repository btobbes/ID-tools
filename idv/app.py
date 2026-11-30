"""HTTP API: server API, capture API for the iframe app, and admin API.

The contract is in docs/API.md.
"""

from __future__ import annotations

import hmac
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from aamva_pdf417.barcode import DecodeError, decode_barcode
from idv import face as facelib
from idv.config import CONSENT_TEXT_VERSION, Settings, load_settings
from idv.pipeline import process_session
from idv.quality import ImageRejected, Prepared, issue, prepare_image
from idv.store import DERIVED_IMAGES, IMAGE_KINDS, Store, iso, now
from idv.webhooks import deliver

log = logging.getLogger("idv")
STATIC = Path(__file__).parent / "static"
ADMIN_COOKIE = "idv_admin"
SELFIE_MIN_SHARPNESS = 12.0  # faces carry far less fine detail than printed cards
_CSP_APP = ("default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; "
            "style-src 'self' 'unsafe-inline'; connect-src 'self'; object-src 'none'; "
            "base-uri 'none'")


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        self.status, self.code, self.message = status, code, message


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    store = Store(settings.data_dir)
    workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="idv-pipeline")
    login_failures: dict[str, list[float]] = {}
    app = FastAPI(title="IDV", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings, app.state.store, app.state.workers = settings, store, workers

    @app.exception_handler(ApiError)
    async def api_error(_request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse({"error": {"code": exc.code, "message": exc.message}},
                            status_code=exc.status)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "error")
        return JSONResponse({"error": {"code": code, "message": str(exc.detail)}},
                            status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(part) for part in first.get("loc", ())[1:])
        message = f"{where}: {first.get('msg', 'invalid value')}" if where else "invalid request"
        return JSONResponse({"error": {"code": "invalid_request", "message": message}},
                            status_code=400)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        if path.startswith(("/admin", "/static/admin")):
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Content-Security-Policy"] = _CSP_APP + "; frame-ancestors 'none'"
        elif path.startswith(("/verify", "/static/capture")):
            # The capture app is meant to be framed by customers' sites.
            response.headers["Content-Security-Policy"] = _CSP_APP
            response.headers["Permissions-Policy"] = "camera=(self), microphone=()"
        if path.startswith(("/v1/", "/capture/", "/admin/api/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    # -- helpers -----------------------------------------------------------

    def public_result(session: dict[str, Any], *, events: bool = True) -> dict[str, Any]:
        result = session["result"] or {}
        images = {name: store.image_path(session["id"], name) is not None
                  for name in IMAGE_KINDS + DERIVED_IMAGES}
        body = {
            "id": session["id"], "object": "verification_session",
            "reference_id": session["reference_id"], "metadata": session["metadata"] or {},
            "status": effective_status(session), "decision": session["decision"],
            "decision_source": session["decision_source"],
            "reasons": result.get("reasons", []),
            "created_at": session["created_at"], "submitted_at": session["submitted_at"],
            "completed_at": session["completed_at"], "expires_at": session["expires_at"],
            "document": result.get("document"), "checks": result.get("checks", []),
            "comparison": result.get("comparison", []), "aamva": result.get("aamva"),
            "mrz": result.get("mrz"), "face": result.get("face"), "images": images,
            "consent": session["consent"], "reviews": store.reviews(session["id"]),
        }
        if events:
            body["events"] = store.events(session["id"])
        return body

    def effective_status(session: dict[str, Any]) -> str:
        if session["status"] in {"created", "in_progress"} and session["expires_at"] < iso():
            return "expired"
        return session["status"]

    def summary(session: dict[str, Any]) -> dict[str, Any]:
        number = session["doc_number"] or ""
        masked = ("*" * max(0, len(number) - 4) + number[-4:]) if number else None
        return {
            "id": session["id"], "reference_id": session["reference_id"],
            "status": effective_status(session), "decision": session["decision"],
            "decision_source": session["decision_source"],
            "created_at": session["created_at"], "completed_at": session["completed_at"],
            "name": session["name"], "state": session["state"],
            "document_number_masked": masked, "fail_count": session["fail_count"],
            "warn_count": session["warn_count"], "face_similarity": session["face_similarity"],
        }

    def new_session(body: dict[str, Any]) -> dict[str, Any]:
        for key in ("redirect_url", "webhook_url"):
            value = body.get(key)
            if value is not None and not str(value).startswith(("https://", "http://")):
                raise ApiError(400, "invalid_request", f"{key} must be an http(s) URL")
        metadata = body.get("metadata") or {}
        if not isinstance(metadata, dict):
            raise ApiError(400, "invalid_request", "metadata must be an object")
        reference = body.get("reference_id")
        session, token = store.create_session(
            reference_id=str(reference)[:200] if reference is not None else None,
            metadata=metadata, redirect_url=body.get("redirect_url"),
            webhook_url=body.get("webhook_url"), ttl_hours=settings.session_ttl_hours)
        return {"id": session["id"], "object": "verification_session", "status": "created",
                "client_token": token, "url": f"{settings.base_url}/verify?token={token}",
                "expires_at": session["expires_at"]}

    def bearer(request: Request) -> str:
        header = request.headers.get("authorization", "")
        return header[7:].strip() if header.lower().startswith("bearer ") else ""

    def require_api_key(request: Request) -> None:
        if not hmac.compare_digest(bearer(request).encode(), settings.api_key.encode()):
            raise ApiError(401, "unauthorized", "missing or invalid API key")

    def require_admin(request: Request) -> str:
        token = request.cookies.get(ADMIN_COOKIE, "")
        if not token or not store.admin_login_valid(token):
            raise ApiError(401, "unauthorized", "sign in required")
        return "admin"

    def capture_session(request: Request, *, writable: bool = False) -> dict[str, Any]:
        token = bearer(request)
        session = store.get_session_by_token(token) if token else None
        if session is None:
            raise ApiError(401, "unauthorized", "invalid session token")
        status = effective_status(session)
        if writable and status == "expired":
            raise ApiError(401, "session_expired", "this verification link has expired")
        if writable and status not in {"created", "in_progress"}:
            raise ApiError(409, "session_closed", "this verification was already submitted")
        return session

    def get_or_404(session_id: str) -> dict[str, Any]:
        session = store.get_session(session_id)
        if session is None:
            raise ApiError(404, "not_found", "no such session")
        return session

    def send_webhook(session_id: str, event_type: str) -> None:
        session = store.get_session(session_id)
        url = session and (session["webhook_url"] or settings.webhook_url)
        if not url:
            return
        deliver(url, settings.webhook_secret, event_type, public_result(session, events=False),
                on_done=lambda status: store.add_event(
                    session_id, "webhook.delivered", {"type": event_type, "status": status}))

    def run_pipeline(session_id: str) -> None:
        try:
            process_session(store, settings, session_id)
        except Exception:  # noqa: BLE001 - last resort, the pipeline already guards itself
            log.exception("processing %s failed", session_id)
            store.update_session(session_id, status="completed", decision="needs_review",
                                 decision_source="auto", completed_at=iso())
        send_webhook(session_id, "session.completed")

    def redact(session_id: str, actor: str) -> dict[str, Any]:
        session = get_or_404(session_id)
        store.delete_images(session_id)
        result = session["result"] or {}
        kept = {
            "reasons": [{"code": r["code"], "severity": r["severity"], "message": ""}
                        for r in result.get("reasons", [])],
            "checks": [{**c, "detail": "", "data": {}} for c in result.get("checks", [])],
            "document": None, "comparison": [], "aamva": None, "mrz": None, "face": None,
        }
        consent = session["consent"] and {
            key: session["consent"].get(key) for key in ("accepted_at", "text_version")}
        steps = {kind: {**step, "payload": None}
                 for kind, step in (session["steps"] or {}).items()}
        store.update_session(session_id, status="redacted", result=kept, consent=consent,
                             steps=steps, name=None, state=None, doc_number=None, doc_key=None,
                             reference_id=session["reference_id"], face_similarity=None)
        store.add_event(session_id, "session.redacted", {"by": actor})
        return public_result(get_or_404(session_id))

    def purge_expired() -> None:
        cutoff = now() - timedelta(days=settings.retention_days)
        for session_id in store.expired_for_retention(cutoff):
            redact(session_id, "retention")

    def retention_loop() -> None:
        while True:
            try:
                purge_expired()
            except Exception:  # noqa: BLE001
                log.exception("retention purge failed")
            time.sleep(6 * 3600)

    threading.Thread(target=retention_loop, daemon=True, name="idv-retention").start()
    stuck, _ = store.list_sessions(status="processing", limit=200)
    for session in stuck:  # a restart must not strand submitted sessions
        workers.submit(run_pipeline, session["id"])

    # -- pages ---------------------------------------------------------------

    def page(*parts: str) -> Response:
        path = STATIC.joinpath(*parts)
        if not path.is_file():
            raise ApiError(404, "not_found", "page not built")
        return FileResponse(path, headers={"Cache-Control": "no-cache"})

    @app.get("/")
    async def root() -> Response:
        return RedirectResponse("/demo" if settings.demo_enabled else "/admin")

    @app.get("/healthz")
    async def healthz() -> dict[str, Any]:
        return {"ok": True, "face_models": facelib.models_available()}

    @app.get("/verify")
    async def verify_page() -> Response:
        return page("capture", "index.html")

    @app.get("/embed.js")
    async def embed_js() -> Response:
        return page("embed.js")

    @app.get("/admin")
    @app.get("/admin/")
    async def admin_page() -> Response:
        return page("admin", "index.html")

    @app.get("/demo")
    async def demo_page() -> Response:
        if not settings.demo_enabled:
            raise ApiError(404, "not_found", "demo is disabled")
        return page("demo", "index.html")

    @app.post("/demo/session", status_code=201)
    async def demo_session() -> dict[str, Any]:
        if not settings.demo_enabled:
            raise ApiError(404, "not_found", "demo is disabled")
        return new_session({"reference_id": "demo_user"})

    # -- server API ----------------------------------------------------------

    async def json_body(request: Request) -> dict[str, Any]:
        if not await request.body():
            return {}
        try:
            body = await request.json()
        except ValueError as exc:
            raise ApiError(400, "invalid_request", "body is not valid JSON") from exc
        if not isinstance(body, dict):
            raise ApiError(400, "invalid_request", "body must be a JSON object")
        return body

    @app.post("/v1/sessions", status_code=201)
    async def create_session(request: Request) -> dict[str, Any]:
        require_api_key(request)
        return new_session(await json_body(request))

    @app.get("/v1/sessions")
    def list_sessions(request: Request, status: str | None = None,
                      decision: str | None = None, limit: int = 50,
                      offset: int = 0) -> dict[str, Any]:
        require_api_key(request)
        items, total = store.list_sessions(status=status, decision=decision,
                                           limit=limit, offset=offset)
        return {"items": [summary(item) for item in items], "total": total}

    @app.get("/v1/sessions/{session_id}")
    def get_session(session_id: str, request: Request) -> dict[str, Any]:
        require_api_key(request)
        return public_result(get_or_404(session_id))

    @app.post("/v1/sessions/{session_id}/redact")
    def redact_session(session_id: str, request: Request) -> dict[str, Any]:
        require_api_key(request)
        return redact(session_id, "api")

    # -- capture API ---------------------------------------------------------

    def steps_view(session: dict[str, Any]) -> dict[str, Any]:
        return {
            kind: {"captured": step["captured"], "attempts": step["attempts"],
                   "attempts_left": max(0, settings.max_attempts - step["attempts"])}
            for kind, step in session["steps"].items()
        }

    @app.get("/capture/v1/session")
    def capture_get(request: Request) -> dict[str, Any]:
        session = capture_session(request)
        consent = session["consent"] or {}
        return {
            "id": session["id"], "status": effective_status(session),
            "consent": {"required": True, "accepted": bool(consent.get("accepted_at")),
                        "text_version": CONSENT_TEXT_VERSION, "text": settings.consent_text},
            "steps": steps_view(session),
            "liveness_challenge": session["liveness_challenge"],
            "redirect_url": session["redirect_url"],
        }

    @app.post("/capture/v1/consent")
    async def capture_consent(request: Request) -> dict[str, Any]:
        session = capture_session(request, writable=True)
        body = await json_body(request)
        if body.get("accepted") is not True:
            raise ApiError(400, "consent_required", "consent must be accepted to continue")
        store.update_session(session["id"], status="in_progress", consent={
            "accepted_at": iso(),
            "text_version": str(body.get("text_version") or CONSENT_TEXT_VERSION),
            "text": settings.consent_text,
            "ip": request.client.host if request.client else None,
            "user_agent": request.headers.get("user-agent", "")[:300],
        })
        store.add_event(session["id"], "consent.accepted",
                        {"text_version": CONSENT_TEXT_VERSION})
        return {"accepted": True}

    def precheck(kind: str, prepared: Prepared, path: Path, session: dict[str, Any],
                 source: str) -> tuple[list[str], dict[str, Any]]:
        """Kind-specific checks. Returns issue codes and facts to keep on the step."""
        issues = list(prepared.issues)
        facts: dict[str, Any] = {}
        if kind == "back":
            try:
                facts["payload"] = decode_barcode(path)
            except DecodeError:
                issues.append("barcode_not_found")
            return issues, facts
        if kind.startswith("selfie") and "too_blurry" in issues \
                and prepared.metrics["sharpness"] >= SELFIE_MIN_SHARPNESS:
            issues.remove("too_blurry")
        try:
            faces = facelib.detect_faces(prepared.bgr)
        except facelib.FaceModelError:
            return issues, facts  # reported by the pipeline; do not block capture
        if not faces:
            return issues + ["no_face"], facts
        main = faces[0]
        facts["turn"] = round(main.turn, 3)
        if kind == "front":
            return issues, facts
        if len(faces) > 1 and faces[1].area > 0.4 * main.area:
            issues.append("multiple_faces")
        if main.box[3] < 0.2 * prepared.height:
            issues.append("face_too_small")
        if kind == "selfie" and abs(main.turn) > facelib.TURN_FRONTAL_MAX:
            issues.append("head_not_straight")
        if kind == "selfie_turn":
            signed = main.turn if session["liveness_challenge"] == "left" else -main.turn
            amount = abs(main.turn) if source == "upload" else signed
            if amount < facelib.TURN_REQUIRED_MIN:
                issues.append("head_not_turned")
        return issues, facts

    @app.post("/capture/v1/images/{kind}")
    def capture_image(kind: str, request: Request, file: UploadFile = File(...),
                      source: str = Form("camera")) -> dict[str, Any]:
        session = capture_session(request, writable=True)
        if kind not in IMAGE_KINDS:
            raise ApiError(404, "not_found", "unknown image kind")
        if not (session["consent"] or {}).get("accepted_at"):
            raise ApiError(403, "consent_required", "consent has not been recorded")
        step = session["steps"][kind]
        if step["attempts"] >= settings.max_attempts * 2:
            raise ApiError(429, "too_many_attempts", "too many uploads for this step")
        source = "upload" if source == "upload" else "camera"
        attempt = step["attempts"] + 1
        try:
            prepared = prepare_image(file.file.read(12 * 1024 * 1024 + 1))
        except ImageRejected as exc:
            store.update_step(session["id"], kind, {**step, "attempts": attempt})
            return {"accepted": False, "kind": kind, "attempt": attempt,
                    "attempts_left": max(0, settings.max_attempts - attempt),
                    "issues": [{**issue("unreadable_image"), "message": f"{exc}".capitalize()
                                + ". Please take the photo again."}]}
        path = store.save_image(session["id"], kind, prepared.data, prepared.suffix)
        issues, facts = precheck(kind, prepared, path, session, source)
        accepted = not issues or attempt >= settings.max_attempts
        store.update_step(session["id"], kind, {
            "captured": accepted, "attempts": attempt, "issues": issues, "source": source,
            "metrics": {**prepared.metrics, "width": prepared.width,
                        "height": prepared.height}, **facts,
        })
        store.add_event(session["id"], "image.uploaded",
                        {"kind": kind, "attempt": attempt, "accepted": accepted,
                         "issues": issues, "source": source})
        return {"accepted": accepted, "kind": kind, "attempt": attempt,
                "attempts_left": max(0, settings.max_attempts - attempt),
                "issues": [issue(code) for code in issues]}

    @app.post("/capture/v1/submit", status_code=202)
    def capture_submit(request: Request) -> dict[str, Any]:
        session = capture_session(request)
        if session["status"] in {"processing", "completed"}:
            return {"status": session["status"]}
        session = capture_session(request, writable=True)
        missing = [kind for kind, step in session["steps"].items() if not step["captured"]]
        if missing:
            raise ApiError(400, "incomplete", "missing photos: " + ", ".join(missing))
        if store.claim_for_processing(session["id"]):
            store.add_event(session["id"], "session.submitted")
            workers.submit(run_pipeline, session["id"])
        return {"status": "processing"}

    @app.get("/capture/v1/status")
    def capture_status(request: Request) -> dict[str, Any]:
        session = capture_session(request)
        status = effective_status(session)
        return {"status": "completed" if status == "redacted" else status,
                "redirect_url": session["redirect_url"]}

    # -- admin API -----------------------------------------------------------

    @app.post("/admin/api/login")
    async def admin_login(request: Request) -> Response:
        client = request.client.host if request.client else "?"
        recent = [t for t in login_failures.get(client, []) if time.time() - t < 600]
        if len(recent) >= 10:
            raise ApiError(429, "too_many_attempts", "too many failed sign-ins; wait 10 minutes")
        body = await json_body(request)
        supplied = str(body.get("password", ""))
        if not hmac.compare_digest(supplied.encode(), settings.admin_password.encode()):
            login_failures[client] = recent + [time.time()]
            raise ApiError(401, "unauthorized", "wrong password")
        login_failures.pop(client, None)
        response = JSONResponse({"authenticated": True, "reviewer": "admin"})
        response.set_cookie(ADMIN_COOKIE, store.create_admin_login(), httponly=True,
                            samesite="strict", secure=settings.secure_cookies,
                            max_age=12 * 3600, path="/")
        return response

    @app.post("/admin/api/logout")
    def admin_logout(request: Request) -> Response:
        token = request.cookies.get(ADMIN_COOKIE)
        if token:
            store.delete_admin_login(token)
        response = JSONResponse({"authenticated": False})
        response.delete_cookie(ADMIN_COOKIE, path="/")
        return response

    @app.get("/admin/api/me")
    def admin_me(request: Request) -> dict[str, Any]:
        return {"authenticated": True, "reviewer": require_admin(request)}

    @app.get("/admin/api/sessions")
    def admin_list(request: Request, status: str | None = None, decision: str | None = None,
                   q: str | None = None, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        require_admin(request)
        if status == "in_progress":
            items = [s for name in ("processing", "in_progress", "created")
                     for s in store.list_sessions(status=name, query=q, limit=200)[0]]
            items.sort(key=lambda s: s["created_at"], reverse=True)
            total, items = len(items), items[offset:offset + limit]
        else:
            items, total = store.list_sessions(status=status or None,
                                               decision=decision or None, query=q or None,
                                               limit=limit, offset=offset)
        return {"items": [summary(item) for item in items], "total": total,
                "counts": store.counts()}

    @app.post("/admin/api/sessions", status_code=201)
    async def admin_create(request: Request) -> dict[str, Any]:
        require_admin(request)
        return new_session(await json_body(request))

    @app.get("/admin/api/sessions/{session_id}")
    def admin_get(session_id: str, request: Request) -> dict[str, Any]:
        require_admin(request)
        return public_result(get_or_404(session_id))

    @app.get("/admin/api/sessions/{session_id}/images/{name}")
    def admin_image(session_id: str, name: str, request: Request) -> Response:
        require_admin(request)
        get_or_404(session_id)
        path = store.image_path(session_id, name)
        if path is None:
            raise ApiError(404, "not_found", "no such image")
        return FileResponse(path, headers={"Cache-Control": "private, no-store"})

    @app.post("/admin/api/sessions/{session_id}/review")
    async def admin_review(session_id: str, request: Request) -> dict[str, Any]:
        reviewer = require_admin(request)
        session = get_or_404(session_id)
        body = await json_body(request)
        decision = body.get("decision")
        note = str(body.get("note") or "").strip()[:2000]
        if decision not in {"approved", "declined"}:
            raise ApiError(400, "invalid_request", "decision must be approved or declined")
        if session["status"] != "completed":
            raise ApiError(409, "not_reviewable", "only completed sessions can be reviewed")
        if decision == "declined" and not note:
            raise ApiError(400, "invalid_request", "a note is required to decline")
        store.add_review(session_id, decision, note, reviewer)
        store.update_session(session_id, decision=decision, decision_source="manual")
        store.add_event(session_id, "session.reviewed",
                        {"decision": decision, "reviewer": reviewer})
        send_webhook(session_id, "session.reviewed")
        return public_result(get_or_404(session_id))

    @app.post("/admin/api/sessions/{session_id}/redact")
    def admin_redact(session_id: str, request: Request) -> dict[str, Any]:
        return redact(session_id, require_admin(request))

    @app.get("/admin/api/settings")
    def admin_settings(request: Request) -> dict[str, Any]:
        require_admin(request)
        key = settings.api_key
        return {"api_key_masked": key[:8] + "..." + key[-4:],
                "webhook_url": settings.webhook_url, "thresholds": settings.thresholds(),
                "base_url": settings.base_url, "face_models": facelib.models_available()}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
