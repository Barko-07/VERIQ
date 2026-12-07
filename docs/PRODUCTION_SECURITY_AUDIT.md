# VERIQ KYC — production-readiness security audit

> Date: 2026-12-03. Reviewed source: commit `009b97a` (clean worktree), `apps/api`, `apps/verify`, `apps/console`, `deploy/`.
> Audience: the Anjir Pay backend team, compliance, and whoever signs off on a live launch.
> Type: audit only. No code was changed.

## 0. Fix status (updated 2026-12-07)

| ID | Status | Commit | Proof (test seen failing first) |
|---|---|---|---|
| V1 | **Fixed (partly, see note)** | `392fe40` | `test_back_side_rejected_unless_document_is_two_sided`, `test_switching_to_passport_drops_stored_back_side`, `test_read_passport_uses_front_mrz_only`, `test_read_id_card_checks_front_against_mrz`, `test_front_back_mismatch_goes_to_review`, `test_front_matches_mrz_tolerates_ocr_lookalikes` |
| V7 | Fixed | `26544cf` | `test_settings_require_explicit_env`, `test_production_refuses_sqlite` |
| V3 | Fixed | `5844050` | `test_otp_attempt_limit_holds_under_concurrency` (before: 28 of 30 guesses evaluated), `test_otp_send_cooldown_holds_under_concurrency` (before: 10 of 10 sends), `test_otp_resend_allowed_after_cooldown` |
| V4 | Fixed | `2389c7e` | `test_concurrent_reviews_record_one_decision` (before: both reviewers got 200) |
| V6 | Fixed | `79ea8b9` | `test_rejects_huge_pixel_count_before_decoding`, `test_upload_decodes_off_the_event_loop` |
| V5 | Fixed | `fd61186` | `test_webhook_endpoint_limit_per_mode`, `test_claim_prefers_verification_over_webhook_backlog` |
| V8 | **Fixed (needs deploy check)** | `56f15f5` | `test_successful_logins_do_not_consume_failure_budget`, `test_failed_logins_are_limited`, `test_failures_on_one_account_do_not_lock_another` |
| V9 | Fixed | `fa3f59a` | `test_retention_purges_pii_of_old_decided_sessions`, `test_retention_drops_old_finished_jobs`, `test_erasure_endpoint_removes_pii_and_images` |
| V10 | Fixed | `31bac1d` | `test_audit_chain_rewritten_without_key_is_detected`; Postgres trigger checked on a throwaway postgres:17.6 container (UPDATE/DELETE/TRUNCATE refused, even for the superuser) |
| V11 | Fixed | `5358ff9` | `test_country_not_accepted_flagged`, `test_id_card_nationality_must_match_issuer`, `test_tenant_country_list_enforced` |
| V18, V13 | Fixed | `539d457` | Checked on a throwaway Postgres: the app role can't change audit rows, create tables or touch `alembic_version`. Compose: only `migrate` gets the superuser password; Caddy gets only the three domains. |
| V14 | Fixed | `ed1bfbd` | `test_openapi_hidden_in_production` |
| T5 | **Scripts written; full cycle untested** | `909889b` | Encryption, checksum and wrong-key steps tested locally. See `docs/BACKUP_AND_RECOVERY.md`. |
| V16 | Fixed | `4563333` | `test_double_submit_enqueues_one_job` (before: both submits got 200), `test_duplicate_processing_job_decides_once`; all status changes go through `services/lifecycle.py` (compare-and-set) |
| V17 | Fixed | `35639ae` | `test_idempotency_key_reused_with_another_body_is_rejected`, `test_lost_idempotency_race_returns_the_winner` (before: 500) |
| V20 | Fixed | `b416e5e` | `test_failed_delivery_is_listed_and_can_be_replayed`, `test_deliveries_are_tenant_and_mode_scoped`. Also fixed: the worker's failure path raised `MissingGreenlet`, so failed jobs were never re-queued or marked failed. |
| V2, V12, V15, V19, V21, V22, T2 | Open | | |

**V8 note.** The per-IP limit only sees real client addresses if the verify and console Next.js proxies pass `X-Forwarded-For` on to the API. Check this on the deployed stack: log in with a wrong password from two different networks and confirm that the API logs two different addresses.

**V10 note.** The chain is now keyed with a key derived from the master key. Audit rows written before this change were hashed the old way, so `verify-audit` reports them as broken. Start production with an empty audit table.

**V1 note.** The front check looks for the MRZ document number or PINFL anywhere in the OCR text of the front. It has been tested with stubs, not on real Uzbek ID cards. If OCR misses the printed number on a genuine card, the session goes to review (`document_sides_mismatch`): that costs reviewer time, never a wrong approval. Measure the rate on real cards before relying on it, and still keep live auto-approval off until V2 is fixed.

## 1. Verdict

**VERIQ is not ready for production use with real customers.**

The 145 passing unit tests show that the code does what the tests expect. They do not show that the code resists an attacker. Several of the findings below pass every existing test.

Before going live, fix or formally accept, at minimum:

| # | Why it blocks launch |
|---|---|
| **V1** | A fraudster can be verified with **someone else's identity data**: their own face on the front, the victim's document back (MRZ). |
| **V2** | Liveness can be bypassed by posting pre-made photos straight to the API. The random head-turn order is not actually enforced. |
| **V3, V4** | Race conditions break the SMS code attempt limit and let two reviewers record opposite decisions. |
| **V5, V6** | One tenant, or one end user, can stall verification processing for **all** tenants. |
| **V7** | A missing environment variable silently switches production into development mode. |
| **V9** | Personal data (name, date of birth, document number, PINFL, phone) is kept forever. Only images are deleted. |
| **T1, T5** | Forged documents can't be detected without the chip, a registry check or recapture detection. There is no backup or disaster-recovery plan. |

Until V1 and V2 are fixed, **live auto-approval must stay off** (the current default), and reviewers must be told to compare the printed name and photo on the front with the MRZ data.

## 2. Method and limits

