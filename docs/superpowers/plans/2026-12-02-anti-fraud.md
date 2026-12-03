# VERIQ Anti-Fraud (liveness, auto-approval, document fraud) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tell a live person from a photo/screen, auto-approve clean sessions (per tenant and mode), flag forged or reused documents, and document how each check works and what is still missing.

**Architecture:** Liveness is an active challenge: the server issues a random head-turn sequence, the hosted page captures frames from the live camera, and the API checks head pose (YuNet landmarks), one face per frame and the same identity across frames. The frontal frame becomes the selfie. Document fraud checks are pure functions over the parsed MRZ plus a per-tenant document fingerprint. Auto-approval is a tenant setting applied after the decision engine.

**Tech Stack:** FastAPI, SQLAlchemy 2 + Alembic, OpenCV YuNet/SFace (already shipped), Next.js 15 (verify app), pytest.

**Spec:** Agreed in conversation on 2026-12-02 (the user confirmed the three goals and asked to execute). Summary: (A) own baseline liveness behind the existing provider interface, no gallery for the selfie; (B) auto-approval: on by default in test mode, off by default in live mode, switchable per tenant; (C) document fraud signals: UZ PINFL vs MRZ, MRZ logic, document reuse, printed-name signal; (D) `docs/ANTI_FRAUD.md`.

## Global Constraints

- Nothing is auto-approved unless liveness is `passed`, all existing checks pass, no new fraud reason fires, and the tenant's `auto_approve[env]` is true.
- Defaults: `auto_approve = {"test": true, "live": false}`.
- The baseline liveness is **not certified** (no iBeta ISO 30107-3). It is recorded as `scores.liveness_provider = "veriq_basic"` and the docs say so.
- New fraud reasons route to **review**, never decline (OCR can be wrong). Only `liveness_failed` adds a decline path (already in `DECLINE_REASONS`).
- Live camera only for liveness (secure context). Without one, the page says HTTPS is needed. No gallery upload for the selfie.
- All user-facing strings in uz / ru / en (`apps/verify/lib/i18n.ts`).
- No new Python dependencies.
- `apps/api` tests must stay green (87 at the start).

## Review Focus

1. A printed photo or phone screen held up and tilted: the pose ratio must not change enough to pass `left`/`right`. Test: `test_flat_photo_tilt_fails` (Task 2).
2. Two different people across the frames (face swap mid-challenge): `failed` with `identity_changed`. Test: `test_identity_change_fails` (Task 2).
3. Replaying an old challenge or uploading twice: `challenge_used` / `challenge_expired` (409/410). Tests in Task 3.
4. Old clients still posting to `/client/selfie` when liveness is enabled: the session must not reach `approved`; liveness stays `not_verified`. Test: `test_plain_selfie_never_auto_approves` (Task 5).
5. Non-UZB documents or a missing PINFL: PINFL checks are skipped, not failed. Test: `test_pinfl_skipped_for_other_countries` (Task 4).

---

## File map

| File | Responsibility |
|---|---|
| `apps/api/veriq/services/liveness.py` (rewrite) | `LivenessResult`, `estimate_yaw()`, `evaluate_challenge()`, providers `none` / `veriq_basic` |
| `apps/api/veriq/services/face.py` (modify) | expose `detect()` + `embed()` for liveness (already present), add `similarity(a, b)` |
| `apps/api/veriq/services/doc_checks.py` (new) | PINFL checks, MRZ logic checks, `document_fingerprint()` |
| `apps/api/veriq/services/decision.py` (modify) | new input fields: `fraud_reasons: list[str]` |
| `apps/api/veriq/services/pipeline.py` (modify) | use stored liveness result, run doc checks + reuse lookup, apply auto-approve gate |
| `apps/api/veriq/services/autoapprove.py` (new) | `auto_approve_enabled(settings: dict, env: str) -> bool` |
| `apps/api/veriq/api/client.py` (modify) | `POST /client/liveness/start`, `POST /client/liveness` |
| `apps/api/veriq/models.py` + migration `e64f3a5b7c43` | `VerificationSession.liveness_state` (JSON), `doc_fingerprint` (String(64), indexed) |
| `apps/api/veriq/cli.py` (modify) | `set-auto-approve` command |
| `apps/verify/components/Liveness.tsx` (new) | challenge UI + frame capture |
| `apps/verify/app/v/[id]/page.tsx`, `lib/api.ts`, `lib/i18n.ts` (modify) | wire liveness step, strings |
| `apps/console/lib/api.ts` (modify) | labels for new reason codes |
| `docs/ANTI_FRAUD.md` (new), `docs/MVP.md`, `README.md` (modify) | how it works, what is still needed, HTTPS phone testing |

