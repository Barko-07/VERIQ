# VERIQ

Identity verification (KYC) platform. First customer: **Anjir Pay**. Later sold as an API on a `.com` domain.

The MVP reads passports and ID cards (ICAO 9303 machine-readable zone), compares the selfie with the document photo, confirms the phone number by SMS code, decides `approved` / `declined` / `review`, and gives reviewers a console to decide uncertain cases.

```
apps/api       FastAPI backend + background worker (Python 3.13)
apps/verify    Hosted verification flow for end users (Next.js, uz/ru/en)   :3000
apps/console   Review console + API keys + webhooks (Next.js)              :3001
deploy/        Docker Compose stack for the Anjir Pay server (Postgres, Caddy HTTPS)
docs/          PLAN.md (full roadmap), MVP.md (what is built, what is not, review checklist)
```

## Run locally

Requirements: Python 3.13, Node 22+.

```bash
# 1. Backend
cd apps/api
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt -r requirements-dev.txt     # Linux/macOS: .venv/bin/pip
echo VERIQ_ENV=development > .env
.venv/Scripts/python -m veriq.cli gen-keys >> .env
.venv/Scripts/python -m veriq.cli create-tenant "Anjir Pay" --owner-email you@anjirpay.uz
#   -> prints a test API key (shown once)

.venv/Scripts/python -m uvicorn veriq.main:app --port 8000     # terminal 1
.venv/Scripts/python -m veriq.worker                          # terminal 2

# 2. Frontends (from the repo root)
npm install
npm run dev:verify      # terminal 3, http://localhost:3000
npm run dev:console     # terminal 4, http://localhost:3001  (log in with the owner email)
```

Local development uses SQLite and stores encrypted images in `apps/api/storage/`. API docs are at http://localhost:8000/docs (disabled in production).

## Try a verification

```bash
curl -X POST http://localhost:8000/v1/verification-sessions \
  -H "Authorization: Bearer vq_test_..." \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: user-1001-attempt-1" \
  -d '{"external_ref": "user-1001", "redirect_url": "https://anjirpay.uz/kyc/done"}'
```

Open the returned `verification_url` on a phone or in a browser. Test keys never send real SMS: the code is always `000000`.

Then read the result from your server:

```bash
curl http://localhost:8000/v1/verification-sessions/<id> -H "Authorization: Bearer vq_test_..."
```

## Test on a phone (same Wi-Fi)

1. Put the phone and computer on the same network. **Campus, office and café Wi-Fi usually block devices from reaching each other** ("client isolation"): use the phone's hotspot and connect the computer to it.
2. In `apps/api/.env` set `VERIQ_VERIFY_BASE_URL=auto` (development only; the API then uses the computer's current network address) and restart the API.
3. Start the verify app on all interfaces: `npx next start -p 3000 -H 0.0.0.0` (in `apps/verify`, after `npx next build`).
4. In the console click **Test on phone** and scan the QR code with the phone's camera. The SMS code is `000000` in test mode.

**Liveness (head-turn check).** Add `VERIQ_LIVENESS_PROVIDER=veriq_basic` to `apps/api/.env` and restart the API and worker. The face step then asks the user to look straight, then turn left, turn right and look up (random order), and there is no file upload. It needs a live camera, so on a phone run the verify app over HTTPS: `npx next dev -p 3000 -H 0.0.0.0 --experimental-https` (accept the development-certificate warning on the phone). Auto-approval: `python -m veriq.cli set-auto-approve <tenant_id> --env live --on|--off` (default: on in test, off in live). How it all works and what it doesn't stop: [docs/ANTI_FRAUD.md](docs/ANTI_FRAUD.md).

**Integrating (Anjir Pay and other companies).** API and webhook contract, session lifecycle, WebView setup for Android and iOS, and the pilot checklist: [docs/INTEGRATION_ANJIR_PAY.md](docs/INTEGRATION_ANJIR_PAY.md).

Over plain HTTP the browser doesn't allow a live camera preview, so the page opens the phone's own camera app instead. Production runs on HTTPS (Caddy) and shows the live preview with the document frame. If the phone can't open the page, check that it is on the same Wi-Fi, that the router doesn't isolate clients ("AP isolation"), and that Windows Firewall allows Node.js.

## API summary

| Who | Auth | Endpoints |
|---|---|---|
| Customer's server | `Authorization: Bearer vq_test_…` / `vq_live_…` | `POST/GET /v1/verification-sessions`, `GET /v1/verification-sessions/{id}`, `POST …/{id}/cancel`, `POST/GET/DELETE /v1/webhook-endpoints` |
| End user's browser | short-lived client token (in the verification URL fragment) | `/client/session`, `/client/document`, `/client/selfie`, `/client/phone/send`, `/client/phone/verify`, `/client/submit` |
| Console staff | httpOnly cookie + `X-Veriq-Console: 1` header | `/console/*` |

**Webhooks:** events `verification.completed`, `verification.review_required`, `verification.canceled`. Payloads contain no personal data; fetch details with your API key. Verify the `Veriq-Signature: t=<unix>,v1=<hex>` header: `HMAC-SHA256(secret, "<t>.<raw body>")`, and reject timestamps older than 5 minutes.

## Tests

```bash
cd apps/api && .venv/Scripts/python -m pytest -q
```

## Deploy to the Anjir Pay server

See [deploy/](deploy/). Short version, on the server (Ubuntu + Docker):

```bash
cd deploy
cp .env.example .env            # fill in domains, both DB passwords, Eskiz credentials
docker compose run --rm --no-deps api python -m veriq.cli gen-keys   # paste into .env
docker compose up -d --build    # "migrate" applies migrations once, then api/worker start
docker compose exec api python -m veriq.cli create-tenant "Anjir Pay" --owner-email you@anjirpay.uz
docker compose exec api python -m veriq.cli set-countries <tenant_id> UZB
```

Database roles: the superuser (`POSTGRES_PASSWORD`) is used only by the one-shot `migrate`
container. The API and worker connect as `veriq_app` (`POSTGRES_APP_PASSWORD`): no DDL, and
`audit_events` is append-only. The role is created by `deploy/postgres-init/` when the
database volume is first initialised.

**Back up `VERIQ_MASTER_KEY` offline.** Without it, every stored image and document is unreadable.

## Third-party models

| Model | Use | Licence |
|---|---|---|
| YuNet (`face_detection_yunet_2023mar.onnx`, OpenCV Zoo) | face detection | MIT |
| SFace (`face_recognition_sface_2021dec.onnx`, OpenCV Zoo) | face embeddings | Apache-2.0 |
| RapidOCR (PaddleOCR models) | text recognition | Apache-2.0 |