- **Source-first, inline review.** Every line of the API (~3,500 lines) and the deploy files was read. The frontends were read where they affect a trust boundary.
- **No dynamic exploitation.** Code was not run against a server, so no live system was touched. "Verified" below means the full path was traced in source and config and is deterministic. Each verified finding comes with a test that fails today and must pass after the fix.
- **Not covered.** Out of scope, or impossible to see from the repository:
  - the real server and its OS hardening, firewall, and Docker host;
  - the Eskiz SMS account;
  - DNS and TLS certificates;
  - human processes;
  - the third-party OCR and face models themselves;
  - npm and Python dependency CVEs (no SCA tool was run).
- **Coverage.** This is the first audit, with no prior ledger, and one pass is never complete. Re-audit after the fixes and before every major release.

**Severity scale.**

| Severity | Meaning |
|---|---|
| Critical | Unauthenticated code execution, full data access, or arbitrary account takeover. |
| High | Fully defeats an explicit security control, with real consequences. |
| Medium | A real boundary violation with limited blast radius or uncommon preconditions. |
| Low | Minor weakness, or one that needs sustained effort for little gain. |

Theoretical risks (section 5) have no severity. They have a **priority**, because they depend on facts that are not in the code: deployment, statistics, or operations.

---

## 3. Summary table

### Verified vulnerabilities

| ID | Sev. | Area | Title |
|---|---|---|---|
| V1 | **High** | Documents / face | Document front and back aren't tied together. The back's MRZ is preferred, even for passports. |
| V2 | **High** | Liveness / injection | Frames posted straight to the API pass liveness, and client-supplied labels make the "random order" meaningless. |
| V3 | Medium | Race / OTP | The SMS code attempt limit (5) is bypassed with parallel requests. |
| V4 | Medium | Race / review | Two reviewers can record opposite final decisions; both webhooks are sent. |
| V5 | Medium | Abuse / webhooks | One tenant can stall the shared worker with many slow webhook endpoints. |
| V6 | Medium | Uploads / availability | Image decoding blocks the API event loop; one end user can freeze the API for everyone. |
| V7 | Medium | Prod config | A missing `VERIQ_ENV` defaults to `development`, which disables several protections. |
| V8 | Medium | Rate limiting | The console login limiter sees every user as the same IP, so anyone can lock out all staff. |
| V9 | Medium | Retention | Retention deletes images only. PII in the database is kept forever, and there is no erasure. |
| V10 | Medium | Audit log | The audit chain is unkeyed and the app's database user can rewrite it. |
| V11 | Medium | PINFL / doc fraud | The PINFL and document-number checks are skipped by changing the MRZ country code. |
| V12 | Medium | Webhooks / SSRF | The webhook URL check can be bypassed with DNS rebinding (check-then-use). |
| V13 | Low | Secrets | Caddy, the internet-facing container, receives every secret. |
| V14 | Low | Prod config | `/openapi.json` stays public in production. |
| V15 | Low | AuthN | Console logout doesn't invalidate the session token (valid up to 8 h). |
| V16 | Low | Race / jobs | A double submit processes a session twice and sends duplicate webhooks. |
| V17 | Low | Idempotency | A concurrent idempotent create returns 500; a reused key with a different body isn't detected. |
| V18 | Low | Database | The application connects to Postgres as a superuser. |
| V19 | Low | Audit log | Key events aren't audited, and the chain is never verified automatically. |
| V20 | Low | Background jobs | Webhooks that fail permanently are dropped silently, with no alert or replay. |
| V21 | Low | Background jobs | An error in housekeeping kills the worker process. |
| V22 | Low | Secrets | The admin CLI accepts the owner password as a command-line argument. |

### Theoretical risks (no severity, prioritised)

| ID | Priority | Title |
|---|---|---|
| T1 | **P1** | Forged or substituted documents: no chip (NFC), registry, visual-zone or recapture checks. |
| T2 | P1 | Face-match error rates are unknown for document photo vs. selfie on the real population. |
| T3 | P2 | MRZ auto-repair can turn a misread into a valid-looking but **wrong** document number. |
| T4 | P2 | PINFL check digit and district code are not validated. |
| T5 | **P1** | No backups, no disaster recovery, a single server and a single master key. |
| T6 | P2 | No KMS and no key rotation path; the API-key pepper is reused for document fingerprints. |
| T7 | P2 | Test-mode shortcuts (OTP `000000`, auto-approve on) if an integrator ships a test key. |
| T8 | P3 | Browser hardening: `script-src 'unsafe-inline'`, no HSTS on the web apps. |
| T9 | P3 | Integrators may act on out-of-order or duplicate webhooks. |
| T10 | P3 | In-memory rate limiters reset on restart and don't work with more than one API process. |
| T11 | P3 | The Eskiz SMS adapter is untested against the live API. |

### Areas checked with no vulnerability found

These are listed so readers know they were examined, not skipped:
- **Tenant isolation / IDOR.** Every object lookup checks tenant (and mode, for the server API):
  - `server._get_owned`, `console._owned`, `console.get_artifact` (artifact ↔ session), `revoke_key`, both `delete_webhook`s, `deps.client_auth` (token `tid` ↔ session tenant).
  - The document-reuse query is tenant- and mode-scoped.
- **SQL injection.** All SQL goes through the ORM. The only raw SQL is a constant advisory lock.
- **Credentials:**
  - API keys are stored as HMAC digests.
  - Passwords use argon2id with dummy-hash timing equalisation.
  - OTPs are stored as HMACs bound to the session.
  - Webhook secrets and phone numbers are encrypted.
- **Encryption at rest.** AES-256-GCM envelope encryption with a per-tenant data key. The AAD binds every blob to its record (`artifact:<id>`, `result:<id>`, `phone:<id>`), so ciphertexts can't be swapped between records.
- **Tokens.** HS256 with a fixed algorithm list, issuer and `typ` checks, so a client token can't be used as a console token. Expiry is required.
- **Console CSRF.** `SameSite=Strict` httpOnly cookie, plus a required custom header on state-changing requests.
- **Upload content.** Magic-byte sniffing, Pillow verify, full re-encode to JPEG (strips EXIF/GPS, neutralises polyglots). Artifacts are served with `CSP: default-src 'none'` and `nosniff`.
- **Webhook signatures.** HMAC over `timestamp.body` with a 300 s tolerance, a stable `Veriq-Event-Id` for de-duplication, and redirects disabled.
- **Liveness state.** Challenge claim and attempt counting are compare-and-set; the pass is bound to the selfie's SHA-256 (fixed in the previous review).