The KYC folder is not a git repository yet, so commit steps are skipped until the user runs `git init`.

---

### Task 1: Data model, migration, auto-approve setting

**Files:** Modify `veriq/models.py`, `veriq/cli.py`; create `migrations/versions/e64f3a5b7c43_liveness_and_fingerprint.py`, `veriq/services/autoapprove.py`; test `tests/test_autoapprove.py`.

**Interfaces:**
- Produces: `VerificationSession.liveness_state: dict` (default `{}`), `VerificationSession.doc_fingerprint: str | None`; `auto_approve_enabled(tenant_settings: dict, env: str) -> bool`.

- [ ] Test: `test_auto_approve_defaults` → `auto_approve_enabled({}, "test") is True`, `auto_approve_enabled({}, "live") is False`; `test_auto_approve_override` → `auto_approve_enabled({"auto_approve": {"live": True}}, "live") is True` and `{"auto_approve": {"test": False}}` with `"test"` is False.
- [ ] Run: `pytest tests/test_autoapprove.py -q` → FAIL (module missing).
- [ ] Implement `autoapprove.py`; add the two columns; migration with `down_revision = "d53e2f4a6b32"`, JSON column `server_default="{}"`, index `ix_verification_sessions_doc_fingerprint`.
- [ ] CLI `set-auto-approve TENANT_ID --env {test,live} --on/--off` updating `tenant.settings["auto_approve"][env]` (copy the dict so SQLAlchemy sees the change) and writing an audit event `tenant.auto_approve_changed`.
- [ ] Run tests → PASS; run `alembic upgrade head` then `downgrade -1` on a scratch SQLite DB → both succeed.

### Task 2: Liveness engine (pose, identity, verdict)

**Files:** Rewrite `veriq/services/liveness.py`; modify `veriq/services/face.py`; test `tests/test_liveness.py`.

**Interfaces:**
- Consumes: `FaceEngine.detect(img) -> np.ndarray (N×15)`, `FaceEngine.embed(img, face) -> np.ndarray`.
- Produces:
  - `estimate_yaw(face_row: np.ndarray) -> float`: `(nose_x - (re_x + le_x)/2) / max(|le_x - re_x|, 1)`, using YuNet columns `re=(4,5) le=(6,7) nose=(8,9)`. Positive means the nose is to the image's right, i.e. the user turned to **their left**.
  - `@dataclass LivenessResult(status: str, reasons: list[str], details: dict)`; status ∈ `passed | failed | inconclusive | not_configured`.
  - `evaluate_challenge(steps: list[str], frames: list[tuple[str, np.ndarray]], engine) -> LivenessResult`; steps ∈ `center | left | right`.
  - `pick_selfie(frames) -> np.ndarray`: the centre frame with the largest face.
  - Constants: `YAW_TURN = 0.18`, `YAW_CENTER = 0.08`, `SAME_PERSON = 0.50`, `MIN_FRAMES_PER_STEP = 2`, `MAX_FRAMES = 15`.

Verdict rules (in order):
1. Any frame with 0 faces → reason `face_not_found` (counts towards `inconclusive`).
2. Any frame with >1 face → `failed`, `multiple_faces`.
3. Each step needs ≥ `MIN_FRAMES_PER_STEP` frames meeting its pose (`center`: |yaw| < 0.08; `left`: yaw > 0.18; `right`: yaw < −0.18), else `failed`, `pose_<step>_not_met`.
4. Every frame's embedding vs the first centre frame's embedding ≥ 0.50, else `failed`, `identity_changed`.
5. `details` records the yaw per frame, min similarity and the frame count.
6. If only rule 1 fired → `inconclusive`; if nothing fired → `passed`.

- [ ] Tests (use a fake engine returning crafted 15-column rows and fixed embeddings, so no model files are needed):
  - `test_estimate_yaw_signs`: nose at the eyes' midpoint → 0; nose shifted +20 px with 100 px eye distance → 0.2.
  - `test_passes_with_correct_poses`: steps `["center","left","right"]`, 3 frames each with yaw 0, 0.25, −0.25 → `passed`.
  - `test_flat_photo_tilt_fails`: all frames yaw ≈ 0.02 (a flat photo keeps the ratio) → `failed`, `pose_left_not_met` in reasons.
  - `test_wrong_order_fails`: frames labelled `left` actually yaw −0.25 → `failed`.
  - `test_identity_change_fails`: the `right` frames carry an orthogonal embedding → `failed`, `identity_changed`.
  - `test_multiple_faces_fails`, `test_no_face_is_inconclusive`.
