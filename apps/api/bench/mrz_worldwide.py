"""Worldwide MRZ benchmark.

Generates synthetic passports (TD3), ID cards (TD1) and TD2 documents for every
ICAO 9303 issuing code, renders them as phone photos with realistic distortions,
and runs them through the SAME function the VERIQ worker uses (analyze_document).

    python -m bench.mrz_worldwide --out bench/results/mrz.jsonl [--quick]

Limits (read before trusting the numbers): documents are synthetic. Real documents
add security printing, holograms, worn plastic and the real OCR-B font. Use this
to find systematic failures, then confirm with real specimens.
"""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import random
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from veriq.mrz import check_digit, parse_mrz  # noqa: E402
from veriq.services.document import analyze_document  # noqa: E402
from veriq.services.images import to_bgr  # noqa: E402

# ISO 3166-1 alpha-3 + ICAO-specific codes (Doc 9303 Part 3, Appendix).
ISO3 = """AFG ALA ALB DZA ASM AND AGO AIA ATA ATG ARG ARM ABW AUS AUT AZE BHS BHR BGD BRB BLR BEL BLZ BEN BMU BTN BOL
BES BIH BWA BVT BRA IOT BRN BGR BFA BDI CPV KHM CMR CAN CYM CAF TCD CHL CHN CXR CCK COL COM COG COD COK CRI CIV HRV
CUB CUW CYP CZE DNK DJI DMA DOM ECU EGY SLV GNQ ERI EST SWZ ETH FLK FRO FJI FIN FRA GUF PYF ATF GAB GMB GEO GHA GIB
GRC GRL GRD GLP GUM GTM GGY GIN GNB GUY HTI HMD VAT HND HKG HUN ISL IND IDN IRN IRQ IRL IMN ISR ITA JAM JPN JEY JOR
KAZ KEN KIR PRK KOR KWT KGZ LAO LVA LBN LSO LBR LBY LIE LTU LUX MAC MDG MWI MYS MDV MLI MLT MHL MTQ MRT MUS MYT MEX
FSM MDA MCO MNG MNE MSR MAR MOZ MMR NAM NRU NPL NLD NCL NZL NIC NER NGA NIU NFK MKD MNP NOR OMN PAK PLW PSE PAN PNG
PRY PER PHL PCN POL PRT PRI QAT REU ROU RUS RWA BLM SHN KNA LCA MAF SPM VCT WSM SMR STP SAU SEN SRB SYC SLE SGP SXM
SVK SVN SLB SOM ZAF SGS SSD ESP LKA SDN SUR SJM SWE CHE SYR TWN TJK TZA THA TLS TGO TKL TON TTO TUN TUR TKM TCA TUV
UGA UKR ARE GBR USA UMI URY UZB VUT VEN VNM VGB VIR WLF ESH YEM ZMB ZWE""".split()
ICAO_EXTRA = ["D", "GBD", "GBN", "GBO", "GBP", "GBS", "RKS", "UNO", "UNA", "UNK", "XOM", "XXA", "XXB", "XXC", "XXX", "EUE"]
CODES = sorted(set(ISO3) - {"DEU"}) + ICAO_EXTRA  # Germany is "D" in MRZs

SURNAMES = ["TOSHMATOV", "NGUYEN", "VAN DER BERG", "GARCIA LOPEZ", "SCHMIDT", "AL HASHIMI", "KOWALSKA", "ZHANG",
            "OKONKWO", "SVEINSDOTTIR", "TSHABALALA", "MUHAMMADALIYEV", "OCONNOR", "DOS SANTOS", "IVANOVA", "KIM",
            "BEN ABDALLAH", "PAPADOPOULOS", "WOJCIECHOWSKI GRZEGORZEWSKI", "LI", "YILMAZ", "HAKOBYAN", "NAKAMURA",
            "ABDULRAHMAN BIN KHALID AL SAUD"]