---

## 4. Verified vulnerabilities

### V1 — Document front and back aren't bound; the back's MRZ wins, even for passports  · **High**

| | |
|---|---|
| **Files / functions** | `apps/api/veriq/services/pipeline.py` → `_read()` (lines 30–37); `services/document.py` → `analyze_document()` (119–127); `api/client.py` → `upload_document()` (113–117), `set_document_type()` (104–110) |
| **Boundary** | The identity data (MRZ) must belong to the same physical document whose photo is matched to the selfie. |

**What happens**
- `_read()` reads the MRZ from `[document_back, document_front]` and takes the **first valid** one.
- It matches the selfie only against the face on `document_front`.
- Nothing checks that the two images show the same document:
  - no visual-zone OCR;
  - no name or number comparison;
  - no template or layout check.
- `upload_document()` accepts `side=back` for **any** document type, including passports. A user can also switch type with `/client/document-type` after uploading a back.

**Reproduction (dummy data, test tenant)**
1. Create a session and open the client flow.
2. `POST /client/document-type {"type":"id_card"}`.
3. `POST /client/document?side=front`: the attacker's **own** ID card front (their face).
4. `POST /client/document?side=back`: a photo of the **victim's** ID card back (valid MRZ with the victim's name, date of birth, number and PINFL).
5. Pass liveness with the attacker's own face, verify a phone, then `POST /client/submit`.
6. Result:
   - the MRZ is valid (genuine victim data);
   - PINFL is consistent and the face matches (attacker vs. attacker);
   - liveness passed;
   - so the decision is `approved` (test mode, or live with auto-approve on), or `review` with only `auto_approve_disabled`;
   - `GET /v1/verification-sessions/{id}` returns the **victim's** identity.

Variant for passports: declare `passport`, upload the attacker's passport as front, and post the victim's passport page as `side=back` straight to the API (the hosted page never shows a back step for passports, but the API accepts it).

**Impact.** Identity substitution. Accounts are opened in the victim's name, which is the core failure a KYC system exists to prevent. A reviewer is also misled: the console shows the MRZ name in the page title.

**Recommended fix (smallest effective)**
1. Accept `side=back` only when `document_type ∈ BACK_REQUIRED`. Delete a stored back when the type changes to `passport`.
2. For passports, read the MRZ **only from the front** (the photo page carries both).
3. For two-sided documents, require cross-side consistency before any approval. At minimum, OCR the front's printed document number and/or PINFL and compare them with the MRZ (`document_number`, `personal_number`). On a mismatch or unreadable front, add `document_sides_mismatch` (review). Never auto-approve without it.
4. Show the front's printed name next to the MRZ name in the console.

**Test that proves the fix**
```python
# tests/test_pipeline_fraud.py
async def test_passport_ignores_back_side_mrz(...):
    # declared passport, front MRZ = person A, back MRZ = person B
    # expect: the API rejects the back upload (422), or the pipeline uses the front MRZ (A)
async def test_id_card_front_back_mismatch_goes_to_review(...):
    # stub _read: front printed number "AD1111111", back MRZ number "AD2222222"
    # expect: status == "review" and "document_sides_mismatch" in reasons, even with auto-approve on
async def test_back_upload_rejected_for_passport(client):
    # set type passport, POST /client/document?side=back -> 422
```

---

### V2 — Liveness frames can be injected, and the random order isn't enforced  · **High**

| | |
|---|---|
| **Files / functions** | `api/client.py` → `liveness_submit()` (192–256); `services/liveness.py` → `evaluate_challenge()` (85–133) |
| **Boundary** | Liveness must show that a live person is in front of the camera now, following an unpredictable instruction. |

**What happens**
- `liveness_submit()` accepts arbitrary JPEG/PNG/WebP frames **with a label per frame chosen by the client**.
- `claim()` only checks that every label belongs to the challenge's steps.
- `evaluate_challenge()` counts pose hits per label. It never checks the order of frames, when they were captured, or that consecutive frames are continuous.
- The randomised step order (`secrets.SystemRandom().shuffle`) therefore protects nothing: the attacker labels pre-made "left" and "right" images however the server asks.
- No device-side proof of capture exists.

**Reproduction (dummy data)**
1. Prepare 6 photos of the same person: 2 frontal, 2 head turned left, 2 turned right. Social-media photos or frames cut from a video work.
2. `POST /client/liveness/start` and read `steps`, for example `["center","right","left"]`.
3. `POST /client/liveness` with the 6 files and `labels` matching each image's real pose. Order doesn't matter.
4. Result: `{"status":"passed"}`. That frame becomes the selfie, bound to the pass.

**Impact**
- The liveness control is fully bypassed by anyone with a few posed photos of the victim.
- Combined with a stolen document photo, this lets a fraudster pass as the victim. With V1, they don't even need the victim's face.
- `docs/ANTI_FRAUD.md` §1 says random order "partly" stops pre-recorded videos. That holds only through the hosted page, not against the API.

**Recommended fix**
- **Short term:**
  - Generate a per-challenge server nonce and require frames to arrive **in challenge order**: one multipart part per step, labels implied by position, not chosen by the client.
  - Add a minimum frame count per step and check continuity: identity similarity between consecutive frames ≥ a high threshold, and yaw moving monotonically through each turn.
  - Correct `ANTI_FRAUD.md`.

  This raises the cost but does **not** stop injection.
- **Real fix:** a certified liveness SDK (iBeta ISO 30107-3 Level 2) with signed on-device capture, behind `get_liveness_provider()`. Keep live auto-approval off until then.

