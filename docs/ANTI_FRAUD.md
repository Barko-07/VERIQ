# VERIQ anti-fraud: how each check works and what is still missing

> Written 2026-12-02. Audience: the Anjir Pay backend team, compliance and reviewers.
> Code: `apps/api/veriq/services/liveness.py`, `doc_checks.py`, `autoapprove.py`, `pipeline.py`.

## Summary

| Question | Answer today |
|---|---|
| Can VERIQ tell a live person from a photo? | **Partly.** A head-turn challenge rejects a still photo or a frozen screen, including a photo turned or rotated by hand. Tested end to end in a browser (rejected with `pose_left_not_met`, `pose_right_not_met`) and on real face photos (see §1). It is **not certified**. It does not stop replayed videos, deepfakes, masks, or frames sent straight to the API instead of from a camera. |
| Does it approve automatically? | **Yes, when every check passes**, and only if the tenant allows it for that mode. Default: on in test mode, **off in live mode**. |
| Can it detect forged documents? | **Some forgeries.** It catches edited data that breaks Uzbek PINFL rules, impossible dates, wrong Uzbek document number formats, and one document used by several users. It does not check holograms, the chip, or the state register. |

---

## 1. Liveness: live person vs photo or screen

Enable it with `VERIQ_LIVENESS_PROVIDER=veriq_basic` (default `none`).

**Flow**
1. `POST /client/liveness/start`: the server picks a random order of head moves (left, right, up), always starting with "look straight" (for example: straight → up → right → left). Each challenge is single-use and valid for 90 seconds. There are 3 attempts per session.
2. The hosted page opens the **live front camera** and shows each instruction. About 1.2 s after each prompt it grabs 3 frames. The page offers no file upload for the face step. A custom HTTP client can still post any images to the API (see "does not stop").
3. `POST /client/liveness` sends the frames with their step labels. The challenge is atomically marked used before checking, so it can't be replayed. All writes to the liveness state are compare-and-set, so parallel requests can't reset the attempt counter.

**Checks, frame by frame**