- [ ] Run → FAIL; implement; run → PASS.
- [ ] Keep `get_liveness_provider(name)`: `"none"` → `NoLiveness` (returns `LivenessResult("not_configured", [], {})`), `"veriq_basic"` → `BasicLiveness(engine)` wrapping `evaluate_challenge`. Unknown → `ValueError`.

### Task 3: Liveness endpoints

**Files:** Modify `veriq/api/client.py`, `veriq/api/schemas.py`, `veriq/config.py`; test `tests/test_liveness_api.py`.

**Interfaces:**
- Consumes: Task 1 columns, Task 2 `get_liveness_provider`, `pick_selfie`.
- Produces:
  - `POST /client/liveness/start` → `{"challenge_id": str, "steps": [...], "expires_in": 90}`. The steps are always `"center"` first, then `left` and `right` in random order (`secrets.SystemRandom().shuffle`). Stores `liveness_state = {"challenge_id", "steps", "issued_at", "used": False, "attempts": n}`. When attempts reach 3 → 429 `liveness_attempts_exceeded`.
  - `POST /client/liveness` multipart: form `challenge_id`, form `labels` (JSON list, one step per file), files `frames` (2..15). Each frame goes through `sanitize_image`. Errors: unknown or different challenge → 409 `challenge_mismatch`; already used → 409 `challenge_used`; older than 90 s → 410 `challenge_expired`; bad label count → 422.
  - Runs the provider in `asyncio.to_thread`. Stores `liveness_state.result = {status, reasons, details}` and `used=True`. On `passed`/`inconclusive`, saves the `pick_selfie` frame as the `selfie` artifact (through `_store`'s encryption path, refactored into `_store_bytes(ctx, db, settings, kind, data)`). Returns `{"status", "reasons", "retry": status != "passed" and attempts < 3}`.
  - Setting `liveness_provider` default stays `"none"`; `.env.example` and README document `VERIQ_LIVENESS_PROVIDER=veriq_basic`.
- [ ] Tests (monkeypatch the provider to a stub returning a chosen status, so no model files are needed):
  - `test_liveness_start_returns_center_first`
  - `test_liveness_pass_stores_selfie` → `/client/session` shows `steps.selfie == True`
  - `test_liveness_challenge_single_use` → second POST 409 `challenge_used`
  - `test_liveness_challenge_expired` (freeze `issued_at` 120 s back) → 410
  - `test_liveness_attempts_limit` → 4th start → 429
- [ ] Run → FAIL; implement; run → PASS.

### Task 4: Document fraud checks

**Files:** Create `veriq/services/doc_checks.py`; test `tests/test_doc_checks.py`.

**Interfaces:**
- Consumes: `MRZResult` (`issuing_country, document_number, birth_date, sex, expiry_date, personal_number`).
- Produces:
  - `pinfl_checks(m: MRZResult) -> list[str]`: only when `issuing_country == "UZB"`. Take the first 14-digit run in `personal_number`; none → `[]` (some documents omit it). Digit 1: `1/2 → 1800s`, `3/4 → 1900s`, `5/6 → 2000s`; odd = M, even = F; any other digit → `pinfl_invalid`. Digits 2–7 = DDMMYY. Reasons: `pinfl_birth_date_mismatch`, `pinfl_sex_mismatch`, `pinfl_invalid`.
  - `mrz_logic_checks(m: MRZResult, today: date) -> list[str]`: `birth_date_in_future`, `birth_date_implausible` (age > 120), `expiry_implausible` (expiry > today + 20 years), `document_number_format` (UZB only, must match `^[A-Z]{2}\d{7}$`).
  - `document_fingerprint(m: MRZResult, key: bytes) -> str | None`: HMAC-SHA256 hex of `f"{issuing_country}|{document_number}"`. `None` if either is empty. Key = `settings.api_key_pepper_bytes`.
- [ ] Tests:
  - `test_pinfl_matches` (PINFL `31507951234567`, birth 1995-07-15, M → `[]`)
  - `test_pinfl_birth_mismatch` (MRZ birth 1995-07-16)
  - `test_pinfl_sex_mismatch` (sex F with digit 3)
  - `test_pinfl_invalid_century` (digit 9)
  - `test_pinfl_skipped_for_other_countries` (KAZ)
  - `test_logic_future_birth`
  - `test_uz_document_number_format` (`AA1234567` ok, `A12345678` flagged)
  - `test_fingerprint_stable_and_keyed` (same input/key equal; another key differs; empty number → None)
- [ ] Run → FAIL; implement; run → PASS.

### Task 5: Pipeline + decision integration

**Files:** Modify `veriq/services/decision.py`, `veriq/services/pipeline.py`; tests `tests/test_decision.py`, `tests/test_api.py`.

**Interfaces:**
- Consumes: Tasks 1, 2, 4.
- Produces:
  - `DecisionInput.fraud_reasons: list[str] = field(default_factory=list)`, appended to the reasons as-is (so they route to review).
  - Pipeline:
    - Liveness comes from `s.liveness_state.get("result", {}).get("status", "not_configured")`. If the provider is `"none"`, keep `not_configured`.
    - Doc checks run when the MRZ is found.
    - The fingerprint is saved on the session. If another session of the same tenant **and env** with the same fingerprint, a different `external_ref` and status `approved` exists → `document_used_by_other_user`.
    - After `decide`, when the decision is `approved` and `auto_approve_enabled(...)` is false → `Decision("review", ["auto_approve_disabled"])`.
    - `scores` gain `liveness_provider`, `liveness_reasons`, `fraud_reasons`.
- [ ] Tests:
  - `test_fraud_reason_routes_to_review` (decision unit)
  - `test_auto_approve_disabled_in_live` and `test_auto_approve_on_in_test`: API tests that monkeypatch `pipeline._analyze` to return an all-good result, so they need no models or real document.
  - `test_plain_selfie_never_auto_approves`: provider `veriq_basic`, selfie via `/client/selfie` → `liveness_not_verified`.
  - `test_document_reuse_flagged`: two sessions with the same patched MRZ and different `external_ref`, the first approved → the second has `document_used_by_other_user`.
- [ ] Run the full suite → all PASS (87 + new).

### Task 6: Hosted page liveness step

**Files:** Create `apps/verify/components/Liveness.tsx`; modify `apps/verify/app/v/[id]/page.tsx`, `apps/verify/lib/api.ts`, `apps/verify/lib/i18n.ts`, `apps/verify/components/Camera.tsx`.

**Interfaces:**
- Consumes: Task 3 endpoints via the `/api/client/*` rewrite.
- Produces:
  - `api.livenessStart(): Promise<{challenge_id: string; steps: string[]; expires_in: number}>`
  - `api.livenessSubmit(challengeId: string, frames: {label: string; blob: Blob}[]): Promise<{status: string; reasons: string[]; retry: boolean}>`
  - `<Liveness t busy onDone={() => void} />`

Behaviour:
- Opens the front camera with `getUserMedia`. If there is no secure context or permission is refused → show `t.livenessNeedsHttps` and no capture button.
- For each step: show a big arrow and instruction (`t.lookStraight`, `t.turnLeft`, `t.turnRight`; the preview is mirrored, so the arrow points the way the user sees). Wait 1200 ms, then grab 3 frames 300 ms apart (canvas → JPEG 0.85, longest side 960 px).
- Submit. On `passed` → `onDone()`. On `retry` → show the reason (`t.livenessRetry`) and a retry button. Otherwise → `t.livenessFailed`.
- In `Camera.tsx`, hide "upload instead" when `mode === "selfie"`.
- The page uses `<Liveness>` in the face step when `/client/session` reports `liveness: true`. Add the `"liveness": settings.liveness_provider != "none"` field in `get_state` (Task 3 file). Otherwise keep the old selfie camera.
- [ ] `npx tsc --noEmit` in `apps/verify` → no errors; `npm run build:verify` (or `npx next build`) → success.
- [ ] Playwright smoke (existing phone E2E script under the scratchpad, using a fake camera via `--use-fake-device-for-media-stream`): the liveness step renders and submits frames. With a fake camera the expected server result is `failed`/`retry`, which proves the round trip.

### Task 7: Console labels, docs, phone HTTPS

**Files:** Modify `apps/console/lib/api.ts`, `docs/MVP.md`, `README.md`; create `docs/ANTI_FRAUD.md`.

- [ ] Console reason labels for: `pose_*`, `identity_changed`, `multiple_faces` (liveness), `pinfl_*`, `birth_date_*`, `expiry_implausible`, `document_number_format`, `document_used_by_other_user`, `auto_approve_disabled`. Show `scores.liveness_provider`.
- [ ] `docs/ANTI_FRAUD.md`: for each check, what it catches, how it works, what it cannot catch and what it needs next:
  - liveness: replay, deepfake, injection, bent photo, masks → certified SDK + iBeta
  - document: NFC passive authentication, MyID, template/hologram checks, visual-zone OCR
  - auto-approval policy
  - thresholds to calibrate on real consented data
- [ ] README: `VERIQ_LIVENESS_PROVIDER=veriq_basic`; phone testing over HTTPS (`next dev --experimental-https` on the verify app; the phone must accept the dev certificate, or use a tunnel).
- [ ] MVP.md gap #1 updated (baseline liveness exists, uncertified); new gaps listed.
- [ ] Final: `pytest -q` in `apps/api` → all pass; `npx tsc --noEmit` in `apps/verify` and `apps/console` → clean.
