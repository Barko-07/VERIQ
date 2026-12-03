# VERIQ MVP: status and review checklist

> Date: 2026-11-20. Built by Claude Code; to be reviewed and fixed by the Anjir Pay backend team.

## What works (verified)

| Area | What it does | How it was verified |
|---|---|---|
| Document reading | Finds and parses the MRZ on passports (TD3), ID cards (TD1) and TD2. Every check digit is validated; PINFL is extracted. Tries all four rotations; reads the ID-card back first | 11 unit tests incl. ICAO specimens, OCR noise, long document numbers, an Uzbek passport whose line 2 has no `<` filler; OCR test on a rendered image; browser test |
| Face match | Finds the largest face on the document and in the selfie and gives a cosine similarity score | Runs; **accuracy not measured yet** (see gaps) |
| Phone | SMS code (6 digits, HMAC-hashed, 5-minute expiry, 5 attempts, 60 s resend cooldown, 3 sends per session, 5 per number per hour). Eskiz.uz adapter | API tests; Eskiz adapter **not tested against the live service** |
| Decision engine | `approved` only when every check passes; `declined` on expired document, under 18, clear face mismatch, failed liveness; everything uncertain goes to `review` | 12 unit tests |
| Server API | Sessions (create with idempotency key, get, list, cancel), webhook endpoints | Integration tests |
| Webhooks | Signed (`Veriq-Signature`), no personal data in payload, retries with backoff (8 attempts), SSRF check | Integration test verifies the signature |
| Hosted flow | Consent, document type, camera capture (or file upload), selfie, phone + code, review, result. Uzbek / Russian / English | Playwright run on a 390 px phone viewport |
| Review console | Login, review queue, case page with photos and extracted data, approve/decline with note, API keys, webhooks | Playwright run |
| Security | AES-256-GCM envelope encryption (per-tenant key) for images, phone, extracted data and webhook secrets; API keys stored as HMAC digests; argon2id passwords; hash-chained audit log; upload re-encoding (strips EXIF, blocks non-images); CSRF header + SameSite=Strict cookie; tenant and test/live isolation; security headers + CSP | Tests: tamper detection, isolation, encrypted-at-rest, revoked keys, CSRF |
| Ops | Postgres-backed job queue with leases, retention job (deletes images after 30 days), session expiry, Alembic migration, Docker Compose + Caddy HTTPS | Migration applied to a fresh DB; Compose file **not run yet** (no Docker on the dev machine) |

Test suite: **78 passing** (`cd apps/api && .venv/Scripts/python -m pytest -q`).

Accuracy on documents from all 264 ICAO issuing codes and on face pairs: see [BENCHMARK.md](BENCHMARK.md).

## Known gaps (must be done before real customers)

1. **Liveness is basic and uncertified.** Since 2026-12-02 there is a head-turn challenge (`VERIQ_LIVENESS_PROVIDER=veriq_basic`). It rejects still photos and frozen screens, but not video replays, deepfakes, masks or injected camera streams. Auto-approval is off in live mode by default. Next step: license a certified SDK (iBeta Level 2) behind the same interface. See [ANTI_FRAUD.md](ANTI_FRAUD.md).
2. **Face-match accuracy is measured only on public data.** Thresholds were calibrated on 6,000 LFW pairs (match 0.42 / decline 0.10, see [BENCHMARK.md](BENCHMARK.md)). Re-calibrate on consented Uzbek document/selfie pairs before trusting automatic decisions.
3. **Phone ownership is possession only.** The SMS code proves the user has the phone now, not that the number is registered to them. Carrier/MyID checks are still to do (PLAN §4).
4. **No visual-zone OCR cross-check.** Only the MRZ is read; printed fields aren't compared against it yet.
5. **No NFC chip reading, no mobile SDK.** Web flow only.
6. **Console:** no 2FA, no password reset, no "invite reviewer" screen (staff are created with the CLI).
7. **Rate limiters are in memory.** Correct for one API process only; move to Redis before running several.
8. **Tenant isolation is enforced in code**, covered by tests. Postgres row-level security is planned as a second layer.
9. **Master key lives in `.env`.** Move it to Vault or an HSM.
10. **Retention deletes photos but keeps the encrypted extracted data.** Decide the retention period for results with your lawyer.
11. **Webhook SSRF check** resolves DNS, then connects separately (DNS-rebinding window). Pin the resolved IP when hardening.
12. **Docker deployment untested.** Run `docker compose up --build` on the server and fix anything that breaks.
13. **Document forgery checks are data-level only** (PINFL vs MRZ, date logic, UZ number format, reuse across users). No NFC chip, no MyID register check, no hologram/template check. See [ANTI_FRAUD.md](ANTI_FRAUD.md) §3.
14. **Liveness thresholds are not calibrated on real phone sessions.** Measure on 100–200 consented sessions before enabling live auto-approval.