**Test that proves the fix**
```python
# tests/test_liveness_api.py
async def test_frames_out_of_challenge_order_fail(client, stub_engine):
    # challenge ["center","left","right"]; frames posted as center,right,left (right-pose image second)
    # expect: status "failed" (pose_left_not_met / order_violation)
async def test_client_labels_are_ignored(client):
    # post frames with labels that disagree with their position -> 422 or position wins
```

---

### V3 — The SMS code attempt limit is bypassed with parallel requests  · **Medium**

| | |
|---|---|
| **File / function** | `api/client.py` → `verify_otp()` (288–301) |
| **Boundary** | At most 5 guesses per sent code (`OTP_MAX_ATTEMPTS`), to prove phone ownership. |

**What happens.** The handler reads `s.otp_attempts`, checks `< 5`, sets `s.otp_attempts += 1` in Python and commits. The UPDATE writes the computed value (`otp_attempts = 1`), not `otp_attempts + 1`. There is no row lock or compare-and-set. N concurrent requests all read 0 and all write 1, so every one of them gets a guess.

**Reproduction.** With a client token for your own session, send `/client/phone/send` for a phone number you don't own. Then fire 500 concurrent `/client/phone/verify` requests with different codes. All 500 are evaluated (expected: 5), and `otp_attempts` ends at a small number.

**Impact.** The "phone confirmed by SMS" signal can be obtained for someone else's number. The success odds grow with request throughput: 3 sends × 5 minutes per session, 10⁶ codes. It's a probabilistic attack, which keeps it Medium.

**Fix.** Make the increment atomic and conditional:
```sql
UPDATE verification_sessions SET otp_attempts = otp_attempts + 1
WHERE id = :id AND otp_attempts < 5 AND otp_hash IS NOT NULL RETURNING otp_attempts
```
Verify only if a row comes back. Apply the same pattern to `otp_sends` in `send_otp()`. Add a per-session request rate limit on `/client/*`.

**Test**
```python
async def test_otp_attempts_not_bypassed_concurrently(client):
    # send OTP, then asyncio.gather(30 x verify with wrong codes)
    # expect: exactly 5 responses are 400 otp_invalid, the rest 429; final otp_attempts == 5
```

---

### V4 — Two reviewers can record opposite final decisions  · **Medium**

| | |
|---|---|
| **File / function** | `api/console.py` → `review()` (121–133) |
| **Boundary** | Exactly one final decision per session, as the 409 message "Someone already decided this case" in the console promises. |

**What happens.** `review()` checks `s.status != "review"` and then writes. Two requests read `review` concurrently, and both write and commit. Last write wins, both callers get 200, and **two** `verification.completed` webhooks are queued: one `approved`, one `declined`.

**Reproduction.** Two staff sessions post `/console/sessions/{id}/review` at the same moment, one with `approved` and one with `declined`. Both return 200. The jobs table holds two `deliver_webhook` jobs with different decisions, and the audit log holds two `console.session_reviewed` entries.

**Impact**
- The integrator may act on the "approved" webhook while the stored state says "declined", or the reverse.
- The audit trail can't say which decision was final.

**Fix.** `UPDATE … SET status=:d, decision=:d, … WHERE id=:id AND status='review'`. If `rowcount == 0`, return 409. Emit the webhook only when exactly one row changed.

**Test**
```python
async def test_concurrent_reviews_only_one_wins(console_client_a, console_client_b):
    # gather(approve, decline) -> one 200, one 409; exactly one deliver_webhook job
```

---

### V5 — One tenant can stall the shared worker for every tenant  · **Medium**

| | |
|---|---|
| **Files / functions** | `api/server.py` → `create_webhook()` (138–151); `api/console.py` → `create_webhook()` (173–185); `services/events.py` → `emit()`, `deliver()` (`timeout=10`); `worker.py` → `main()` / `process_one()` (one job at a time) |
| **Boundary** | One tenant's actions must not degrade other tenants' verifications. |

**What happens**
- There is no limit on webhook endpoints per tenant.
- Each event fans out to every endpoint; each delivery waits up to 10 s and is retried up to 8 times with backoff.
- The single worker runs `process_session` and `deliver_webhook` jobs **sequentially from one queue**.

**Reproduction (test mode)**
1. With a test API key, register 100 endpoints pointing at a server that accepts the connection and never answers.
2. Loop: `POST /v1/verification-sessions` followed by `/cancel`. Each cancel emits an event, which becomes 100 delivery jobs of 10 s each.
3. Other tenants' `process_session` jobs wait behind thousands of seconds of deliveries.

**Impact.** Cross-tenant denial of service. Verifications for every customer stop being decided. Any holder of an API key can do this, including a test key.

**Fix**
- Cap endpoints per tenant and mode (e.g. 5).
- Separate queues or workers for verification and delivery, with a per-tenant concurrency limit.
- Lower the delivery timeout (e.g. 5 s).
- Rate-limit session create/cancel per API key.

**Test**
```python
async def test_webhook_endpoint_limit(api_client):
    # create 6 endpoints -> 6th returns 422/409
async def test_claim_prefers_process_session_over_backlog(db):
    # queue 50 deliver_webhook + 1 process_session -> next claim returns process_session (or a separate claim_kind)
```

---

### V6 — Image decoding blocks the API event loop  · **Medium**

| | |
|---|---|
| **Files / functions** | `api/client.py` → `_store()` (76–84) calls `sanitize_image()` **synchronously**; `services/images.py` → `sanitize_image()` (32–51), `Image.MAX_IMAGE_PIXELS = 50_000_000` |
| **Boundary** | One end user must not be able to deny service to others. |

**What happens**
- `/client/document` and `/client/selfie` decode, EXIF-transpose, convert and re-encode the full image on the asyncio event loop. Only the liveness path uses `asyncio.to_thread`.
- Pillow raises `DecompressionBombError` only above **2 ×** `MAX_IMAGE_PIXELS`. Images up to 100 MP decode fully (~300 MB of RGB) before `thumbnail()`.
- The upload limit is 10 MB, but a highly compressed 100 MP PNG or JPEG fits easily.
- The API runs one uvicorn process.
- No per-session upload rate limit exists.

**Reproduction.** With one client token, upload repeatedly a ~9 MB, ~95 MP PNG of a flat colour. While each upload is processed (seconds), every other API request is blocked: other tenants, the console, the health check. Parallel uploads can also exhaust memory.

