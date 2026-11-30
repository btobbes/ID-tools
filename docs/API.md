# IDV API contract

This is the contract between the three parts of the product: the customer's
server, the hosted capture app (the iframe), and the admin portal. All paths
are relative to the server's base URL. All bodies are JSON unless stated.
Timestamps are ISO 8601 UTC strings. Errors are
`{"error": {"code": "...", "message": "..."}}` with a 4xx or 5xx status.

## 1. Server API (customer backend to IDV)

Auth: `Authorization: Bearer <secret key>` (`sk_...`). Never ship this key to a
browser.

### POST /v1/sessions

Body (all optional): `{"reference_id": "user_123", "metadata": {...},
"redirect_url": "https://...", "webhook_url": "https://..."}`

Response 201:

```json
{
  "id": "vs_3f9c...",
  "object": "verification_session",
  "status": "created",
  "client_token": "vct_...",
  "url": "https://idv.example/verify?token=vct_...",
  "expires_at": "2026-12-01T10:00:00Z"
}
```

`url` is what goes in the iframe `src`. `client_token` is scoped to this one
session and can only upload captures and read capture status.

### GET /v1/sessions/{id}

Returns the session result object (section 5).

### GET /v1/sessions?limit=&offset=&status=&decision=

`{"items": [<summary>], "total": n}`.

### POST /v1/sessions/{id}/redact

Deletes the stored images and personal fields, keeps the decision and audit
trail. Returns the redacted result object.

## 2. Capture API (the iframe app to IDV)

Auth: `Authorization: Bearer <client_token>`.

### GET /capture/v1/session

```json
{
  "id": "vs_...",
  "status": "created | in_progress | processing | completed | expired",
  "consent": {"required": true, "accepted": false, "text_version": "2026-11", "text": "..."},
  "steps": {
    "front":       {"captured": false, "attempts": 0, "attempts_left": 4},
    "back":        {"captured": false, "attempts": 0, "attempts_left": 4},
    "selfie":      {"captured": false, "attempts": 0, "attempts_left": 4},
    "selfie_turn": {"captured": false, "attempts": 0, "attempts_left": 4}
  },
  "liveness_challenge": "left | right",
  "redirect_url": null
}
```

`liveness_challenge` is the direction the user must turn their head for the
second selfie frame (`selfie_turn`). "left" means the user's own left.

### POST /capture/v1/consent

Body `{"accepted": true, "text_version": "2026-11"}`. Response `{"accepted": true}`.
Image uploads return 403 `consent_required` until this is done.

### POST /capture/v1/images/{kind}

`kind` is `front`, `back`, `selfie` or `selfie_turn`. Multipart form with:

- `file`: JPEG or PNG, at most 12 MB
- `source`: `camera` or `upload`

The server runs fast pre-checks and answers 200:

```json
{
  "accepted": true,
  "kind": "back",
  "attempt": 1,
  "attempts_left": 3,
  "issues": [{"code": "barcode_not_found", "message": "We couldn't read the barcode. Fill the frame with the back of the card and avoid glare."}]
}
```

When `accepted` is false the user should retake. When `attempts_left` reaches 0
the server accepts the last image anyway (`accepted: true`, issues still
listed) so a user is never stuck; the problem is then flagged for review.

Issue codes: `too_small`, `too_blurry`, `too_dark`, `too_bright`,
`no_face`, `multiple_faces`, `face_too_small`, `barcode_not_found`,
`head_not_straight`, `head_not_turned`, `unreadable_image`.

### POST /capture/v1/submit

Requires front, back, selfie and selfie_turn. Response 202
`{"status": "processing"}`. Processing runs in the background.

### GET /capture/v1/status

`{"status": "created | in_progress | processing | completed | expired", "redirect_url": null}`. The end user is
never shown the decision or the reasons; that goes to the customer's server.

## 3. Embedding

```html
<script src="https://idv.example/embed.js"></script>
<script>
  const flow = IDV.open({
    url: sessionUrlFromYourServer,      // the `url` from POST /v1/sessions
    container: "#idv",                  // optional; omitted = full-screen modal
    onEvent: (e) => console.log(e.type),
    onComplete: (e) => { /* poll your own server for the decision */ }
  });
  // flow.close()
</script>
```

Or a plain iframe:

```html
<iframe src="SESSION_URL" allow="camera; microphone; fullscreen"
        style="width:100%;height:720px;border:0"></iframe>
```

The iframe posts messages to `window.parent`:

```json
{"source": "idv", "type": "idv.ready", "sessionId": "vs_..."}
```

Types: `idv.ready`, `idv.step` (with `step`: consent, front, back, selfie,
selfie_turn, review), `idv.submitted`, `idv.completed`, `idv.error` (with
`code`, `message`), `idv.closed`.

## 4. Admin API (the admin portal to IDV)

Auth: `POST /admin/api/login` `{"password": "..."}` sets an HttpOnly cookie.
`POST /admin/api/logout`. `GET /admin/api/me` returns `{"authenticated": true,
"reviewer": "admin"}` or 401.

