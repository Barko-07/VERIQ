# VERIQ × Anjir Pay — integration guide

> Audience: the Anjir Pay backend and mobile teams.
> Status: sandbox-ready (test mode). Live automatic approval stays **off**; see §9.
> Everything here describes code that exists and is tested in this repository, unless it is marked *planned*.

## 1. Who does what

| Anjir Pay | VERIQ |
|---|---|
| Login, accounts, the user's phone number | Verification sessions and their lifecycle |
| Starting a verification for a user | Document capture, OCR/MRZ, document checks |
| Storing the user's KYC status and acting on it (limits, restrictions) | Face match, liveness, fraud signals |
| Notifying the user | Decision (approve / decline / review), manual review console |
| Its own AML records | Audit log, retention and erasure of images and personal data |

VERIQ never sees accounts or transactions. Anjir Pay never receives document images or biometrics: only the decision and reason codes.

## 2. Flow

```
App ─"Verify identity"─▶ Anjir Pay backend ──POST /v1/verification-sessions (secret key)──▶ VERIQ API
 ▲                              │◀────────── { id, verification_url, expires_at } ─────────────┘
 │  WebView opens verification_url (HTTPS, camera allowed, navigation allowlist)
 │  user: consent → document → face/liveness → "done" screen → navigates to redirect_url
 │                                                                                   VERIQ worker decides
 └── KYC status ◀── Anjir Pay backend ◀── signed webhook (no PII) ──┘
                         └── GET /v1/verification-sessions/{id} to confirm before acting
```

1. The backend creates a session with its **secret API key**. The key never goes to the app.
2. The app opens `verification_url` in a WebView. That URL holds a short-lived token for this one session (in the `#fragment`, so it never reaches a server log).
3. When the user finishes, the page navigates to the session's `redirect_url`. The app closes the WebView on that navigation. **This tells the app nothing about the result.**
4. The backend gets the result from the webhook and confirms it with a `GET` before changing the user's status.

## 3. Authentication and modes

- `Authorization: Bearer sk_test_…` or `sk_live_…`. Keys are created in the VERIQ console (owner role) and shown once.
- A key's mode decides everything: test keys only see test sessions, test webhooks and test deliveries; live keys only live ones.
- Test mode: SMS code is always `000000`, automatic approval is on (so you can see `approved`). Never ship a test key to production (audit T7).

## 4. API

Base URL: the VERIQ API host (sandbox URL is given separately). All bodies are JSON. Errors are `{"detail": "<code>"}` with a 4xx status.

### 4.1 Create a session

```http
POST /v1/verification-sessions
Authorization: Bearer sk_test_…
Idempotency-Key: anjir_user_10245_kyc_1
Content-Type: application/json

{
  "external_ref": "anjir_user_10245",
  "language": "uz",
  "redirect_url": "https://anjirpay.uz/kyc/done",
  "require_phone": false
}
```

| Field | Notes |
|---|---|
| `external_ref` | Your user id (max 200). Returned in every webhook. Use a pseudonymous id, not a phone number or name. |
| `language` | `uz`, `ru` or `en`. The page opens in it; the user can still switch. Optional. |
| `redirect_url` | `https://` URL the page navigates to when the user is done. The WebView intercepts it (§6). Optional. |
| `require_phone` | `false` for Anjir Pay: you already own the phone number check. Default `true`. |

Response `201`:

```json
{
  "id": "6f1c…",
  "status": "created",
  "env": "test",
  "client_token": "eyJ…",
  "verification_url": "https://verify.example/v/6f1c…?lang=uz#t=eyJ…",
  "expires_at": "2026-12-07T12:00:00Z",
  "language": "uz"
}
```

- The link works for **60 minutes**. After that the session becomes `expired`; create a new one.
- **Idempotency.** The same `Idempotency-Key` with the same body returns the same session (safe to retry on timeouts). The same key with a *different* body returns `409 idempotency_key_reused`. Parallel retries with one key all get the same session. Keys are per mode.