**Impact.** Any person holding a verification link can freeze or crash the API for all tenants.

**Fix**
- Run `sanitize_image` through `asyncio.to_thread` with a bounded semaphore.
- Read the size from the header first (`Image.open(...).size`) and reject anything above, say, 25 MP before decoding.
- Use `img.draft()` for JPEG downscaling.
- Rate-limit uploads per session.
- Run more than one uvicorn worker with memory limits.

**Test**
```python
def test_rejects_large_pixel_count_before_decode():
    big = make_png(10000, 9000)  # 90 MP, small file
    with pytest.raises(ImageRejected, match="image_too_large"): sanitize_image(big, max_bytes=10*2**20)
async def test_upload_does_not_block_event_loop(client):
    # concurrently: one heavy upload + 20 GET /health; health p95 < 200 ms
```

---

### V7 — A missing environment variable switches production into development mode  · **Medium**

| | |
|---|---|
| **File / function** | `apps/api/veriq/config.py` → `Settings.env = "development"` (26); used by `is_production` |
| **Boundary** | Production must never run with development protections off. |

**What happens.** When `VERIQ_ENV` is unset or misspelled in the `.env` file, the server starts as `development`. That silently:
- turns on `/docs` and `/redoc` and runs `create_all()` instead of migrations;
- removes the `Secure` flag from the console cookie and drops HSTS;
- **skips the webhook SSRF check entirely** and allows `http://` webhooks;
- allows `VERIQ_SMS_PROVIDER=console`, which **writes OTP codes into the logs**;
- lets `verify_base_url="auto"` produce LAN `http://` links.

**Reproduction.** Remove the `VERIQ_ENV` line from `deploy/.env` and run `docker compose up`. `GET https://api…/docs` returns the Swagger UI, and a webhook to `http://10.0.0.1/` is accepted.

**Impact.** Several controls fail open at once, with no error.

**Fix.** Make `env` required (no default), or default to `production` and require `development` explicitly. Refuse to start when `database_url` is Postgres and `env != "production"`.

**Test**
```python
def test_settings_require_explicit_env(monkeypatch):
    monkeypatch.delenv("VERIQ_ENV", raising=False)
    with pytest.raises(ValidationError): Settings(_env_file=None, master_key=..., ...)
```

---

### V8 — The console login limiter sees every user as the same IP  · **Medium**

| | |
|---|---|
| **Files** | `api/console.py` → `login()` (26–47), `login_limiter = RateLimiter(10, 900)`; `deploy/docker-compose.yml` (`FORWARDED_ALLOW_IPS: 172.28.0.10`); `apps/console/next.config.ts` (rewrite proxy) |
| **Boundary** | Brute-force protection must not let one person lock everyone out. |

**What happens**
- Staff log in through the console app. The browser goes to Caddy, then the **Next.js console container**, then the API.
- The API trusts forwarded headers only from Caddy (`172.28.0.10`). For console traffic, `request.client.host` is therefore the console container's IP, the same for every user.
- The key `ip:<console-container>` is shared. After 10 failed attempts in 15 minutes from anyone, **every** staff login returns 429.
- The `email:` bucket also lets anyone lock out a known staff email (10 attempts in 15 minutes, counting successes too).

**Reproduction.** From any browser, post 10 wrong passwords to `https://console…/api/console/auth/login`. A real owner logging in afterwards gets `too_many_attempts`.

**Impact**
- Reviewers can be locked out on demand, so review queues and decisions stall.
- An attacker can still brute-force per real IP through the API domain, which exposes `/console/*` directly.

**Fix**
- Have the console proxy pass the client IP through a trusted header (or route `/api/console` through Caddy straight to the API).
- Count only **failures**.
- Use a progressive delay instead of a hard lockout per email.
- Stop routing `/console/*` on the public API domain.

**Test**
```python
async def test_login_limiter_keys_on_real_client_ip(client):
    # 10 failures with X-Forwarded-For A from the trusted proxy -> A is limited, B still logs in
async def test_successful_logins_do_not_consume_failure_budget(client): ...
```

---

### V9 — Retention deletes images only; PII is kept forever  · **Medium**

| | |
|---|---|
| **File / function** | `apps/api/veriq/worker.py` → `housekeeping()` (58–77) |
| **Boundary** | The stated 30-day retention (`VERIQ_RETENTION_DAYS`) and data-minimisation duties for personal and biometric data. |

**What happens**
- `housekeeping()` deletes **artifact files** older than `retention_days`.
- It never touches what is kept on `verification_sessions`:
  - `result_enc`: full name, date of birth, document number, PINFL, nationality, expiry;
  - `phone_enc`;
  - `external_ref`;
  - `review_note`: free text that may contain PII;
  - `doc_fingerprint`;
  - `scores` (face score).
- There is no deletion or erasure API, and no purge for jobs (event payloads include `external_ref`) or audit rows.
- Encrypted blobs left orphaned by a failed commit after `storage.put()` are never removed.

**Reproduction.** Complete a session and move time forward 31 days. Run `housekeeping()`. The artifacts are marked deleted, but `GET /v1/verification-sessions/{id}` still returns the full document data and phone number.

**Impact**
- Personal data is held indefinitely, contrary to what the README and console text suggest ("photos were deleted after the retention period").
- Every database leak or backup exposes the full history.
- A right-to-erasure request can't be met.

**Fix**
- Define a policy for each field (e.g. images 30 days; `result_enc` and `phone_enc` N days after completion, or as the regulator requires; fingerprint as long as reuse detection needs it).
- Implement it in `housekeeping()`.
- Add `DELETE /v1/verification-sessions/{id}/data` (owner-scoped, audited).
- Sweep orphaned blobs in storage.

**Test**
```python
async def test_retention_purges_pii_fields(db, frozen_time):
    # completed session older than policy -> result_enc is None, phone_enc is None, review_note is None
async def test_erasure_endpoint_removes_pii_and_artifacts(api_client): ...
```

---

