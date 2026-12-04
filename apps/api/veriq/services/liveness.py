"""Liveness (presentation-attack detection).

Providers:
- "none": no liveness. Every session gets liveness="not_configured" and goes to review.
- "veriq_basic": VERIQ's own active challenge. NOT certified (no iBeta ISO 30107-3); see
  docs/ANTI_FRAUD.md for what it stops and what it doesn't.

How "veriq_basic" works: the server picks a random order of head turns (always starting
with "look straight"). The hosted page shows each instruction and grabs a few frames from
the live camera. Here we check, frame by frame:

1. exactly one face (a second face means someone is helping or holding a photo);
2. the head pose matches the instruction. Yaw is estimated from YuNet's landmarks: the
   nose's horizontal offset from the eyes' midpoint, divided by the eye distance. A real
   head turning shifts the nose relative to the eyes. A flat photo tilted or turned keeps
   that ratio nearly constant, because the whole picture is squeezed evenly;
   "Look up" uses pitch the same way: where the nose sits between the eye line and the
   mouth (0 = on the eyes, 1 = on the mouth). Raising the head moves the nose tip towards
   the eyes; a flat photo tipped back is squeezed evenly, so the ratio stays put;
3. the same person in every frame (no swapping faces between steps).

A certified vendor SDK can replace this behind the same interface.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np

STEPS = ("center", "left", "right", "up")
YAW_TURN = 0.18      # yaw change from the user's own centre needed for a head turn
YAW_CENTER = 0.12    # |yaw| allowed when looking straight
# Pitch drop from the user's own centre needed for "look up". A 3D face model gives ~0.07
# at 10 degrees and ~0.11 at 15 degrees; LFW frontal faces sit at 0.58 (p5-p95: 0.52-0.63).
# Re-check on real sessions: too strict means retries, too loose lets nods through.
PITCH_UP = 0.08
SAME_PERSON = 0.50   # SFace cosine similarity between frames of one session
MAX_ROLL_DEG = 15.0  # frames with the eye line tilted more than this don't count as any pose
MIN_FRAMES_PER_STEP = 2
MAX_FRAMES = 15

Frame = tuple[str, Any]  # (step label, image)


@dataclass
class LivenessResult:
    status: str  # passed | failed | inconclusive | not_configured
    reasons: list[str] = field(default_factory=list)
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"status": self.status, "reasons": self.reasons, "details": self.details}


def estimate_yaw(face: np.ndarray) -> float | None:
    """Head turn, with in-plane rotation (roll) removed.

    The nose offset from the eyes' midpoint is measured ALONG the eye line, divided by the
    eye distance. Measuring plain x would read a photo rotated in its own plane as a head
    turn (the nose sits below the eyes, so rotating moves it sideways).
    Returns None when the eye line is tilted more than MAX_ROLL_DEG: such frames prove
    nothing either way.
    Positive: the user turned to THEIR left (the camera sees the user mirrored compared
    with the on-screen preview).
    """
    re = np.array([face[4], face[5]], dtype=np.float64)
    le = np.array([face[6], face[7]], dtype=np.float64)
    nose = np.array([face[8], face[9]], dtype=np.float64)
    eye = le - re
    dist = float(np.hypot(*eye))
    if dist < 1.0:
        return None
    if abs(np.degrees(np.arctan2(eye[1], eye[0]))) > MAX_ROLL_DEG:
        return None
    return float(np.dot(nose - (re + le) / 2, eye / dist) / dist)


def estimate_pitch(face: np.ndarray) -> float | None:
    """Where the nose sits between the eye line (0) and the mouth (1), measured
    perpendicular to the eye line, so a sideways tilt of the head or photo doesn't change it.
    Smaller = head raised. None when the landmarks are degenerate."""
    re = np.array([face[4], face[5]], dtype=np.float64)
    le = np.array([face[6], face[7]], dtype=np.float64)
    nose = np.array([face[8], face[9]], dtype=np.float64)
    mouth = (np.array([face[10], face[11]], dtype=np.float64) + np.array([face[12], face[13]], dtype=np.float64)) / 2
    eye = le - re
    dist = float(np.hypot(*eye))
    if dist < 1.0:
        return None
    down = np.array([-eye[1], eye[0]]) / dist  # perpendicular to the eye line, pointing to the mouth
    mid = (re + le) / 2
    span = float(np.dot(mouth - mid, down))
    if span < 1.0:
        return None
    return float(np.dot(nose - mid, down) / span)


def _pose_ok(step: str, yaw: float, baseline: float) -> bool:
    """Turns are measured from the user's own 'look straight' yaw: landmarks are rarely
    perfectly symmetric (measured on LFW: median |yaw| of near-frontal photos is ~0.09)."""
    if step == "center":
        return abs(yaw) < YAW_CENTER
    if step == "left":
        return yaw - baseline > YAW_TURN
    if step == "right":
        return baseline - yaw > YAW_TURN
    return False


def evaluate_challenge(steps: list[str], frames: list[Frame], engine) -> LivenessResult:  # noqa: ANN001
    reasons: list[str] = []
    yaws: list[float | None] = []
    seen: list[tuple[str, float]] = []  # (step, yaw) of frames with a face
    pitches: list[tuple[str, float, float]] = []  # (step, yaw, pitch)
    embeddings = []
    ref = None
    for step, img in frames[:MAX_FRAMES]:
        faces = engine.detect(img)
        if len(faces) == 0:
            yaws.append(None)
            if "face_not_found" not in reasons:
                reasons.append("face_not_found")
            continue
        if len(faces) > 1 and "multiple_faces" not in reasons:
            reasons.append("multiple_faces")
        face = faces[0]
        yaw = estimate_yaw(face)
        yaws.append(round(yaw, 3) if yaw is not None else None)
        if yaw is not None:
            seen.append((step, yaw))
            pitch = estimate_pitch(face)
            if pitch is not None:
                pitches.append((step, yaw, pitch))
        emb = engine.embed(img, face)
        if ref is None and step == "center" and len(faces) == 1:
            ref = emb
        embeddings.append(emb)

    centers = [y for st, y in seen if st == "center" and abs(y) < YAW_CENTER]
    baseline = float(np.median(centers)) if centers else 0.0
    hits = {s: 0 for s in steps}
    for st, y in seen:
        if st in hits and st != "up" and _pose_ok(st, y, baseline):
            hits[st] += 1
    center_p = [p for st, y, p in pitches if st == "center" and abs(y) < YAW_CENTER]
    pitch_base = float(np.median(center_p)) if center_p else None
    if "up" in hits and pitch_base is not None:
        # Raised, and not turned sideways at the same time (a turn also moves the landmarks).
        hits["up"] = sum(1 for st, y, p in pitches
                         if st == "up" and abs(y - baseline) < YAW_TURN and pitch_base - p > PITCH_UP)

    for s in steps:
        if hits[s] < MIN_FRAMES_PER_STEP:
            reasons.append(f"pose_{s}_not_met")

    min_sim = None
    if ref is not None and embeddings:
        min_sim = min(engine.similarity(ref, e) for e in embeddings)
        if min_sim < SAME_PERSON:
            reasons.append("identity_changed")

    details = {"yaw": yaws, "baseline": round(baseline, 3),
               "pitch_baseline": round(pitch_base, 3) if pitch_base is not None else None, "frames": len(frames[:MAX_FRAMES]), "pose_hits": hits,
               "min_similarity": round(min_sim, 3) if min_sim is not None else None}
    if not reasons:
        return LivenessResult("passed", [], details)
    if reasons == ["face_not_found"]:
        return LivenessResult("inconclusive", reasons, details)
    return LivenessResult("failed", reasons, details)


def bound_status(state: dict | None, selfie_sha256: str | None) -> str:
    """The liveness status that applies to the CURRENT selfie.

    A pass only counts for the exact frame saved as the selfie (its sha256 is stored with
    the result). If the selfie was replaced afterwards, by any path or race, the pass is
    'superseded' and the session goes to review. A failure always stands.
    """
    result = (state or {}).get("result") or {}
    status = result.get("status", "not_configured")
    if status == "passed" and (not selfie_sha256 or result.get("selfie_sha256") != selfie_sha256):
        return "superseded"
    return status


def pick_selfie(frames: list[Frame], engine):  # noqa: ANN001, ANN201
    """The 'look straight' frame with the largest single face: used for the face match."""
    best, best_area = None, -1.0
    for step, img in frames:
        if step != "center":
            continue
        faces = engine.detect(img)
        if len(faces) != 1:
            continue
        area = float(faces[0][2] * faces[0][3])
        if area > best_area:
            best, best_area = img, area
    return best


class LivenessProvider(Protocol):
    name: str

    def evaluate(self, steps: list[str], frames: list[Frame]) -> LivenessResult: ...

    def pick_selfie(self, frames: list[Frame]): ...  # noqa: ANN201


class NoLiveness:
    name = "none"

    def evaluate(self, steps: list[str], frames: list[Frame]) -> LivenessResult:
        return LivenessResult("not_configured")

    def pick_selfie(self, frames: list[Frame]):  # noqa: ANN201
        return None


class BasicLiveness:
    name = "veriq_basic"

    def __init__(self, engine) -> None:  # noqa: ANN001
        self.engine = engine

    def evaluate(self, steps: list[str], frames: list[Frame]) -> LivenessResult:
        return evaluate_challenge(steps, frames, self.engine)

    def pick_selfie(self, frames: list[Frame]):  # noqa: ANN201
        return pick_selfie(frames, self.engine)


def get_liveness_provider(name: str, engine=None) -> LivenessProvider:  # noqa: ANN001
    if name == "none":
        return NoLiveness()
    if name == "veriq_basic":
        if engine is None:
            from ..config import get_settings
            from .face import get_face_engine

            engine = get_face_engine(get_settings().models_dir)
        return BasicLiveness(engine)
    raise ValueError(f"unknown liveness provider: {name}")