### 4.2 Read a session

```http
GET /v1/verification-sessions/{id}
```

Returns `status`, `decision`, `reasons`, `document_type`, `phone_verified`, `created_at`, `completed_at`, and the document data read from the MRZ (`document`). Images are never returned by this API. A session of another tenant or mode is `404`.

### 4.3 Other session calls

| Call | Use |
|---|---|
| `GET /v1/verification-sessions?status=review&limit=20` | List recent sessions |
| `POST /v1/verification-sessions/{id}/cancel` | The user abandoned it in your app. Only from `created`/`in_progress`; else `409`. |
| `DELETE /v1/verification-sessions/{id}/data` | Erasure request: deletes images and personal fields, keeps decision and reason codes. |

### 4.4 Webhook endpoints and deliveries

| Call | Use |
|---|---|
| `POST /v1/webhook-endpoints {"url": "https://…"}` | Register an endpoint (max 5 per mode). The response holds the signing `secret`, **shown once**. |
| `GET /v1/webhook-endpoints`, `DELETE /v1/webhook-endpoints/{id}` | Manage them |
| `GET /v1/webhook-deliveries?status=failed` | Deliveries of your endpoints: event id/type, session, attempts, last error, next attempt |
| `POST /v1/webhook-deliveries/{id}/retry` | Send a failed delivery again (same event id). Only `failed` ones; else `409`. |

## 5. Webhooks

### 5.1 Events

| `type` | When | `data.status` |
|---|---|---|
| `verification.completed` | A final decision exists | `approved`, `declined`, `resubmission_required` |
| `verification.review_required` | Checks were inconclusive; a VERIQ reviewer will decide. A `verification.completed` follows. | `review` |
| `verification.canceled` | You canceled the session | `canceled` |

Expiry sends no webhook: treat a session with no final event after `expires_at` as expired (confirm with `GET`).

```json
{
  "id": "evt_9b0c…",
  "type": "verification.completed",
  "created": 1796640000,
  "data": {
    "session_id": "6f1c…",
    "status": "approved",
    "decision": "approved",
    "reasons": [],
    "external_ref": "anjir_user_10245",
    "env": "live"
  }
}
```

No names, document numbers, phone numbers, images or biometric data are ever sent.

### 5.2 Verifying a webhook (required)

Headers: `Veriq-Signature: t=<unix seconds>,v1=<hex>` and `Veriq-Event-Id: evt_…`.
`v1 = HMAC-SHA256(secret, "<t>." + raw_body)`.

1. Compute the HMAC over the **raw** body bytes (before JSON parsing) and compare in constant time.
2. Reject if `|now − t| > 300` seconds (replay protection).
3. Drop the event if you already stored its `id` (deliveries are retried and can repeat).
4. Answer `2xx` within 5 seconds; do the work afterwards.
5. Before changing the user's KYC status, `GET` the session and act on that `status`. Events can arrive out of order (audit T9); the `GET` is the source of truth.

Python:

```python
import hmac, hashlib, time

def verify(secret: str, body: bytes, header: str, tolerance: int = 300) -> bool:
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        ts = int(parts["t"])
    except (ValueError, KeyError):
        return False
    if abs(time.time() - ts) > tolerance:
        return False
    mac = hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(mac, parts.get("v1", ""))
```

Node.js:

```js
const crypto = require("crypto");
function verify(secret, rawBody, header, tolerance = 300) {
  const parts = Object.fromEntries(header.split(",").map((p) => p.split("=", 2)));
  const ts = Number(parts.t);
  if (!Number.isInteger(ts) || Math.abs(Date.now() / 1000 - ts) > tolerance) return false;
  const mac = crypto.createHmac("sha256", secret).update(`${ts}.`).update(rawBody).digest("hex");
  const a = Buffer.from(mac), b = Buffer.from(parts.v1 || "");
  return a.length === b.length && crypto.timingSafeEqual(a, b);
}
```