### V10 — The audit chain is unkeyed and rewritable by the app's database user  · **Medium**

| | |
|---|---|
| **Files** | `services/audit.py` → `record()`, `verify_chain()`; `deploy/docker-compose.yml` (app uses `POSTGRES_USER`, a superuser) |
| **Boundary** | "Append-only, hash-chained audit log" means tampering is detectable. |

**What happens**
- Each hash is plain `SHA-256(prev, fields)` with no secret key.
- The application's database role can `UPDATE`/`DELETE` `audit_events`: no triggers, grants or separate role exist.
- Anyone with database access can therefore edit or remove events and **recompute the whole chain**, and `verify-audit` still prints "OK".
- No external anchor exists (a periodic head hash sent outside the server).

**Reproduction.** Using the database credentials from `deploy/.env`:
1. Delete a `console.session_reviewed` row.
2. Recompute `prev_hash` and `hash` for all later rows with `audit._digest`.
3. `python -m veriq.cli verify-audit` prints `audit chain OK`.

**Impact.** An insider, or an attacker who gets database access, can erase the trace of an approval or data access. This undermines the evidential value compliance relies on.

**Fix**
- Use an HMAC with a separate audit key that the app holds but the database doesn't.
- Revoke `UPDATE`/`DELETE` on `audit_events` from the app role (or add a trigger that raises).
- Publish the chain head daily to write-once storage outside the server.

**Test**
```python
async def test_rewritten_chain_detected_without_key(db):
    # tamper + recompute with plain sha256 -> verify_chain() is False (HMAC key differs)
def test_app_role_cannot_update_audit_events(pg):  # integration, Postgres
    with pytest.raises(ProgrammingError): pg.execute("UPDATE audit_events SET action='x'")
```

---

### V11 — The PINFL and document-number checks are skipped by changing the country code  · **Medium**

| | |
|---|---|
| **File / functions** | `services/doc_checks.py` → `pinfl_checks()` (30–49), `mrz_logic_checks()` (52–63) |
| **Boundary** | The forged-document checks advertised in `ANTI_FRAUD.md` §3. |

**What happens**
- Both checks run only when `issuing_country == "UZB"`.
- The issuing country and nationality are **not covered by any MRZ check digit**: TD1, TD2 and TD3 composite digits cover the number and dates, not the country.
- No allow-list of accepted countries exists, and nationality isn't compared with the issuing country.

**Reproduction.** In the forged MRZ, change `UZB` to a different code (e.g. `UZA`, `KAZ`) and keep all check digits valid. The decision has no `pinfl_*` or `document_number_format` reasons; only the generic checks apply.

**Impact.** The forgery checks are skipped trivially by someone who already crafts MRZs. They catch only careless forgers.

**Fix**
- Add a per-tenant `accepted_countries` setting (Anjir Pay: `["UZB"]` at launch).
- Send any document outside the list to review with `country_not_accepted`.
- Flag `nationality != issuing_country` for national ID cards.
- Correct `ANTI_FRAUD.md` §3.

**Test**
```python
async def test_non_accepted_country_goes_to_review(...):
    # tenant accepted_countries ["UZB"], MRZ issuing_country "KAZ" -> "country_not_accepted" in reasons
```

---

### V12 — The webhook URL check can be bypassed with DNS rebinding  · **Medium**

| | |
|---|---|
| **Files / functions** | `services/events.py` → `deliver()` (46–64); `security/netcheck.py` → `assert_public_host()` |
| **Boundary** | The worker must not send requests into the private network (`internal` Docker network: `api:8000`, `verify`, `console`, `db`). |

**What happens.** `deliver()` resolves the hostname and checks that every address is public. Then `httpx` resolves it **again** to connect. A DNS name with a short TTL that alternates between a public and a private address passes the check and connects internally.

**Reproduction (lab only).**
1. Run a local DNS server that answers `rebind.test` with `203.0.113.10` first and then `172.28.0.x` (TTL 0).
2. Register `https://rebind.test/` as a webhook in a production-mode test.
3. The check passes and the POST lands on the internal address.

**Impact.** A blind POST of signed JSON to internal services. The response body isn't returned, which limits the impact, but internal admin endpoints added later would be exposed.

**Fix.** Resolve once and connect to the checked IP: a custom `httpx` transport that pins the address and sends the original `Host` and SNI. Alternatively, route webhooks through an egress proxy that blocks private ranges. Keep `follow_redirects=False`.

**Test**
```python
async def test_deliver_connects_to_validated_ip(monkeypatch):
    # getaddrinfo returns public IP first call, 10.0.0.5 second -> transport receives the first IP only
```

---

### V13 — Caddy, the internet-facing container, receives every secret  · **Low**

- **File:** `deploy/docker-compose.yml` → service `caddy`, `env_file: .env`.
- **What happens.** Caddy only needs the three domain names. It receives `VERIQ_MASTER_KEY`, `VERIQ_TOKEN_SECRET`, `VERIQ_OTP_KEY`, `VERIQ_API_KEY_PEPPER`, `POSTGRES_PASSWORD` and the Eskiz password in its environment.
- **Reproduction.** `docker compose exec caddy env | grep VERIQ_MASTER_KEY`.
- **Impact.** A bug in the exposed proxy, or a compromise of it, leaks the keys that decrypt every document. Low, because it needs a prior compromise.
- **Fix.** Give Caddy only `API_DOMAIN`, `VERIFY_DOMAIN` and `CONSOLE_DOMAIN` (`environment:`). Move the secrets to Docker secrets mounted only in `api` and `worker`.
- **Test.** A deploy check in CI: render `docker compose config` and assert that the `caddy` environment contains no key matching `VERIQ_|POSTGRES_PASSWORD|ESKIZ`.

### V14 — `/openapi.json` stays public in production  · **Low**

- **File:** `veriq/main.py` → `create_app()`. `docs_url` and `redoc_url` are disabled in production; `openapi_url` is not.
- **Reproduction.** `GET https://api…/openapi.json` with `VERIQ_ENV=production` returns the full API schema.
- **Impact.** Exposes internal endpoints and parameters (console, client). Low.
- **Fix.** `openapi_url=None if settings.is_production else "/openapi.json"`.
- **Test.** `test_openapi_hidden_in_production`: create the app with production settings and assert `GET /openapi.json` returns 404.

