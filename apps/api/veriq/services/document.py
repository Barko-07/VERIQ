"""Document reading: OCR (RapidOCR / PaddleOCR models, Apache-2.0) -> MRZ detection -> ICAO parsing."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

import cv2
import numpy as np

from ..mrz import MRZError, MRZResult, find_mrz, parse_mrz

_lock = threading.Lock()
_ocr = None


def _engine():
    global _ocr
    if _ocr is None:
        from rapidocr_onnxruntime import RapidOCR

        _ocr = RapidOCR()
    return _ocr


@dataclass
class DocumentResult:
    mrz: MRZResult | None

    @property
    def found(self) -> bool:
        return self.mrz is not None


def _rows(ocr_out) -> list[str]:
    """Merge OCR boxes on the same visual row (MRZ lines are often split) and sort top-down."""
    items = []
    for box, text, _score in ocr_out or []:
        ys = [p[1] for p in box]
        xs = [p[0] for p in box]
        items.append(((min(ys) + max(ys)) / 2, max(ys) - min(ys), min(xs), text))
    items.sort()
    rows: list[list] = []
    for yc, h, x, text in items:
        # Only join fragments while the result still fits on one MRZ line (max 44 + OCR slack).
        # On tilted photos boxes are tall and close together; without this cap two full
        # lines get glued into one 88-character string.
        n = len(text.replace(" ", ""))
        if rows and abs(rows[-1][0] - yc) < max(h, rows[-1][1]) * 0.5 and rows[-1][3] + n <= 46:
            rows[-1][2].append((x, text))
            rows[-1][3] += n
        else:
            rows.append([yc, h, [(x, text)], n])
    return ["".join(t for _, t in sorted(r[2])) for r in rows]


MAX_SIDE = 1600          # detection input cap
MIN_ASPECT = 4.0         # MRZ lines and their fragments are long and thin
MAX_BOXES = 40           # recognise at most this many boxes per image
DEFAULT_BUDGET_S = 20.0  # stop trying more orientations after this


def _select_boxes(boxes: np.ndarray) -> np.ndarray:
    """Keep only wide, line-shaped boxes (the widest MAX_BOXES).

    Recognition is the slow step and the detector can return up to 1000 boxes on noisy
    photos (glare, guilloche). The MRZ only needs a handful of long lines.
    """
    if boxes is None or len(boxes) == 0:
        return np.empty((0, 4, 2), dtype=np.float32)
    w = np.maximum(np.linalg.norm(boxes[:, 0] - boxes[:, 1], axis=1), np.linalg.norm(boxes[:, 2] - boxes[:, 3], axis=1))
    h = np.maximum(np.linalg.norm(boxes[:, 0] - boxes[:, 3], axis=1), np.linalg.norm(boxes[:, 1] - boxes[:, 2], axis=1))
    keep = np.where(w / np.maximum(h, 1) >= MIN_ASPECT)[0]
    keep = keep[np.argsort(-w[keep])][:MAX_BOXES]
    return boxes[np.sort(keep)]


def _ocr_lines(img: np.ndarray) -> list[str]:
    h, w = img.shape[:2]
    s = MAX_SIDE / max(h, w)
    if s < 1:
        img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    eng = _engine()
    with _lock:
        boxes, _ = eng.text_detector(img)
        boxes = _select_boxes(boxes)
        if len(boxes) == 0:
            return []
        boxes = eng.sorted_boxes(boxes)
        crops = eng.get_crop_img_list(img, boxes)
        # No per-line angle classifier: it flips long digit-heavy MRZ lines upside down
        # (seen in the benchmark). read_mrz tries whole-image orientations instead.
        rec, _ = eng.text_recognizer(crops)
    out = [[b.tolist(), text, score] for b, (text, score) in zip(boxes, rec, strict=True) if float(score) >= eng.text_score]
    return _rows(out)


def read_mrz(img_bgr: np.ndarray, budget_s: float = DEFAULT_BUDGET_S) -> MRZResult | None:
    best: MRZResult | None = None
    t0 = time.monotonic()
    for rot in (None, cv2.ROTATE_180, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE):
        if rot is not None and time.monotonic() - t0 > budget_s:
            break
        img = img_bgr if rot is None else cv2.rotate(img_bgr, rot)
        block = find_mrz(_ocr_lines(img))
        if not block:
            continue
        try:
            res = parse_mrz(block)
        except MRZError:
            continue
        if res.valid:
            return res
        best = best or res
    return best


# OCR look-alikes folded together before comparing printed text with the MRZ.
_FOLD = str.maketrans({"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2"})


def _fold(s: str) -> str:
    return "".join(c for c in s.upper() if c.isalnum()).translate(_FOLD)


def _all_text(img: np.ndarray) -> str:
    """Every piece of text OCR finds on the image, folded into one comparable string."""
    h, w = img.shape[:2]
    s = MAX_SIDE / max(h, w)
    if s < 1:
        img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    with _lock:
        out, _ = _engine()(img)
    return _fold("".join(text for _box, text, _score in out or []))


def front_matches_mrz(front: np.ndarray, m: MRZResult, budget_s: float = DEFAULT_BUDGET_S) -> bool:
    """Two-sided cards: is the MRZ (read from the back) printed on this front?

    The front of Uzbek ID cards shows the document number and the PINFL. Finding either one
    ties the back's identity data to the front whose face is matched; without this a
    fraudster could pair their own front with someone else's back.
    """
    needles = [n for n in (m.document_number, m.personal_number) if n and len(n.strip("<")) >= 7]
    needles = [_fold(n.strip("<")) for n in needles]
    if not needles:
        return False
    t0 = time.monotonic()
    for rot in (None, cv2.ROTATE_180, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE):
        if rot is not None and time.monotonic() - t0 > budget_s:
            break
        text = _all_text(front if rot is None else cv2.rotate(front, rot))
        if any(n in text for n in needles):
            return True
    return False


def analyze_document(images: list[np.ndarray]) -> DocumentResult:
    """images: back side first (ID cards carry the MRZ on the back), then front."""
    best: MRZResult | None = None
    for img in images:
        res = read_mrz(img)
        if res and res.valid:
            return DocumentResult(res)
        best = best or res
    return DocumentResult(best)
