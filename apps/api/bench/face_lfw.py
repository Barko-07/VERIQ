"""Face-match benchmark on LFW (Labeled Faces in the Wild, 6,000 standard pairs).

Uses the SAME FaceEngine as the VERIQ worker and maps scores onto VERIQ's decision
thresholds (match >= 0.363 -> pass, < 0.20 -> decline, between -> review).

    python -m bench.face_lfw --data bench/.data/lfw

Conditions:
  photo    : both images as in LFW
  document : first image degraded like a printed document portrait seen by a phone
             camera (small, desaturated, blurred, heavy JPEG), second image as a selfie

Limits: LFW is celebrities from news photos, skewed toward lighter-skinned men; it is
not document-vs-selfie data. Use it to sanity-check the model, then calibrate on
consented Uzbek document/selfie pairs.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import tarfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from veriq.config import API_ROOT  # noqa: E402
from veriq.services.face import FaceEngine  # noqa: E402
from veriq.services.images import to_bgr  # noqa: E402

MATCH, DECLINE = 0.363, 0.20


def extract(data: Path) -> Path:
    root = data / "lfw"
    if not root.exists():
        with tarfile.open(data / "lfw.tgz") as tf:
            tf.extractall(data, filter="data")  # blocks path traversal / links
    return root


def pairs(data: Path) -> list[tuple[str, int, str, int, bool]]:
    out = []
    lines = (data / "pairs.txt").read_text().splitlines()[1:]
    for ln in lines:
        p = ln.split("\t")
        if len(p) == 3:
            out.append((p[0], int(p[1]), p[0], int(p[2]), True))
        elif len(p) == 4:
            out.append((p[0], int(p[1]), p[2], int(p[3]), False))
    return out


def degrade_document(jpeg: bytes) -> bytes:
    with Image.open(io.BytesIO(jpeg)) as im:
        im = im.convert("RGB")
        w, h = im.size
        small = im.resize((int(w * 0.45), int(h * 0.45)), Image.Resampling.BILINEAR)
        im = small.resize((w, h), Image.Resampling.BICUBIC)
        gray = im.convert("L").convert("RGB")
        im = Image.blend(im, gray, 0.6).filter(ImageFilter.GaussianBlur(0.8))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=40)
        return buf.getvalue()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="bench/.data/lfw")
    ap.add_argument("--out", default="bench/results/face_lfw.json")
    a = ap.parse_args()
    data = Path(a.data)
    root = extract(data)
    eng = FaceEngine(API_ROOT / "models")
    cache: dict[tuple[str, int, bool], np.ndarray | None] = {}

    def emb(name: str, n: int, doc: bool) -> np.ndarray | None:
        k = (name, n, doc)
        if k not in cache:
            raw = (root / name / f"{name}_{n:04d}.jpg").read_bytes()
            img = to_bgr(degrade_document(raw) if doc else raw)
            faces = eng.detect(img)
            # LFW images are centred on the subject: take the face nearest the centre.
            if len(faces):
                c = np.array(img.shape[1::-1]) / 2
                f = faces[np.argmin(np.linalg.norm(faces[:, :2] + faces[:, 2:4] / 2 - c, axis=1))]
                cache[k] = eng.embed(img, f)
            else:
                cache[k] = None
        return cache[k]

    import cv2

    results = {}
    ps = pairs(data)
    for cond in ("photo", "document"):
        gen, imp, nodet = [], [], 0
        for i, (n1, i1, n2, i2, same) in enumerate(ps, 1):
            a_ = emb(n1, i1, cond == "document")
            b_ = emb(n2, i2, False)
            if a_ is None or b_ is None:
                nodet += 1
                continue
            s = float(eng._rec.match(a_, b_, cv2.FaceRecognizerSF_FR_COSINE))
            (gen if same else imp).append(s)
            if i % 1000 == 0:
                print(cond, i, flush=True)
        g, m = np.array(gen), np.array(imp)
        ths = np.linspace(0, 1, 1001)
        far = np.array([(m >= t).mean() for t in ths])
        frr = np.array([(g < t).mean() for t in ths])
        eer_i = int(np.argmin(np.abs(far - frr)))
        thr_far_01 = float(ths[np.argmax(far <= 0.001)])
        results[cond] = {
            "pairs": len(ps), "no_face_detected": nodet, "genuine": len(g), "impostor": len(m),
            "genuine_outcome": {"pass": float((g >= MATCH).mean()), "review": float(((g >= DECLINE) & (g < MATCH)).mean()),
                                "decline": float((g < DECLINE).mean())},
            "impostor_outcome": {"pass": float((m >= MATCH).mean()), "review": float(((m >= DECLINE) & (m < MATCH)).mean()),
                                 "decline": float((m < DECLINE).mean())},
            "eer": float((far[eer_i] + frr[eer_i]) / 2), "eer_threshold": float(ths[eer_i]),
            "threshold_for_far_0.1pct": thr_far_01, "tar_at_far_0.1pct": float((g >= thr_far_01).mean()),
            "genuine_median": float(np.median(g)), "impostor_median": float(np.median(m)),
            "impostor_max": float(m.max()),
        }
        results[cond]["threshold_table"] = [
            {"threshold": t, "genuine_pass": float((g >= t).mean()), "impostor_pass": int((m >= t).sum())}
            for t in (0.30, 0.33, 0.363, 0.38, 0.40, 0.42, 0.45)
        ]
        results[cond]["decline_table"] = [
            {"threshold": t, "genuine_declined": int((g < t).sum()), "impostor_declined": float((m < t).mean())}
            for t in (0.05, 0.10, 0.15, 0.20)
        ]
        np.savez_compressed(Path(a.out).with_name(f"face_scores_{cond}.npz"), genuine=g, impostor=m)
        print(cond, json.dumps(results[cond], indent=1), flush=True)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