| Check | How | Stops |
|---|---|---|
| One face only | YuNet face detector | someone holding a photo next to their face, helpers |
| Head pose follows the instructions | Yaw = the nose's offset from the eyes' midpoint, measured **along the eye line** (so rotating the image doesn't count) ÷ eye distance (YuNet landmarks). Frames whose eye line is tilted more than **15°** count as no pose. "Left"/"right" must move at least **0.18** from the user's own "straight" value; "straight" must be within **0.12**. | still photos and frozen screens. Turning a flat photo away squeezes the whole picture evenly, and rotating it in its own plane is removed by measuring along the eye line, so neither looks like a head turn. |
| Head raised for "look up" | Pitch = where the nose sits between the eye line (0) and the mouth (1), measured perpendicular to the eye line. "Up" must drop at least **0.08** below the user's own "straight" value (a 3D face model gives ~0.07 at 10° and ~0.11 at 15°; LFW frontal faces: median 0.58, p5–p95 0.52–0.63), without a sideways turn at the same time. | a photo tipped back (squeezed evenly top to bottom, so the ratio stays put), and replaying a set of ordinary photos: few everyday photos show a raised head. |
| Random order | server-chosen, unknown in advance | pre-recorded videos that turn in a fixed order (partly) |
| Same person throughout | SFace embedding of every frame vs the first "straight" frame, cosine ≥ **0.50** | swapping faces or people between steps |

The best "straight" frame becomes the selfie used for the face match, so the matched face is the one that passed liveness. The pass is **bound to that exact frame** (its SHA-256 is stored with the result). If the selfie is replaced in any way afterwards, for example through the old `/client/selfie` endpoint, the pass shows as `superseded` and the session goes to review. A failed result is never erased.

**Results:** `passed`, `failed` (wrong poses, several faces, identity changed), or `inconclusive` (a face was missing in some frames, e.g. too dark). Only `passed` counts.
- After a failure the user may retry, up to 3 attempts per session.
- If the last attempt fails, the session is **declined** right away (`liveness_failed`) and a `verification.completed` webhook is sent.
- If the last attempt is inconclusive, the selfie is kept and a reviewer decides.

**What it does NOT stop (be honest with compliance)**

| Attack | Why it gets through | What stops it |
|---|---|---|
| Video replay of the real person turning their head, played on a screen | Poses look real; random order only helps if the video can't be re-cut fast | Screen/moiré and reflection detection, certified passive liveness |
| Two or three photos of the same person in different poses, swapped quickly | Each frame shows a plausible pose and the same identity | Motion continuity, depth, certified SDK |
| Deepfake / face-swap apps, virtual cameras ("injection attacks") | The browser can't tell a virtual camera from a real one | Injection-attack detection, native mobile SDK with device integrity checks |
| Frames sent straight to the API by a script (e.g. a real head-turn video of the victim, cut into frames and labelled) | Nothing proves the frames came from a live camera | Same as above: a certified SDK whose capture is signed on the device |
| Silicone masks, 3D-printed heads | Real 3D shape turns correctly | Texture/skin analysis in certified SDKs |

**Photo-attack test on real models:** 40 real face photos (LFW), shown upright for "straight" and then rotated by hand ±12°, ±20°, ±25° and ±30° for "left"/"right", both directions. **0 of 320 attempts passed.** Before eye-line correction, 11 of 40 passed at ±25°; this was found in the code review and fixed.

**Calibration note:** thresholds were checked against 600 LFW photos (median |yaw| of everyday photos is 0.09, hence the 0.12 "straight" limit and turns measured relative to the user's own centre). The "look up" limit (0.08) comes from a 3D face model, not from real sessions. None of them have been calibrated on real phone sessions yet. Collect 100–200 consented real sessions and check how many genuine users fail, before turning auto-approval on in live mode.

**What's needed for production-grade liveness**
- A **licensed, certified SDK** (iBeta ISO 30107-3 Level 2: FaceTec, iProov, Regula, etc.), plugged in behind `get_liveness_provider()`. The interface is ready: `evaluate(steps, frames) -> LivenessResult` and `pick_selfie(frames)`.
- **HTTPS everywhere.** Browsers only give the page a live camera on HTTPS (or `localhost`).
- A **native mobile SDK** (Android/iOS) for injection-attack resistance.

---

## 2. Automatic approval

A session is approved automatically only when **all** of these hold:
- MRZ found, check digits valid, document type as selected, not expired, age ≥ minimum;
- one face in the selfie, face found on the document, face match ≥ 0.42;
- liveness `passed`;
- phone confirmed by SMS (when the session requires a phone, which is the default);
- no document fraud reason (section 3);
- **and** the tenant allows auto-approval for that mode.

Switch:
```bash
python -m veriq.cli set-auto-approve <tenant_id> --env live --on    # or --off
```
Defaults: test = on, live = off. When it's off, a clean session goes to review with the reason `auto_approve_disabled` ("all checks passed, a reviewer confirms"). Each change is written to the audit log.

**Recommendation:** keep live auto-approval **off** until (1) a certified liveness SDK is in place, or the basic check has been measured on real users, and (2) compliance has signed off on the rules in `decision.py`.

---

## 3. Forged and reused documents

All of these send the session to **review**, never to decline: OCR can misread a character, and a reviewer should look first.

| Reason | Check | Catches |
|---|---|---|
| `pinfl_birth_date_mismatch`, `pinfl_sex_mismatch`, `pinfl_invalid` | Uzbek documents only. PINFL digit 1 = century and sex (1/2 = 1800s, 3/4 = 1900s, 5/6 = 2000s; odd = male); digits 2–7 = birth date DDMMYY. Compared with the MRZ birth date and sex. | Someone edits the birth date (e.g. to look older) or the sex but not the PINFL, or the other way round. Check digits are recalculated by forgers, but PINFL consistency often isn't. |
| `expiry_implausible` (and `birth_date_in_future`, `birth_date_implausible` as safety nets) | Expiry more than 20 years ahead. The birth-date checks rarely fire, because the MRZ only stores 2-digit years and the parser already places birth years in the past. | Crudely generated documents |
| `document_number_format` | Uzbek documents: 2 letters + 7 digits | Invented numbers |
| `document_used_by_other_user` | Keyed fingerprint (HMAC-SHA256) of country + document number. Flagged when the same tenant, in the same mode, already **approved** this document for a different `external_ref`. Sessions without an `external_ref` always count as a different user, so send `external_ref`. The number itself is not stored in plain text. | One stolen or rented passport used to open many accounts |

**Not covered yet, and what each needs**

| Gap | Needed |
|---|---|
| **Chip check (strongest signal).** Uzbek passports and ID cards have an NFC chip whose data is digitally signed by the state. | Mobile app with NFC (Android: JMRTD), ICAO PKD / CSCA certificates. Passive authentication proves the data is genuine, and the chip photo is a much better face-match reference. |
| **State register check (what MyID does)** | Agreement with MyID or the relevant state service. Compare the selfie with the register photo and confirm the PINFL exists and belongs to this person. |
| Printed text vs MRZ (visual zone) | Full-page OCR of printed names and dates, compared with the MRZ. Catches a pasted MRZ strip and fixes name misreads. |
| Holograms, fonts, layout, photo substitution | Per-document templates or a trained model (ML engineer). |
| Photo of a screen or a printout of the document | Recapture detection (moiré, reflections). Needs a labelled dataset to calibrate. |
| PINFL check digit | Confirm the official algorithm, then add it. |

---

## 4. Testing on a phone

The liveness step needs a live camera, which needs HTTPS (or `localhost`).
- **Same computer:** open `http://localhost:3000/...`: works.
- **Phone on the same network:** run the verify app with HTTPS, `npx next dev -p 3000 -H 0.0.0.0 --experimental-https`. The phone shows a certificate warning for the development certificate; accept it to continue. Alternatively use an HTTPS tunnel. Use test data only.
- **Production:** Caddy serves HTTPS, so nothing extra is needed.

## 5. Next steps, in order

1. Run 100–200 consented real sessions with `veriq_basic`; measure the genuine-user failure rate per step; adjust `YAW_TURN` / `YAW_CENTER`.
2. Choose a certified liveness vendor (price per check, on-premise option, data stays in Uzbekistan).
3. Contact MyID about register access.
4. Build the Android app with NFC chip reading.
5. Add full-page OCR for the printed-name check.