GIVEN = ["AZIZ", "ANNA MARIA", "JEAN PIERRE", "MOHAMMED", "OLUWASEUN", "SIGRID", "THANDIWE", "DILNOZA", "LIAM",
         "XIAO MING", "FATIMA ZAHRA", "MARIA DE LOS ANGELES", "KWAME", "SAKURA", "ALEKSANDR", "AISHA", "JOSE"]

FONTS = [Path("C:/Windows/Fonts") / f for f in ("consola.ttf", "cour.ttf", "courbd.ttf", "lucon.ttf")]
FONTS = [f for f in FONTS if f.exists()] or [Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf")]

CARD = {"TD3": (125, 88), "TD1": (85.6, 54), "TD2": (105, 74)}


def _name_field(rng: random.Random, width: int) -> str:
    sur = rng.choice(SURNAMES).replace(" ", "<")
    giv = rng.choice(GIVEN).replace(" ", "<")
    return (sur + "<<" + giv)[:width].ljust(width, "<")


def _date(rng: random.Random, y0: int, y1: int) -> str:
    return f"{rng.randint(y0, y1) % 100:02d}{rng.randint(1, 12):02d}{rng.randint(1, 28):02d}"


def _docnum(rng: random.Random) -> str:
    alnum = "ABCDEFGHJKLMNPRSTUVWXYZ0123456789"
    n = rng.choice([9, 9, 9, 8, 7])  # short numbers are padded with '<'
    return "".join(rng.choice(alnum) for _ in range(n)).ljust(9, "<")


def make_mrz(fmt: str, code: str, rng: random.Random) -> list[str]:
    c = code.ljust(3, "<")
    num, dob, exp = _docnum(rng), _date(rng, 1940, 2006), _date(rng, 2027, 2036)
    sex = rng.choice("MFM<")
    if fmt == "TD3":
        pn = "".join(rng.choice("0123456789") for _ in range(14)) if rng.random() < 0.5 else "<" * 14
        pcd = str(check_digit(pn)) if pn.strip("<") else "<"
        l2 = f"{num}{check_digit(num)}{c}{dob}{check_digit(dob)}{sex}{exp}{check_digit(exp)}{pn}{pcd}"
        l2 += str(check_digit(l2[0:10] + l2[13:20] + l2[21:43]))
        return ["P<" + c + _name_field(rng, 39), l2]
    if fmt == "TD2":
        opt = "<" * 7
        l2 = f"{num}{check_digit(num)}{c}{dob}{check_digit(dob)}{sex}{exp}{check_digit(exp)}{opt}"
        l2 += str(check_digit(l2[0:10] + l2[13:20] + l2[21:35]))
        return ["I<" + c + _name_field(rng, 31), l2]
    opt1 = ("".join(rng.choice("0123456789") for _ in range(14)) + "<") if rng.random() < 0.5 else "<" * 15
    l1 = f"I<{c}{num}{check_digit(num)}{opt1}"
    body = f"{dob}{check_digit(dob)}{sex}{exp}{check_digit(exp)}{c}" + "<" * 11
    l2 = body + str(check_digit(l1[5:30] + body[0:7] + body[8:15] + body[18:29]))
    return [l1, l2, _name_field(rng, 30)]


def render(fmt: str, lines: list[str], rng: random.Random, level: str) -> bytes:
    w_mm, h_mm = CARD[fmt]
    W = 1100 if level != "hard" else 700
    H = int(W * h_mm / w_mm)
    tint = tuple(rng.randint(205, 245) for _ in range(3))
    card = Image.new("RGB", (W, H), tint)
    d = ImageDraw.Draw(card)
    # security-print style clutter in the visual zone (MRZ zone stays clear, as on real documents)
    for i in range(0, W, 9):
        y = int(H * 0.3 + 25 * math.sin(i / 37 + rng.random()))
        d.arc((i - 120, y - 120, i + 120, y + 120), 0, 360, fill=tuple(max(0, t - 25) for t in tint))
    d.rectangle((int(W * .05), int(H * .18), int(W * .3), int(H * .62)), fill=(170, 170, 175))
    hdr = ImageFont.truetype(str(FONTS[0]), int(H * 0.06))
    d.text((int(W * .34), int(H * .08)), "PASSPORT / PASSEPORT", fill=(40, 40, 60), font=hdr)
    for k in range(4):
        d.text((int(W * .34), int(H * (.22 + k * .09))), f"FIELD {k}  XXXXXXX", fill=(60, 60, 80), font=hdr)
    # MRZ: font size so the longest line spans ~92% of card width
    font_path = rng.choice(FONTS)
    size = 10
    while True:
        f = ImageFont.truetype(str(font_path), size + 1)
        if d.textlength(lines[0], font=f) > W * 0.92:
            break
        size += 1
    font = ImageFont.truetype(str(font_path), size)
    line_h = int(size * 1.45)
    y0 = H - line_h * len(lines) - int(H * 0.04)
    for i, ln in enumerate(lines):
        d.text((int(W * 0.04), y0 + i * line_h), ln, fill=(15, 15, 20), font=font)

    # place on a "table" background
    bg = Image.new("RGB", (int(W * 1.35), int(H * 1.6)), tuple(rng.randint(60, 140) for _ in range(3)))
    if level == "clean":
        angle, persp, blur, noise, q = 0, 0, 0, 0, 92
    elif level == "phone":
        angle, persp, blur, noise, q = rng.uniform(-8, 8), 0.04, rng.uniform(0.3, 1.1), 6, rng.randint(65, 85)
    else:
        angle = rng.choice([rng.uniform(-15, 15), 180 + rng.uniform(-5, 5)])
        persp, blur, noise, q = 0.08, rng.uniform(0.8, 1.6), 12, rng.randint(45, 65)
    card = card.rotate(angle, expand=True, fillcolor=bg.getpixel((0, 0)))
    bg.paste(card, ((bg.width - card.width) // 2, (bg.height - card.height) // 2))
    img = bg
    if persp:
        w, h = img.size
        j = lambda: rng.uniform(-persp, persp)  # noqa: E731
        quad = [w * j(), h * j(), w * j(), h * (1 + j()), w * (1 + j()), h * (1 + j()), w * (1 + j()), h * j()]
        img = img.transform(img.size, Image.Transform.QUAD, quad, Image.Resampling.BICUBIC)
    if level != "clean":
        arr = np.asarray(img).astype(np.float32)
        arr *= rng.uniform(0.75, 1.15)  # exposure
        gx, gy = rng.randint(0, arr.shape[1]), rng.randint(0, arr.shape[0] // 2)  # glare spot (top half)
        yy, xx = np.ogrid[: arr.shape[0], : arr.shape[1]]
        arr += 90 * np.exp(-((xx - gx) ** 2 + (yy - gy) ** 2) / (2 * (arr.shape[1] * 0.08) ** 2))[..., None]
        arr += np.random.default_rng(rng.randint(0, 1 << 30)).normal(0, noise, arr.shape)
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=q)
    return buf.getvalue()


@dataclass
class Case:
    code: str
    fmt: str
    level: str
    seed: int


def plan(quick: bool) -> list[Case]:
    rng = random.Random(9303)
    cases = []
    codes = CODES if not quick else rng.sample(CODES, 25)
    for i, c in enumerate(codes):
        cases.append(Case(c, "TD3", "phone", rng.randint(0, 1 << 30)))
        cases.append(Case(c, "TD1", "phone", rng.randint(0, 1 << 30)))
        if i % 3 == 0:
            cases.append(Case(c, "TD2", "phone", rng.randint(0, 1 << 30)))
    for c in rng.sample(codes, min(len(codes), 40 if not quick else 6)):
        for fmt in ("TD3", "TD1"):
            cases.append(Case(c, fmt, "clean", rng.randint(0, 1 << 30)))
            cases.append(Case(c, fmt, "hard", rng.randint(0, 1 << 30)))
    return cases


def run_case(case: Case, save_dir: Path | None) -> dict:
    rng = random.Random(case.seed)
    truth = make_mrz(case.fmt, case.code, rng)
    assert parse_mrz(truth).valid, truth
    jpeg = render(case.fmt, truth, rng, case.level)
    t0 = time.perf_counter()
    try:
        res = analyze_document([to_bgr(jpeg)]).mrz
    except Exception as e:  # noqa: BLE001  record and keep going: a crash is itself a finding
        if save_dir:
            (save_dir / f"CRASH_{case.code}_{case.fmt}_{case.level}.jpg").write_bytes(jpeg)
        return {"code": case.code, "fmt": case.fmt, "level": case.level, "seconds": 0, "found": False,
                "valid": False, "exact": False, "error": f"{type(e).__name__}: {e}"}
    dt = time.perf_counter() - t0
    out = {"code": case.code, "fmt": case.fmt, "level": case.level, "seconds": round(dt, 2),
           "found": res is not None, "valid": bool(res and res.valid), "exact": bool(res and res.raw == truth)}
    if res is not None:
        t = parse_mrz(truth)
        out["fields_ok"] = {
            k: getattr(res, k) == getattr(t, k)
            for k in ("document_number", "birth_date", "expiry_date", "nationality", "sex", "surname", "given_names", "personal_number")
        }
        # Dangerous case: check digits pass but some field is wrong (names have no check digit).
        out["silent_error"] = res.valid and not all(out["fields_ok"].values())
        if not out["exact"]:
            out["got"], out["want"] = res.raw, truth
    if save_dir and not out["exact"]:
        (save_dir / f"{case.code}_{case.fmt}_{case.level}.jpg").write_bytes(jpeg)
    return out


def _limit_threads(n: int) -> None:
    """Pool initializer: RapidOCR leaves ONNX Runtime at 'all cores' per process, which
    oversubscribes the CPU when several benchmark workers run. Cap threads per worker."""
    import onnxruntime
    import rapidocr_onnxruntime.utils as ru

    class Opts(onnxruntime.SessionOptions):
        def __init__(self):
            super().__init__()
            self.intra_op_num_threads = n
            self.inter_op_num_threads = 1

    ru.SessionOptions = Opts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="bench/results/mrz.jsonl")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--save-failures", default="bench/results/mrz_failures")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--resume", action="store_true", help="skip documents already in --out")
    ap.add_argument("--rerun-failed", action="store_true", help="re-run documents in --out that were not read exactly")
    a = ap.parse_args()
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fail_dir = Path(a.save_failures)
    fail_dir.mkdir(parents=True, exist_ok=True)
    cases = plan(a.quick)
    print(f"{len(cases)} documents, {len(set(c.code for c in cases))} issuing codes", flush=True)
    mode = "w"
    kept: list[str] = []
    if a.rerun_failed and out.exists():
        rows = [json.loads(x) for x in out.read_text().splitlines()]
        bad = {(r["code"], r["fmt"], r["level"]) for r in rows if not r["exact"]}
        kept = [json.dumps(r) for r in rows if r["exact"]]
        cases = [c for c in cases if (c.code, c.fmt, c.level) in bad]
        print(f"re-running {len(cases)} documents that were not exact", flush=True)
    elif a.resume and out.exists():
        done = {(r["code"], r["fmt"], r["level"]) for r in map(json.loads, out.read_text().splitlines())}
        cases = [c for c in cases if (c.code, c.fmt, c.level) not in done]
        mode = "a"
        print(f"resuming: {len(done)} done, {len(cases)} to go", flush=True)
    from concurrent.futures import ProcessPoolExecutor, as_completed

    threads = max(1, (os.cpu_count() or 2) // a.workers)
    with out.open(mode) as f, ProcessPoolExecutor(a.workers, initializer=_limit_threads, initargs=(threads,)) as pool:
        for line in kept:
            f.write(line + "\n")
        futures = [pool.submit(run_case, c, fail_dir) for c in cases]
        for i, fut in enumerate(as_completed(futures), 1):  # write as each finishes; no head-of-line blocking
            r = fut.result()
            f.write(json.dumps(r) + "\n")
            f.flush()
            if i % 25 == 0:
                print(f"{i}/{len(cases)}", flush=True)


if __name__ == "__main__":
    main()
