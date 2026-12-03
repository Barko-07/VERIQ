"""Face detection (YuNet, MIT) + recognition (SFace, Apache-2.0) from the OpenCV model zoo.

Runs on CPU. Score = cosine similarity of 128-d embeddings; OpenCV's reference
threshold for "same person" is 0.363; VERIQ uses 0.42 (docs/BENCHMARK.md §3). Re-calibrate on real Uzbek data.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

DETECTOR = "face_detection_yunet_2023mar.onnx"
RECOGNIZER = "face_recognition_sface_2021dec.onnx"
MAX_SIDE = 1280


@dataclass
class FaceResult:
    doc_face_found: bool
    selfie_face_count: int
    score: float | None


def _shrink(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    s = MAX_SIDE / max(h, w)
    return cv2.resize(img, (int(w * s), int(h * s))) if s < 1 else img


class FaceEngine:
    def __init__(self, models_dir: Path, score_threshold: float = 0.8):
        self._lock = threading.Lock()
        self._det = cv2.FaceDetectorYN.create(str(models_dir / DETECTOR), "", (320, 320), score_threshold)
        self._rec = cv2.FaceRecognizerSF.create(str(models_dir / RECOGNIZER), "")

    def detect(self, img: np.ndarray) -> np.ndarray:
        h, w = img.shape[:2]
        with self._lock:
            self._det.setInputSize((w, h))
            _, faces = self._det.detect(img)
        if faces is None:
            return np.empty((0, 15), dtype=np.float32)
        # largest first
        return faces[np.argsort(-(faces[:, 2] * faces[:, 3]))]

    def embed(self, img: np.ndarray, face: np.ndarray) -> np.ndarray:
        with self._lock:
            aligned = self._rec.alignCrop(img, face)
            return self._rec.feature(aligned)

    def similarity(self, a: np.ndarray, b: np.ndarray) -> float:
        """Cosine similarity of two embeddings from embed()."""
        with self._lock:
            return float(self._rec.match(a, b, cv2.FaceRecognizerSF_FR_COSINE))

    def compare(self, doc_img: np.ndarray, selfie_img: np.ndarray) -> FaceResult:
        doc_img, selfie_img = _shrink(doc_img), _shrink(selfie_img)
        doc_faces, selfie_faces = self.detect(doc_img), self.detect(selfie_img)
        score = None
        if len(doc_faces) and len(selfie_faces):
            a = self.embed(doc_img, doc_faces[0])
            b = self.embed(selfie_img, selfie_faces[0])
            with self._lock:
                score = float(self._rec.match(a, b, cv2.FaceRecognizerSF_FR_COSINE))
        return FaceResult(bool(len(doc_faces)), int(len(selfie_faces)), score)


_engine: FaceEngine | None = None


def get_face_engine(models_dir: Path) -> FaceEngine:
    global _engine
    if _engine is None:
        _engine = FaceEngine(models_dir)
    return _engine