### V15 — Console logout doesn't invalidate the token  · **Low**

- **File:** `api/console.py` → `logout()`; `api/deps.py` → `staff_auth()`.
- **What happens.** Logout only clears the browser cookie. The JWT stays valid until `exp` (8 h). Changing a password doesn't revoke old tokens; only deactivating the user does.
- **Reproduction.** Copy the cookie, log out, and replay the cookie: `/console/me` returns 200.
- **Impact.** A stolen or forgotten session (e.g. on a shared computer) stays usable.
- **Fix.** Add a `token_version` (or session id) on `StaffUser` and put it in the token. Bump it on logout and password change, and compare it in `staff_auth`.
- **Test.** `test_token_rejected_after_logout`: login, logout, then the old cookie gets 401.

### V16 — A double submit processes a session twice  · **Low**

- **Files:** `api/client.py` → `submit()`; `services/pipeline.py` → `process_session()`.
- **What happens:**
  - Two concurrent `/client/submit` calls both pass `require_editable` and both enqueue a `process_session` job.
  - `process_session` checks `status == "processing"` but doesn't claim the session atomically, so both jobs (or two workers) run it.
  - A lease expiring on a slow OCR job has the same effect.
- **Impact.** Two decisions and two webhooks with different event ids, plus doubled CPU. Integrators that de-duplicate by event id still see both.
- **Fix.** In `submit`: `UPDATE … SET status='processing' WHERE id=:id AND status IN ('created','in_progress')` and enqueue only if one row changed. In `process_session`, claim with a `processing_started_at` compare-and-set.
- **Test.** `test_double_submit_enqueues_one_job`: gather(submit, submit), then exactly one `process_session` job.

### V17 — Idempotency edge cases  · **Low**

- **File:** `api/server.py` → `create_session()`.
- **What happens:**
  - Two concurrent requests with the same `Idempotency-Key` both miss the lookup. The second insert hits `uq_session_idempotency` and returns **500**.
  - A reused key with a **different** body (another `external_ref`) silently returns the first session, verified for the wrong user.
- **Fix.** Catch `IntegrityError` and return the existing row. Store a hash of the request body and return 422 `idempotency_key_reused` on mismatch.
- **Tests:**
  - `test_concurrent_idempotent_create_returns_same_session`;
  - `test_idempotency_key_with_different_body_rejected`.

### V18 — The application connects to Postgres as a superuser  · **Low**

- **File:** `deploy/docker-compose.yml`. `POSTGRES_USER=veriq` is the cluster superuser in the official image, and `api` and `worker` connect with it.
- **Impact.** Any future SQL injection or leaked database URL gives full cluster control (including `COPY … PROGRAM`). It also enables the audit rewrite in V10.
- **Fix:**
  - A migration role (DDL) used only by `alembic`.
  - An app role with DML on the app tables and `INSERT, SELECT` only on `audit_events`.
  - The superuser kept offline.
- **Test.** An integration test: `SELECT rolsuper FROM pg_roles WHERE rolname = current_user` must be false for the app connection.

### V19 — Audit coverage gaps  · **Low**

- **Files:** `api/client.py` (`_store_bytes`, `send_otp`, `verify_otp`, `liveness_start`); `api/console.py` (`logout`); `services/events.py` (`deliver`); `cli.py` (`verify-audit` is manual only).
- **What happens:**
  - Not audited: document and selfie uploads and replacements, OTP sends and verification, logout, webhook delivery results, and failed console access to other tenants' ids.
  - The chain is verified only when someone runs the CLI.
  - `verify_chain` loads the whole table into memory.
- **Fix.** Add events for these actions with no PII. Run chain verification from the worker daily, streaming, and alert on failure.
- **Test.** `test_upload_and_otp_are_audited`: after the flow, the actions `artifact.uploaded`, `otp.sent` and `otp.verified` exist with no phone number in `data`.

### V20 — Permanently failed webhooks are dropped silently  · **Low**

- **Files:** `services/jobs.py` → `finish()`; `services/events.py` → `deliver()`.
- **What happens.** After 8 attempts the job becomes `failed`. Nothing alerts the tenant or operator, and there is no replay API or listing. The tenant never learns the decision unless it polls.
- **Fix.** Add a delivery-attempts table visible in the console, a replay button or endpoint, an operator alert when the failure rate rises, and `endpoint.enabled=false` after N consecutive failures, with notice.
- **Test.** `test_failed_delivery_listed_and_replayable`.

### V21 — An error in housekeeping kills the worker  · **Low**

- **File:** `veriq/worker.py` → `main()` calls `housekeeping()` outside any `try`.
- **What happens.** A database hiccup, or a storage permission error while deleting, ends the process. Docker restarts it, and a persistent error becomes a crash loop that stops all verification processing.
- **Fix.** Wrap the call in `try/except Exception: log.exception(...)`, and back off.
- **Test.** `test_housekeeping_error_does_not_stop_worker`: monkeypatch `housekeeping` to raise; the main loop still processes a queued job.

### V22 — The admin CLI accepts the owner password as an argument  · **Low**

- **File:** `veriq/cli.py` → `create_tenant(... --password)`.
- **Impact.** The password ends up in shell history and is visible in the process list to other local users.
- **Fix.** Remove `--password`. Read it from `getpass` or an environment variable that is cleared afterwards. Force a password change on first login.
- **Test.** `test_cli_has_no_password_argument`: the argparse parser rejects `--password`.

---

## 5. Theoretical risks (depend on facts outside the code)