## Review checklist for the backend team

- [ ] Run the tests; read `tests/test_api.py` to learn the flows.
- [ ] Read `veriq/services/decision.py`: are these the rules Anjir Pay's compliance team wants?
- [ ] Read `veriq/security/` and `veriq/services/vault.py`: key handling and encryption.
- [ ] Check every `/console` and `/v1` query filters by `tenant_id` (and `env` for `/v1`).
- [ ] Test the Eskiz adapter with real credentials on a test number.
- [ ] Try real Uzbek passports and ID cards (with consent): note MRZ read rate and face scores.
- [ ] Deploy with Docker Compose on the server; confirm HTTPS, backups of the `pgdata` and `storage` volumes, and an offline copy of `VERIQ_MASTER_KEY`.
- [ ] Run `python -m veriq.cli verify-audit` after some activity.

## Where things live

```
apps/api/veriq/mrz.py                 ICAO 9303 parser + MRZ finder
apps/api/veriq/services/document.py   OCR -> MRZ
apps/api/veriq/services/face.py       face detection + match
apps/api/veriq/services/decision.py   decision rules
apps/api/veriq/services/pipeline.py   runs all checks for a session
apps/api/veriq/api/server.py          customer API (/v1)
apps/api/veriq/api/client.py          end-user flow API (/client)
apps/api/veriq/api/console.py         console API (/console)
apps/api/veriq/worker.py              background jobs
apps/verify/app/v/[id]/page.tsx       hosted verification flow
apps/console/app/(app)/               console pages
```

## Security review 2026-11-28 (Cloudflare security-audit skill, guidance mode)

Focused source review of authentication, uploads, tenant isolation, the code flow, webhooks and the phone-testing features.

**Fixed (each with a regression test):**
1. **Test key could take over a live session.** The `Idempotency-Key` lookup ignored test/live mode, so a test-mode key replaying a live session's key received that live session and its client token. Lookup and unique constraint now include the mode (migration `c42d1e3f5a21`).
2. **Forged client IP in production.** The API trusted `X-Forwarded-For` from anyone (`--forwarded-allow-ips='*'`), letting attackers bypass the per-IP login limit. Now trusted only from Caddy at a fixed address (`deploy/docker-compose.yml`).
3. **Test decisions reached live webhooks.** Webhook endpoints now belong to one mode, and only receive events from that mode (migration `d53e2f4a6b32`). **Integration note:** register separate test and live webhook URLs.

**Still open (lower risk):**
- Logging out deletes the console cookie but does not revoke the token (valid up to 8 h if stolen). Add a server-side session list or token version.
- Webhook delivery re-resolves DNS after the SSRF check (DNS-rebinding window). Pin the checked IP when connecting.
- The verify and console apps allow inline scripts in their CSP (`'unsafe-inline'`). Move to nonces.
- In-memory rate limiters work for one API process only (move to Redis before scaling out).