- `GET /admin/api/sessions?status=&decision=&q=&limit=50&offset=0`
  returns `{"items": [<summary>], "total": n, "counts": {"needs_review": 3,
  "approved": 10, "declined": 2, "in_progress": 1, "all": 16}}`.
  `q` searches id, reference_id, name and document number.
  Summary: `{"id", "reference_id", "status", "decision", "decision_source",
  "created_at", "completed_at", "name", "state", "document_number_masked",
  "fail_count", "warn_count", "face_similarity"}`.
- `GET /admin/api/sessions/{id}` returns the result object (section 5).
- `GET /admin/api/sessions/{id}/images/{name}` returns the image bytes.
  `name`: `front`, `back`, `selfie`, `selfie_turn`, `front_face`, `selfie_face`.
- `POST /admin/api/sessions/{id}/review` `{"decision": "approved" | "declined",
  "note": "..."}` returns the updated result object. Sets
  `decision_source: "manual"` and fires the `session.reviewed` webhook.
- `POST /admin/api/sessions/{id}/redact` as in section 1.
- `POST /admin/api/sessions` `{"reference_id": "..."}` creates a test session and
  returns the same body as `POST /v1/sessions`.
- `GET /admin/api/settings` returns `{"api_key_masked", "webhook_url",
  "thresholds": {...}, "base_url"}`.

## 5. Session result object

```json
{
  "id": "vs_...",
  "object": "verification_session",
  "reference_id": "user_123",
  "metadata": {},
  "status": "created | in_progress | processing | completed | expired | redacted",
  "decision": "approved | declined | needs_review | null",
  "decision_source": "auto | manual | null",
  "reasons": [
    {"code": "front_barcode_mismatch", "severity": "fail | warn", "message": "Date of birth on the front does not match the barcode."}
  ],
  "created_at": "...", "submitted_at": "...", "completed_at": "...", "expires_at": "...",
  "document": {
    "type": "drivers_license | id_card | unknown",
    "issuer": {"iin": "636014", "state": "CA", "name": "California", "country": "USA"},
    "aamva_version": 10,
    "fields": {
      "first_name": "", "middle_name": "", "last_name": "",
      "date_of_birth": "1990-08-29", "issue_date": "2020-06-20", "expiration_date": "2025-06-20",
      "document_number": "", "street": "", "city": "", "state": "", "postal_code": "",
      "sex": "F", "height": "5'-06\"", "eye_color": "BRO", "hair_color": "BRO", "weight_lbs": "139",
      "real_id": true
    },
    "age": 36,
    "expired": false,
    "field_source": "barcode | ocr"
  },
  "checks": [
    {
      "id": "barcode_read",
      "group": "capture | barcode | aamva | consistency | document | face | liveness",
      "status": "pass | fail | warn | skipped | error",
      "title": "Barcode read",
      "detail": "PDF417 decoded, 271 bytes.",
      "data": {}
    }
  ],
  "comparison": [
    {"field": "date_of_birth", "front": "08/29/1990", "barcode": "08291990", "status": "match | mismatch | partial_match | low_confidence | unavailable", "front_confidence": 91.0, "method": "labelled | found_on_front"}
  ],
  "aamva": {
    "findings": [
      {"rule": "D.12.5.1-DBA-format", "element": "DBA", "severity": "fail | warn | info", "message": "...", "reference": "AAMVA 2020 Annex D, Table D.3"}
    ],
    "elements": [{"id": "DAQ", "name": "customer ID number", "value": "I1397863"}],
    "header": {"iin": "636014", "aamva_version": 10, "jurisdiction_version": 0, "entry_count": 1}
  },
  "mrz": {"present": false, "format": null, "fields": {}, "check_digits_valid": null},
  "face": {
    "match": true, "similarity": 0.62, "threshold": 0.363, "review_threshold": 0.30,
    "liveness": {"challenge": "left", "passed": true, "turn_frontal": 0.03, "turn_turned": 0.41, "required_turn": 0.28, "same_person": true, "same_person_similarity": 0.55}
  },
  "images": {"front": true, "back": true, "selfie": true, "selfie_turn": true, "front_face": true, "selfie_face": true},
  "consent": {"accepted_at": "...", "text_version": "2026-11", "ip": "...", "user_agent": "..."},
  "reviews": [{"decision": "approved", "note": "...", "reviewer": "admin", "created_at": "..."}],
  "events": [{"type": "session.created", "at": "...", "data": {}}]
}
```

## 6. Webhooks

`POST` to the session's `webhook_url` (or the default `IDV_WEBHOOK_URL`) with
body `{"id": "evt_...", "type": "session.completed | session.reviewed",
"created_at": "...", "data": {"session": <result object without events>}}`.

Header `IDV-Signature: t=<unix seconds>,v1=<hex>` where `v1` is
HMAC-SHA256 of `"<t>.<raw body>"` keyed with the webhook secret. Reject when
`t` is more than five minutes old. Delivery is attempted up to three times.