| ID | Priority | Risk | What decides it | What to do |
|---|---|---|---|---|
| **T1** | **P1** | **Forged documents.** A fake card with the attacker's own photo and well-formed MRZ data (check digits and PINFL are easy to compute) passes every automated check, and documents can come from the gallery (screenshots or edited scans). | No chip (NFC passive authentication), no state registry (MyID), no visual-zone vs. MRZ comparison, no recapture or template check. | Keep live auto-approve off. Add MyID or registry verification and NFC in the mobile app. Until then, require a live camera for documents as well and train reviewers. See `ANTI_FRAUD.md` §3. |
| T2 | P1 | **Face-match error rates are unknown** for document photos vs. selfies on the Uzbek population. The 0.42 threshold was tuned on LFW (celebrity photos). False accepts let impostors through; false rejects hurt real users. | Real, consented, labelled pairs. | Measure FAR/FRR on 500 or more real pairs, including relatives and lookalikes. Set the threshold to a target FAR (e.g. ≤ 0.1 %), and document it. |
| T3 | P2 | **MRZ auto-repair** (`mrz._fix_with_check`) tries up to 2⁸ letter↔digit swaps until the check digit (mod 10) matches. About 1 in 10 random candidates match, so a misread can become a *different* valid-looking number, though the composite digit usually catches it. That breaks reuse fingerprints and stores wrong data. | OCR error distribution on real documents. | Accept a repaired number only if the composite digit also validates. Record `repaired: true` in the result and send repaired MRZs to review. |
| T4 | P2 | **PINFL check digit and district code** are not validated, so a well-formed but impossible PINFL passes. | The official algorithm (not public in the code). | Get the algorithm from the authority or MyID, implement it, and add `pinfl_check_digit_failed`. |
| **T5** | **P1** | **No backups and no disaster recovery.** The repo has no backup job for `pgdata` or the `storage` volume. Everything runs on one server. Losing `VERIQ_MASTER_KEY` makes every document permanently unreadable. RPO and RTO are undefined. | Server operations, not code. | Encrypted nightly `pg_dump` plus storage sync to a second location inside Uzbekistan. Keep the master key in two offline places (e.g. sealed envelope and HSM/KMS). Test restores quarterly and write a runbook. Backups must follow the V9 retention policy. |
| T6 | P2 | **Key management.** The master key, token secret, OTP key and pepper sit in a plain `.env`, with no KMS and no rotation path. Rotating the pepper invalidates every API key and every document fingerprint (the same key is reused, a known deferred minor). | Hosting choice. | Store keys in a KMS or Vault. Add key ids (`v1` → `v2`) to blobs and tokens for rotation. Use a separate fingerprint key derived with a label. |
| T7 | P2 | **Test-mode shortcuts.** Test sessions accept OTP `000000` and auto-approve. An integrator who ships a `vq_test_` key, or ignores the `env` field in webhooks, approves anyone. | Integrator behaviour. | Prominent docs. Make test-mode results unmistakable (`env:"test"`, already present). Consider blocking test keys from non-allowlisted origins or IPs. |
| T8 | P3 | **Browser hardening.** CSP allows `'unsafe-inline'` scripts. HSTS is sent only by the API, not by the verify and console apps (Caddy doesn't add it by default). | Final Caddy config. | Use nonce-based CSP in Next.js and add `Strict-Transport-Security` in the Caddyfile for all three sites. |
| T9 | P3 | **Webhook ordering.** Retries with backoff can deliver an older event after a newer one; V4 and V16 can produce duplicates. | Integrator code. | Document "treat webhooks as hints, then GET the session". Add a monotonically increasing `sequence` per session. |
| T10 | P3 | **Scale-out.** The rate limiters live in process memory: they reset on restart and aren't shared between processes. `with_for_update(skip_locked)` does nothing on SQLite. | The deployment shape (more than one API process, SQLite in production). | Move the limiters to Redis or Postgres before scaling out. Never run production on SQLite (V7 fix enforces this). |
| T11 | P3 | **SMS provider.** The Eskiz adapter is untested against the real API, logs in again on every send (no token cache across calls), and has no fallback provider. | The live Eskiz account. | Test in staging, cache the token at module level, alert on SMS failures, and add a second provider. |

---

## 6. Coverage of the 18 requested areas

| # | Area | Result |
|---|---|---|
| 1 | Authentication and authorization | V15, V8, V22. Role checks (`owner_auth`) are correct. |
| 2 | Tenant isolation / IDOR | **No issue found.** Evidence in §3. |
| 3 | Liveness session integrity | V2. CAS and selfie binding are correct. |
| 4 | Replay and frame injection | V2. Challenge replay is blocked (single use, 90 s TTL); injection is not. |
| 5 | Document upload validation | V6, V1 (back side accepted for any type). Content sanitisation is correct. |
| 6 | OCR / MRZ reliability | T3, V1. Names have no check digit, so OCR name errors pass silently. |
| 7 | PINFL validation | V11, T4. |
| 8 | Face matching security | V1, T2. |
| 9 | Rate limiting and abuse | V3, V5, V6, V8, T10. |
| 10 | Database security and encryption | V18, V10. App-level encryption is correct; `review_note` and `external_ref` are plaintext. |
| 11 | Document and biometric retention | V9. |
| 12 | Audit log integrity | V10, V19. |
| 13 | Race conditions | V3, V4, V16, V17. |
| 14 | Webhook security and idempotency | V5, V12, V20, T9. Signatures are correct. |
| 15 | Background task failures and recovery | V20, V21, V16 (lease re-run). `process_session` failures correctly fall back to review. |
| 16 | Secrets management | V13, V22, T6. |
| 17 | Backup and disaster recovery | T5. Nothing exists in the repo. |
| 18 | Production configuration and debug exposure | V7, V14, T8. |

## 7. Suggested order of work

1. **Before any real user:** V1, V7, V3, V4, V6. Keep live auto-approve off, and add the "compare front with MRZ" reviewer rule.
2. **Before launch with Anjir Pay:**
   - V5, V8, V9 (with a written retention policy), V10, V11, V18, V13, V14;
   - T5 (backups and restore test);
   - T2 (face-match calibration).
3. **Before enabling live auto-approval:** a certified liveness SDK (V2 real fix), and MyID/registry or NFC (T1).
4. **Ongoing:** the Low items, dependency scanning (SCA) for npm and pip, and a re-audit after the fixes, run as a full audit with dynamic tests in an isolated environment.

Each fix should land together with the test listed under its finding, written first and seen failing.