### 5.3 Retries

Failed deliveries (non-2xx, timeout) are tried up to 8 times with growing gaps (30 s, 1 min, 2 min … 32 min; about 1 hour in total). After that the delivery is `failed`: it shows in `GET /v1/webhook-deliveries?status=failed` and can be replayed. Run a periodic reconciliation too: for sessions you started that have no final status after an hour, `GET` them.

## 6. Session lifecycle

```
created ─┬─▶ in_progress ─┬─▶ processing ─┬─▶ approved
         │                │               ├─▶ declined
         │                │               └─▶ review ─┬─▶ approved
         │                │                           ├─▶ declined
         │                │                           └─▶ resubmission_required
         └────────────────┴─▶ declined (all liveness attempts failed) | canceled | expired
```

| VERIQ status | Meaning for Anjir Pay | Final? |
|---|---|---|
| `created`, `in_progress` | User has the link / is going through it ("pending") | no |
| `processing` | Checks running (seconds to a minute) | no |
| `review` | A VERIQ reviewer decides ("manual_review") | no |
| `approved` | Identity verified | yes |
| `declined` | Rejected (reason codes say why) | yes |
| `resubmission_required` | Photos unusable; start a **new** session for the user | yes |
| `canceled` | You canceled it | yes |
| `expired` | Link not finished in 60 minutes | yes |

Every status change in VERIQ goes through one transition table with a compare-and-set, so racing requests (double submit, two reviewers, a retried job) can't produce two outcomes. Final statuses never change.

Common `reasons`: `face_mismatch`, `face_match_low_confidence`, `selfie_face_not_found`, `document_face_not_found`, `multiple_faces`, `mrz_not_found`, `mrz_checksum_failed`, `document_expired`, `document_type_mismatch`, `underage`, `document_sides_mismatch`, `liveness_failed`, `liveness_not_verified`, `manual_document_check`, `auto_approve_disabled`, `processing_error`, and document-fraud codes (see `docs/ANTI_FRAUD.md`). New codes may be added: treat unknown ones as informational.

## 7. WebView (Android and iOS)

The verification page is a mobile-first web page with a strict Content-Security-Policy. It needs the camera, HTTPS, and nothing from the app: **no JavaScript bridge**.

Rules for both platforms:
- Open only `verification_url` as returned by your backend. Never build it in the app.
- Allow navigation only to the VERIQ verify host. Intercept the `redirect_url` host: close the WebView and ask your backend for the status. Open nothing else (block or hand off to the system browser).
- Don't add a JavaScript interface / message handler; don't inject scripts.
- Allow camera only for the VERIQ origin. The app needs the OS camera permission first.
- Disable file access (`file://`) and mixed content.
- Handle the back button: confirm leaving, then close; the session can be resumed with the same link until it expires.
- The page itself shows "no internet connection" and retries; a 401 (expired link) shows "this link no longer works". Offer "start again" in your UI, which creates a new session.

Android (Kotlin, sketch):

```kotlin
webView.settings.apply {
    javaScriptEnabled = true          // the page is a web app
    domStorageEnabled = true          // keeps the token for the session in sessionStorage
    mediaPlaybackRequiresUserGesture = false
    allowFileAccess = false
    allowContentAccess = false
    mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
}
webView.webChromeClient = object : WebChromeClient() {
    override fun onPermissionRequest(request: PermissionRequest) {
        val fromVeriq = request.origin.host == VERIQ_HOST
        val onlyCamera = request.resources.all { it == PermissionRequest.RESOURCE_VIDEO_CAPTURE }
        if (fromVeriq && onlyCamera) request.grant(request.resources) else request.deny()
    }
}
webView.webViewClient = object : WebViewClient() {
    override fun shouldOverrideUrlLoading(view: WebView, req: WebResourceRequest): Boolean {
        val host = req.url.host
        return when {
            req.url.scheme != "https" -> true
            host == REDIRECT_HOST -> { finishAndCheckStatus(); true }
            host == VERIQ_HOST -> false
            else -> true
        }
    }
}
// Request Manifest.permission.CAMERA at runtime before loading.
```

