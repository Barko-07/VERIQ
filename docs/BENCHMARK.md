# VERIQ accuracy benchmark: worldwide documents and face match

> Date: 2026-11-23. Code: `apps/api` at the time of writing (77 tests passing).
> Rerun everything with the commands at the end. Raw results are in `apps/api/bench/results/`.

## Summary

| Question | Answer |
|---|---|
| Can VERIQ read passports from every country? | **Yes, in principle**: all passports use the ICAO 9303 machine-readable zone (MRZ). On synthetic phone photos for all **264** ICAO issuing codes, **90%** of passport MRZs pass every check digit and **80%** are read character-perfect. |
| ID cards? | ID cards **with an MRZ** (TD1/TD2: Uzbekistan, EU, most of the world's modern cards): **92–99%** pass check digits on phone photos. ID cards **without** an MRZ are not supported yet. |
| Driver's licences? | **Not supported by the MVP.** Most have no MRZ. US/Canada need the AAMVA PDF417 barcode reader; others need per-country templates (PLAN §1.3). |
| Does face matching work? | On 6,000 standard face pairs at the old threshold, 97% of genuine document-style pairs passed and 0.1% of different-person pairs passed, which is too high for payments. **Threshold raised to 0.42:** 94% of genuine pairs pass, **0 of 3,000** impostors pass, and the rest go to review (§3). |
| Is it safe to auto-approve on these results? | **No, not yet.** Liveness is still missing, real documents haven't been tested, and names can be misread without any check digit noticing (§2.3). Every session still goes to review, which is the right setting today. |

## 1. What was tested

**Documents (`bench/mrz_worldwide.py`).** For every ICAO 9303 issuing code (249 ISO countries + 15 ICAO special codes such as `D`, `GBD`, `UNO`, `XXA`), the script generates a passport (TD3), an ID card (TD1) and, for a third of the codes, a TD2 document with a correct MRZ. It renders each as a photo and runs it through **the same `analyze_document` function the website's worker uses**.

- **phone**: tilt ±8°, perspective, blur, sensor noise, glare spot, exposure change, JPEG 65–85 (528 + 88 documents)
- **clean**: flat scan-like image (80 documents)
- **hard**: tilt ±15° or upside down, strong blur, low resolution, heavy JPEG (80 documents)

**Faces (`bench/face_lfw.py`).** The 6,000 standard pairs of Labeled Faces in the Wild (3,000 same person, 3,000 different people), scored with VERIQ's face engine (YuNet + SFace) two ways:
- *photo*: both images as they are.
- *document*: the first image degraded like a printed document portrait seen through a phone camera (shrunk, 60% desaturated, blurred, JPEG 40).

**Real specimen documents (`bench/specimens.py`)**: not run. Wikimedia's servers refuse automated downloads from this network without a contact address in the request. Run it with a team contact address, or use real documents collected with consent.

## 2. Document results

### 2.1 Final numbers (776 documents, 264 issuing codes, 0 crashes)

| Format | Photo quality | Documents | MRZ found | All check digits pass | Every character correct |
|---|---|---:|---:|---:|---:|
| Passport (TD3) | phone | 264 | 93.9% | **90.2%** | **79.5%** |
| ID card (TD1) | phone | 264 | 99.2% | **92.4%** | **84.5%** |
| TD2 | phone | 88 | 100% | **98.9%** | **94.3%** |
| Passport (TD3) | clean | 40 | 100% | 95.0% | 90.0% |
| ID card (TD1) | clean | 40 | 90.0% | 67.5% | 65.0% |
| Passport (TD3) | hard | 40 | 85.0% | 62.5% | 42.5% |
| ID card (TD1) | hard | 40 | 90.0% | 87.5% | 82.5% |
| **All** | | **776** | **95.9%** | **89.4%** | **80.9%** |

Uzbekistan: 6 of 7 UZB documents were read character-perfect. The seventh (a passport phone photo) was not read at all, so it goes to manual review rather than being accepted wrongly.

### 2.2 What the benchmark found, and what was fixed

The first run read **only 49%** of documents with valid check digits. Every fix below has a regression test in `apps/api/tests/`.

| # | Problem | Effect | Fix |
|---|---|---|---|
| 1 | OCR returned `>` for `<` | MRZ not recognised | `>` normalised to `<` |
| 2 | On tilted photos two full MRZ lines were glued into one 72–88 character string | MRZ not found | Boxes are joined only while the result still fits on one MRZ line |
| 3 | `O`/`0`, `I`/`1`, `S`/`5`… confused in country codes and dates; `<` read as `K` in names | **Wrong nationality or name with valid check digits** | Position-aware repair using the ICAO field layout; document and personal numbers resolved with their check digit |
| 4 | **Parser crash** (`IndexError`) on a TD1 card whose check-digit position is `<` with data later in the optional field | Verification job crashes instead of flagging the document | Fixed, plus a fuzz test: 20,000 random MRZ-shaped inputs never crash the parser |
| 5 | The text detector returned up to 1,000 boxes on noisy photos; every box was recognised, for up to 4 orientations | Minutes per document: **a denial-of-service risk** for the single worker | Only wide line-shaped boxes are recognised (max 40), images capped at 1600 px, 20 s budget per document |
| 6 | On sharp images the detector drops the trailing `<<<<` of the name line | Clean scans read worse than phone photos | Short lines containing `<` are padded back (only next to a full-width line) |
| 7 | OCR's per-line angle classifier flipped long digit-heavy lines upside down | Second MRZ line unreadable | Classifier disabled; whole-image orientations are tried instead |
| 8 | Sex read as `E`, name separator `<<` read as `KK` | Wrong field | Field-aware repair (sex is only M/F/<) |

### 2.3 Remaining risks (read before trusting automatic approval)

1. **Names have no check digit.** 56 of the 62 remaining "silent" errors (check digits pass, a field is wrong) are in names: `<` read as `K`, `<<` read as `<`, `J` read as `U`. Typical: `NAKAMURA<LIAMK` instead of `NAKAMURA<<LIAM`. **Mitigation:** compare the MRZ name with the printed name on the document (visual-zone OCR, PLAN §3), and with NFC chip data where available.
2. **The ICAO check digit has blind spots.** `<`, `0`, `A`, `K` and `U` all count as 0 mod 10, so swapping one for another can never be detected. 6 silent errors touched document or personal numbers this way (e.g. `2AR57H4KK` instead of `2AR57H4K<`). The MRZ alone can't solve this. **Mitigation:** visual-zone cross-check, and NFC chip reading (the chip data is digitally signed).
3. **Synthetic documents.** Real documents add security printing behind the text, holograms, laminate glare, wear and the real OCR-B font. Expect lower numbers on real photos until tested.
4. **Upside-down passports in hard conditions** are the weakest case (42.5% exact). Real users mostly hold documents upright, and the hosted page's frame guides them.
5. **Speed.** 25–40 s per document on this development PC, which was busy (about 1 GB free RAM) and running 3–4 documents in parallel. Measure on the real server before launch.

## 3. Face-match results

6,000 LFW pairs; a face was found in every image.

| | photo vs photo | document-style vs photo |
|---|---:|---:|
| Equal error rate | 0.8% | 1.05% |
| Genuine pairs passing at OpenCV's default 0.363 | 98.5% | 97.2% |
| Different-person pairs passing at 0.363 | 2 / 3000 (0.07%) | **3 / 3000 (0.1%)** |
| Genuine people auto-declined at < 0.20 | 10 / 3000 (0.33%) | 10 / 3000 (0.33%) |
| Highest score of any different-person pair | 0.405 | 0.397 |

**Choosing the thresholds** (document-style condition, which is closest to real use):

| Match threshold | Genuine pass automatically | Impostors pass (of 3000) |
|---:|---:|---:|
| 0.30 | 98.8% | 20 |
| 0.363 (old default) | 97.2% | 3 |
| 0.38 | 96.5% | 1 |
| 0.40 | 95.8% | 0 |
| **0.42 (new default)** | **94.0%** | **0** |
| 0.45 | 91.3% | 0 |

| Decline below | Genuine wrongly declined (of 3000) | Impostors declined outright |
|---:|---:|---:|
| 0.05 | 2 | 40% |
| **0.10 (new default)** | **6** | **61%** |
| 0.20 (old default) | 10 | 91% |

**Change made:** match threshold raised to **0.42**, decline threshold lowered to **0.10** (`veriq/config.py`, `veriq/services/decision.py`, with a regression test). Between the two, cases go to manual review. This trades about 3% more reviews for no impostors passing in this sample, and fewer genuine customers wrongly declined.

**Limits:**
- 0 of 3,000 only shows the false-accept rate is probably below about 1 in 1,000 (95% confidence). Payments typically target 1 in 10,000 or better, which needs a much larger test.
- LFW is news photos of mostly lighter-skinned men. It says nothing about accuracy for Central Asian faces, women, children or older people.
- **Calibrate again on consented real Uzbek document/selfie pairs before going live**, and report error rates per age group and gender.
- Face match without liveness proves nothing against a printed photo or screen replay. Liveness is still the top gap (MVP.md).

## 4. Answer to "can it read documents from all countries?"

- **Passports: yes**, through the MRZ, which every country's passport has. The reader now handles all 264 ICAO issuing codes, including special ones (`D` for Germany, UN, refugee and stateless documents).
- **ID cards with an MRZ: yes** (Uzbekistan, the EU, and most countries issuing modern cards).
- **ID cards without an MRZ and driver's licences: no**, not yet. These need barcode reading (US/Canada AAMVA), visual-zone OCR and per-country templates (PLAN §1.3, phase 2–4).
- **Accuracy on real documents is not yet measured.** Next step: collect consented real Uzbek passports and ID cards (and the main foreign documents Anjir Pay sees), and run the same benchmark on them.

## 5. How to rerun

```bash
cd apps/api
# documents (about 1.5 h on 3 workers on the dev PC); --quick for a 25-country smoke test
.venv/Scripts/python -m bench.mrz_worldwide --workers 3
.venv/Scripts/python -m bench.mrz_worldwide --workers 3 --rerun-failed   # after a fix
.venv/Scripts/python bench/summarize_mrz.py bench/results/mrz.jsonl

# faces (downloads LFW, ~180 MB, into bench/.data/lfw first)
curl -L -o bench/.data/lfw/pairs.txt https://ndownloader.figshare.com/files/5976006
curl -L -o bench/.data/lfw/lfw.tgz   https://ndownloader.figshare.com/files/5976018
.venv/Scripts/python -m bench.face_lfw
```
