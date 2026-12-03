# VERIQ — Product & Technical Plan

> Status: draft v2 · 2026-11-20
> Goal: build **VERIQ**, a KYC system, for the **Anjir Pay payment system** first, then sell the same platform as a global API (SaaS) on a `.com` domain.
>
> **Known so far:** the team has backend and frontend developers; ML experience is unknown, so the plan assumes none. Anjir Pay has its own server.

---

## 1. Brainstorm summary: what we are building

### 1.1 Core capabilities

| # | Capability | What it proves | Notes |
|---|---|---|---|
| 1 | **Document reading** (passport, ID card, driver's licence) | The document is real and its data is extracted correctly | MRZ, NFC chip, barcode and visual-zone OCR |
| 2 | **Document authenticity** | The document is not forged, edited, printed or shown on a screen | Template checks, recapture detection, NFC passive authentication |
| 3 | **Liveness** | A real, live person is in front of the camera (not a photo, mask, video, deepfake or injected stream) | Passive + active, plus injection-attack detection |
| 4 | **Face match** | The live person is the document holder | Selfie vs. document portrait (or vs. the NFC chip photo, which is much better) |
| 5 | **Phone ownership** | The phone number belongs to *this* person, not just that they can receive an SMS | OTP proves **possession** only. Ownership needs carrier data (see §4) |
| 6 | **Decision engine + manual review** | Approve, decline or send to review, using per-client rules | Reviewers get a case console with an audit trail |
| 7 | **Platform (SaaS)** | Companies can buy and integrate it | API keys, SDKs, webhooks, dashboard, billing, docs |

### 1.2 Two customers, one platform

1. **Anjir Pay (customer zero).** Uzbekistan-first: Uzbek biometric passport and ID card (both have an MRZ and a chip), the PINFL (JSHSHIR) personal number, UZ phone carriers and data localisation in Uzbekistan.
2. **SaaS customers worldwide.** Multi-tenant, region-pinned data, self-serve sandbox, usage-based billing.

**Rule:** Anjir Pay must integrate through the **same public API and SDKs** that external customers will use. No private shortcuts. When Anjir Pay works, the SaaS product already works.

### 1.3 Honest reality check ("all documents in the world")

- **Passports worldwide** are realistic early. Every passport follows ICAO 9303 (MRZ), and most are now ePassports with an NFC chip that we can cryptographically verify.
- **ID cards** are realistic where they have an MRZ (TD1/TD2 format: Uzbekistan, the EU, many others). Others need per-country templates.
- **Driver's licences** have no global standard. US and Canadian licences have an AAMVA PDF417 barcode (easy); EU licences share a common model; everything else is per-country templates.
- Commercial vendors took 5–10 years to cover 10,000+ document templates. Our strategy: **universal methods first** (MRZ, NFC, barcodes), then a **generic OCR + self-hosted vision-model extractor** for unknown documents, then **dedicated templates by demand** (CIS and Turkey first, then the largest SaaS markets).
- **Liveness is the hardest part to make secure.** Selling KYC worldwide realistically requires an **iBeta ISO 30107-3** certification. Plan for it from day one (§7).

---

## 2. Architecture

### 2.1 High-level flow

```
Client backend ──(API key)──► POST /v1/verification-sessions ──► session_id + client_token
       │
End user ──► Web SDK / Mobile SDK / Hosted page (verify.<domain>.com)
       │        • document capture (on-device quality checks: blur, glare, crop)
       │        • NFC chip read (mobile)
       │        • selfie + liveness
       │        • phone number + OTP / silent network auth
       ▼
API Gateway ─► Core API (FastAPI) ─► Encrypted object storage (images)
                    │
                    ├─► Pipeline orchestrator (state machine + job queue)
                    │      ├─ doc-service     (classify → crop → MRZ/barcode/OCR → cross-check → authenticity)
                    │      ├─ nfc-service     (passive auth against the ICAO PKD/CSCA master list)
                    │      ├─ face-service    (detect → quality → liveness → match → 1:N dedup)
                    │      ├─ phone-service   (OTP, SIM-swap, carrier KYC match, number verify)
                    │      └─ screening       (sanctions/PEP, phase 2)
                    ▼
              Decision engine (per-tenant rules) ─► approved / declined / review
                    │
                    ├─► Review console (manual review)
                    └─► Signed webhooks ─► client backend
```

### 2.2 Monorepo layout

```
KYC/
  apps/
    api/          FastAPI core: public API v1, tenants, sessions, decisions, webhooks
    workers/      pipeline workers (doc, nfc, face, phone, screening)
    web/          Next.js: marketing site + developer docs     (<domain>.com)
    console/      Next.js: customer dashboard + review console (app.<domain>.com)
    verify/       Next.js: hosted end-user verification flow   (verify.<domain>.com)
  sdks/
    web/          TypeScript capture SDK (camera, WASM quality checks)
    android/      Kotlin (CameraX, NFC via JMRTD)
    ios/          Swift (AVFoundation, CoreNFC)
    flutter/ react-native/   wrappers (phase 3)
  ml/
    datasets/     dataset manifests only (never raw PII in git)
    training/     training code
    eval/         benchmark harness: FAR/FRR, APCER/BPCER, OCR field accuracy, bias
    models/       model cards + versioned registry pointers
  packages/       shared: OpenAPI spec, generated clients, design system
  infra/          Terraform, Helm charts, ArgoCD
  docs/           this plan, ADRs, threat model
```

The existing `KYC/main.py` FastAPI starter becomes `apps/api`. Small bug: `@app.get("health")` needs a leading slash (`"/health"`).

### 2.3 Tech stack (decided)

| Layer | Choice | Why |
|---|---|---|
| Core API | **Python 3.13 + FastAPI**, Pydantic v2, SQLAlchemy 2 + Alembic | Already started. The ML side is Python anyway, so there is one language across API and ML. Async, OpenAPI out of the box |
| Database | **PostgreSQL 17** with **row-level security** per tenant | Tenant isolation is enforced in the database, not only in code |
| Queue / pipeline | Redis + Dramatiq, verification as an explicit **state machine** in Postgres | Simple to run on-prem in Uzbekistan. Move to Temporal if workflows outgrow it |
| Object storage | S3-compatible (**MinIO** in UZ, S3/GCS in other regions) | Images encrypted per tenant (§5) |
| ML serving | **ONNX Runtime / NVIDIA Triton** on GPU nodes | Fast, framework-independent model serving |
| Secrets / keys | **HashiCorp Vault** (Transit) or a cloud KMS backed by an HSM | Envelope encryption, per-tenant keys |
| Frontend | **Next.js 15 (App Router) + TypeScript + Tailwind v4 + shadcn/ui**, TanStack Query, Zod, next-intl (uz/ru/en/…) | Modern, fast, one framework for all three web apps |
| Docs | Fumadocs (MDX) + API reference generated from OpenAPI | The docs site is part of the product |
| Infra | **Phase 0–2: our own server** with Docker Compose (or single-node k3s), Caddy/Nginx, OpenTelemetry → Prometheus/Grafana/Loki. **Phase 3+:** Kubernetes + Terraform + ArgoCD when we go multi-region | Don't run a full Kubernetes stack on one machine. Logs scrubbed of PII before they are stored |
| Billing (SaaS) | Stripe Billing, usage metered per check | Needs a non-UZ legal entity (§8) |

### 2.4 ML components and licence traps

| Task | Approach | Licence warning |
|---|---|---|
| Document detection/classification | Object detector + classifier (country/type/version) | **Ultralytics YOLO is AGPL-3.0**: use RT-DETR or another Apache/MIT detector, or buy an Ultralytics enterprise licence |
| OCR (Latin, Cyrillic, Arabic, CJK) | PaddleOCR (Apache-2.0) fine-tuned, plus a custom MRZ reader with ICAO checksum validation | OK |
| Unknown documents | Self-hosted vision-language model for field extraction, always cross-checked against MRZ/barcode | **Never send ID images to third-party LLM APIs.** UZ data cannot leave the country |
| Barcodes | PDF417 (AAMVA), QR | zxing-cpp (Apache-2.0) |
| NFC | BAC/PACE, DG1/DG2, Passive Auth (SOD + CSCA), Chip/Active Auth | JMRTD is LGPL (OK when dynamically linked); ICAO PKD membership is paid |
| Face detection | SCRFD / RetinaFace | Check the weights' licence |
| Face recognition | ArcFace-style model | **InsightFace pretrained weights are non-commercial only.** Train on licensed data or license a commercial model |
| Liveness (PAD) | Own passive model + active challenge; Silent-Face-Anti-Spoofing (Apache-2.0) as a baseline only | Needs a large, consented, diverse attack dataset |
| Injection detection | Virtual-camera/emulator detection, Play Integrity / App Attest, stream integrity signals | Required for iBeta and for deepfake defence |
| Recapture/tamper | Screen-moiré, print, photo-substitution and font-consistency models | Built from own collected data |

**Build vs. buy, assuming no in-house ML experience yet:**

| Part | Who builds it | How |
|---|---|---|
| Platform: API, sessions, decision engine, review console, webhooks, billing, SDK shells | **Our backend team** | Normal engineering, where most of the work and the product's value sits |
| Websites: marketing/docs, customer dashboard, hosted verification flow | **Our frontend team** | Next.js |
| MRZ parsing + checksums, PDF417/QR barcodes, NFC passive authentication | **Our backend/mobile devs** | Deterministic code following published standards (ICAO 9303, AAMVA). No ML needed |
| OCR of the visual zone | Backend devs using **ready-made models** | PaddleOCR used as a library; fine-tuning comes later |
| Document classification, recapture/tamper detection | **ML engineer** (hire or contract) | Starts simple (rules + pre-trained models), improves with data |
| Face match | **License for launch** → own model later | A commercially licensed face SDK or model behind our `face-service` interface |
| Liveness | **License a certified SDK for launch** (FaceTec, iProov, Regula and similar) | Building iBeta-grade liveness without ML specialists isn't realistic. Our own model is a phase 4 goal |

Every ML piece sits behind **our own service interface** (`face-service`, `liveness-service`, `doc-service`). Vendors can be swapped for our own models later without changing the API or SDKs.

**Hiring:** hire or contract **one computer-vision ML engineer** by phase 2. Until then, backend devs integrate the licensed SDKs and ready-made models.

---

## 3. Verification pipeline detail

1. **Capture (client side):** auto-capture when the document fills the frame and is sharp with no glare; front and back; on mobile, prompt for NFC when the MRZ shows an ePassport/eID.
2. **Classify:** country, document type, version/series.
3. **Normalise:** crop, perspective correction, orientation.
4. **Extract:** MRZ (with checksums), barcode, then OCR of the visual zone (localised fields, transliteration).
5. **Cross-validate:** MRZ = visual zone = barcode = chip DG1. Any mismatch is a strong fraud signal.
6. **Authenticity:** template layout, security-feature heuristics, recapture/screen detection, photo substitution, expiry, plausibility of age and issue dates.
7. **NFC (best signal):** passive authentication proves the data was signed by the issuing state; chip/active auth proves the chip is not cloned; the DG2 photo becomes the face-match reference.
8. **Face:** quality gate → liveness → 1:1 match against the document/chip portrait → optional 1:N dedup against the tenant's own users (catches one person opening many accounts). Consent is required.
9. **Phone:** see §4.
10. **Decision:** tenant rule set (thresholds, required checks, allowed countries/ages) → `approved` / `declined` / `review`, with machine-readable reason codes.
11. **Retention:** raw images deleted after the tenant's configured window (default 30 days); keep only the result, reason codes and hashes.

---

## 4. Phone-number ownership (the part people usually get wrong)

An SMS OTP proves only that the user can **receive** a message on that number right now. It does not prove the number is registered to them, and SIM swap or SMS interception defeats it. Layered approach:

| Layer | Method | Proves | Availability |
|---|---|---|---|
| 1 | SMS / WhatsApp / Telegram OTP | Possession | Global |
| 2 | **Silent network authentication / Number Verify** (CAMARA API) | The SIM in *this device* holds the number; no OTP to intercept | Carriers on GSMA Open Gateway; growing |
| 3 | **SIM-swap check** (CAMARA SIM Swap) | No recent SIM swap (a key account-takeover signal) | Same as above, plus aggregators |
| 4 | **Carrier KYC Match** (CAMARA KYC Match) | Name / date of birth / document number registered to the number match the verified document | Per carrier; needs a commercial agreement |
| 5 | Aggregators (Twilio Lookup Identity Match, Prove, Telesign, Vonage) | Same as 3–4 through one integration | Coverage varies by country |
| 6 | Risk signals | Line type (VoIP/prepaid), number age, porting history | Aggregators |

**Uzbekistan:** SIM cards are registered to a passport, so the carriers (Ucell, Beeline, Uzmobile, Mobiuz) hold the owner's identity. We need direct agreements, or access through an aggregator or the state, for a "does this number belong to PINFL X?" check. Also evaluate **MyID** (the national biometric identification service used by UZ fintechs), which matches the face against the state database. It may be the fastest regulator-accepted path for Anjir Pay, with our own pipeline running alongside it.

The phone-service is built with a **provider abstraction** (one interface, many carrier/aggregator adapters) so each country plugs in its own provider.

---

## 5. Security architecture (non-negotiable)

**Data protection**
- TLS 1.3 everywhere; mTLS between services.
- **Envelope encryption:** each tenant has its own key encryption key in Vault/KMS (HSM-backed); each image and PII field gets its own data key.
- PII lives in a separate **PII vault** schema. Other services see only tokens. Lookups use blind indexes (HMAC), never plaintext.
- Biometric templates are encrypted and never exported. They are deleted together with the images.
- Region pinning: a tenant's data stays in its region (UZ, EU, US, …), with no cross-region replication of PII.

**Access**
- API keys: prefixed (`sk_live_`, `sk_test_`), shown once, stored as hashes, scoped, rotatable, IP allow-lists.
- Webhooks signed with HMAC-SHA256 plus a timestamp to prevent replay. `Idempotency-Key` header on all POST requests.
- Console: WebAuthn/passkeys + TOTP, SSO (SAML/OIDC) for enterprise customers, RBAC, and **reviewers see PII only inside an assigned case**.
- Staff access: just-in-time, approved, logged. No standing production access.
- **Append-only, hash-chained audit log** for every view, decision and export.

**AppSec**
- Target **OWASP ASVS Level 3**. Threat model (STRIDE) per service, kept in `docs/threat-model/`.
- CI: SAST (Semgrep), dependency scanning, secret scanning, container scanning, SBOM, signed images (cosign).
- Upload hardening: strict MIME/magic-byte checks, re-encode all images, size limits, decoding in a sandboxed worker.
- Rate limits and abuse detection per key, IP and device. WAF in front of the gateway.
- External pentest before Anjir Pay launch and before SaaS launch; bug bounty after the SaaS launch.

**Logs:** never log images, document numbers, names, faces or OTPs. Scrubbing is enforced by middleware and tested.

---

## 6. Public API (v1 sketch)

```
POST   /v1/verification-sessions          create session (checks required, redirect URL, metadata)
GET    /v1/verification-sessions/{id}     status + results + reason codes
POST   /v1/verification-sessions/{id}/cancel
POST   /v1/documents/analyze              server-to-server document analysis
POST   /v1/faces/compare                  1:1 face match
POST   /v1/liveness/sessions              liveness-only flow
POST   /v1/phone/verifications            start phone check (otp | silent | sim_swap | kyc_match)
POST   /v1/phone/verifications/{id}/confirm
GET    /v1/applicants/{id}                end-user profile + history
DELETE /v1/applicants/{id}                right to erasure
Webhooks: verification.completed, verification.review_required, verification.updated, phone.verified
```

Sandbox (`sk_test_`) returns deterministic results for magic test documents, so customers can integrate without real IDs.

**Core data model:** `Tenant`, `Environment` (test/live), `ApiKey`, `Applicant`, `VerificationSession`, `Check` (document/nfc/face/liveness/phone/screening), `Artifact` (encrypted object reference), `Decision`, `ReviewTask`, `RuleSet`, `WebhookEndpoint`, `WebhookDelivery`, `UsageRecord`, `AuditEvent`.

---

## 7. Quality, accuracy and certification

- **Metrics:** face FAR/FRR at fixed thresholds (e.g. FAR 1:10,000 and 1:100,000); liveness APCER/BPCER; OCR field-level exact-match rate; document classification accuracy; end-to-end pass rate and time to decision.
- **Bias testing:** report error rates by age, gender and skin tone; release gates fail on unequal error rates.
- **Data:** collect a consented dataset (paid participants, signed consent, documented retention) including attack samples: prints, screens, masks, replays, deepfakes.
- **Certifications roadmap:** iBeta ISO 30107-3 Level 1 → Level 2 (liveness); NIST FRTE submission (face match, optional, good for sales); ISO 27001; SOC 2 Type I → Type II.

---

## 8. Legal and compliance (needs a lawyer; listed so it gets planned)

- **Uzbekistan:** Law on Personal Data. Uzbek citizens' personal data must be stored on servers physically located in Uzbekistan, so the Anjir Pay deployment runs in a UZ data centre. Central Bank (CBU) customer identification and AML/CFT rules apply to Anjir Pay.
- **SaaS:** GDPR (biometrics are special-category data under Art. 9; requires DPAs, a DPIA and EU data residency), Illinois BIPA and other US state biometric laws, and local rules per target market.
- **Entity:** a `.com` SaaS selling worldwide and taking Stripe payments needs a legal entity in a Stripe-supported country (e.g. UAE, UK, Estonia, US). Decide early because it affects contracts and data-controller roles.
- **Sanctions/PEP screening data:** licences are required for commercial use (e.g. OpenSanctions commercial licence, or a vendor).

---

## 9. Roadmap

Timelines assume a core team of about 6–8 (see §10). Each phase has exit criteria; we don't move on until they are met.

### Phase 0: Foundations (weeks 1–3)
- Monorepo, CI/CD, coding standards, ADR template, OpenAPI-first contract.
- Threat model v1, data classification, retention policy, legal review kickoff (UZ localisation, CBU).
- Infra skeleton: k8s dev cluster, Postgres with RLS, MinIO, Vault, observability with PII scrubbing.
- Core API skeleton: tenants, API keys, sessions, audit log, signed webhooks.
- **Exit:** a session can be created with a test key and a webhook is delivered; security baseline checks pass in CI.

### Phase 1: Anjir Pay MVP (weeks 4–12)
- Documents: **UZ biometric passport + UZ ID card** (MRZ + visual zone + checksums), plus the top foreign passports seen in Anjir Pay's users (any passport via MRZ).
- NFC on Android (passive authentication), using the chip photo for face match.
- Liveness and 1:1 face match through **licensed SDKs** behind our own service interfaces. Pick vendors by week 5 (compare price, on-premise support and UZ data residency).
- Phone: OTP + SIM-swap; carrier KYC match / MyID integration where agreements exist.
- Decision engine v1 + review console v1.
- Web SDK + Android SDK + hosted flow (uz/ru/en).
- Deployed on **Anjir Pay's own server** (it must be physically in Uzbekistan), with encrypted off-site backups also in UZ. Pentest #1.
- **Exit:** Anjir Pay onboards real users in production through the public API; FAR/FRR and pass-rate targets met on the eval set; pentest findings fixed.

### Phase 2: Hardening and region expansion (months 4–6)
- iOS SDK with NFC; injection-attack detection; 1:N duplicate detection.
- Templates for KZ, KG, TJ, RU, TR, AZ, plus EU ID cards; ICAO PKD master list.
- Sanctions/PEP screening; risk scoring; reason-code taxonomy v2.
- Begin iBeta Level 1 preparation.
- **Exit:** fraud-attack test suite passes; pass rate ≥ target across the CIS document set.

### Phase 3: SaaS launch on the `.com` domain (months 6–9)
- Marketing site + developer docs + interactive API reference.
- Customer console: self-serve signup, sandbox, keys, webhooks, rule builder, analytics, team/RBAC, usage and invoices.
- Stripe metered billing; plans (free sandbox, pay-as-you-go, enterprise).
- Multi-region (UZ + EU, then US); Flutter/React Native SDKs.
- Pentest #2, SOC 2 Type I readiness, public status page, SLA.
- **Exit:** an external customer integrates without our help using only the docs.

### Phase 4: Global scale (months 9–18)
- Document coverage expansion by customer demand; AAMVA driver's licences (US/CA).
- iBeta Level 2, ISO 27001, SOC 2 Type II.
- Reusable KYC (verified once, shared with consent), video-KYC with an agent, age verification product, on-prem/private deployment for banks.

---

## 10. Team

**We have:** backend developers and frontend developers.

| Area | Owner |
|---|---|
| Core API, pipeline, decision engine, MRZ/barcode/NFC logic, vendor integrations | Backend team |
| Marketing site + docs, customer console, review console, hosted verification flow, Web SDK | Frontend team |
| Server setup, CI/CD, backups, monitoring, security hardening | One backend dev takes the DevOps role (until a dedicated hire) |

**Gaps to fill:**
1. **Computer-vision ML engineer**: contract by phase 2 (OCR tuning, document classification, fraud detection, later our own face/liveness models).
2. **Mobile developer** (Android/iOS + NFC): needed in phase 1 for the Android SDK. Can be a contractor, or a frontend dev using Flutter/React Native with a native NFC module.
3. **Security**: external pentest firm, before each launch.
4. **Part-time:** lawyer (UZ personal data law + CBU), reviewers for the manual-review queue.

---

## 11. Open questions (answers change the plan)

**Answered:** the name is the Anjir Pay payment system; the team has backend and frontend developers; we have our own server; ML experience is unknown, so the plan assumes none.

1. **Server:** is it physically in Uzbekistan? CPU cores, RAM, disk, GPU (yes/no, which model), OS? Is it shared with the payment system? (KYC should be isolated from payments: a separate VM at minimum.)
2. SaaS brand and `.com` domain name.
3. Is Anjir Pay already licensed by the CBU, and which KYC level does the licence require (simplified vs. full identification)?
4. Can we access **MyID** and/or carrier identity data in Uzbekistan? Who are the contacts?
5. Budget for licences (liveness + face SDK, ICAO PKD, phone aggregators, iBeta testing ≈ tens of thousands of USD per year)?
6. First SaaS target markets after Uzbekistan (CIS? MENA? EU?), which decides which documents come next.
7. Legal entity for the `.com` business.
8. How many backend and frontend devs, and does anyone know Android/iOS?

---

## 12. Next actions (this week)

1. Answer the open questions in §11.
2. Restructure the repo into the monorepo layout (§2.2); move `KYC/main.py` to `apps/api` and fix the `/health` route.
3. Write ADR-001 (stack), ADR-002 (tenant isolation via RLS) and ADR-003 (encryption and key hierarchy).
4. Write the OpenAPI v1 contract for sessions + webhooks before writing any implementation.
5. Start collecting the consented Uzbek document/selfie dataset (consent form first).
6. Contact: MyID, UZ carriers, ICAO PKD, **2–3 liveness/face SDK vendors** (ask about on-premise deployment, pricing per check and UZ data residency), and a lawyer for UZ personal data / CBU rules.
7. Split work: backend team starts the core API + MRZ parser; frontend team starts the hosted verification flow + console skeleton against a mocked OpenAPI server.