iOS (Swift, sketch):

```swift
let config = WKWebViewConfiguration()
config.allowsInlineMediaPlayback = true          // the camera preview plays inline
config.mediaTypesRequiringUserActionForPlayback = []
let webView = WKWebView(frame: .zero, configuration: config)

// WKUIDelegate (iOS 15+): camera only for VERIQ
func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
             initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
             decisionHandler: @escaping (WKPermissionDecision) -> Void) {
    decisionHandler(origin.host == veriqHost && type == .camera ? .grant : .deny)
}

// WKNavigationDelegate: allowlist
func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
             decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
    guard let url = action.request.url, url.scheme == "https" else { return decisionHandler(.cancel) }
    if url.host == redirectHost { finishAndCheckStatus(); return decisionHandler(.cancel) }
    decisionHandler(url.host == veriqHost ? .allow : .cancel)
}
// Info.plist: NSCameraUsageDescription.
```

Known platform limits: camera in WKWebView needs iOS 14.3+; Android System WebView must be current. Users on older devices go to manual review or can open the link in the browser. The page has no gallery upload for the selfie on purpose.

## 8. What Anjir Pay stores

`internal user id`, `veriq session id`, `external_ref`, `kyc_status` (mapped as in §6), `status changed at`, `last webhook event id`. Nothing else is needed. If you need document data for AML, read it once from `GET /v1/verification-sessions/{id}` and store it under your own retention rules; VERIQ deletes its copy after the retention period (30 days by default).

## 9. Security status and what blocks a live launch

Done and tested (selection): tenant and mode isolation, signed webhooks with timestamp and event id, idempotent creation (audit V17), compare-and-set lifecycle (V4, V16), webhook delivery log and replay (V20), PII retention and erasure (V9), keyed append-only audit log (V10), document front/back binding (V1, partly), SMS race fixes (V3), upload hardening (V6).

**Still open — these block live automatic approval:**

| ID | Risk | Effect on the pilot |
|---|---|---|
| V2 | Liveness can be fooled by frames sent straight to the API, virtual cameras or replayed video. VERIQ liveness is not certified. | Live sessions go to manual review (`auto_approve_disabled`). |
| T1 | Forged documents: no chip (NFC), registry or recapture check. | Same: reviewers decide. |
| T5 | Backup restore not tested end to end. | Must be tested before real customer data. |
| V12 | DNS rebinding on webhook URLs. | Register only your own HTTPS endpoints. |

Live automatic approval is off by default and must stay off until V2 and T1 are closed and the decision is signed off by Anjir Pay compliance.

## 10. Pilot checklist

Sandbox (test mode):
- [ ] VERIQ creates a test tenant for Anjir Pay; Anjir Pay gets a test key and the sandbox URLs.
- [ ] Backend: create session, store ids, `Idempotency-Key` per attempt.
- [ ] Webhook endpoint registered; signature, timestamp and event-id checks pass with real events.
- [ ] Reconciliation job (`GET` for unfinished sessions) in place.
- [ ] WebView on Android and iOS: camera permission, allowlist, redirect interception, back button, offline, expired link.
- [ ] End-to-end on real phones (budget Android, older iPhone): approved, declined, review, resubmission, canceled, expired.

Before live:
- [ ] Production config reviewed (`VERIQ_ENV=production`, Postgres, Eskiz SMS, HTTPS, secrets outside Git).
- [ ] Backup restore tested (T5).
- [ ] Security re-audit of the deployed stack.
- [ ] Live key issued; auto-approval **off**; reviewers trained and staffed.
- [ ] Controlled pilot: limited user group, daily review of reason codes and review times.
