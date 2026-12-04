import numpy as np
import pytest

from veriq.services.liveness import (
    LivenessResult,
    NoLiveness,
    estimate_pitch,
    estimate_yaw,
    evaluate_challenge,
    get_liveness_provider,
    pick_selfie,
)


def face_row(yaw: float, size: float = 200.0, up: float = 0.0) -> np.ndarray:
    """A YuNet-style row: x, y, w, h, right eye, left eye, nose, mouth corners, score.
    Eye distance 100 px; the nose is shifted by yaw * 100 px from the eyes' midpoint.
    Eyes-to-mouth is 100 px and the nose sits halfway (pitch ratio 0.5); `up` moves the
    nose up by up * 100 px, as raising the head does."""
    r = np.zeros(15, dtype=np.float32)
    r[0:4] = (100, 100, size, size)
    r[4:6] = (150, 150)   # right eye (on the image's left)
    r[6:8] = (250, 150)   # left eye
    r[8:10] = (200 + yaw * 100, 200 - up * 100)
    r[10:14] = (160, 250, 240, 250)
    r[14] = 0.95
    return r


class FakeEngine:
    """Each frame is a dict: {"faces": [rows], "emb": vector}; no model files needed."""

    def detect(self, img):
        rows = img["faces"]
        return np.array(rows, dtype=np.float32) if rows else np.empty((0, 15), dtype=np.float32)

    def embed(self, img, face):
        return np.asarray(img["emb"], dtype=np.float32)

    def similarity(self, a, b):
        return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))


SAME = [1.0, 0.0, 0.0]
OTHER = [0.0, 1.0, 0.0]
STEPS = ["center", "left", "right"]
YAW = {"center": 0.0, "left": 0.25, "right": -0.25}


def frames_for(steps, yaw=YAW, emb=None, n=3):
    emb = emb or {}
    return [(s, {"faces": [face_row(yaw[s])], "emb": emb.get(s, SAME)}) for s in steps for _ in range(n)]


def test_estimate_yaw_signs():
    assert estimate_yaw(face_row(0.0)) == pytest.approx(0.0)
    assert estimate_yaw(face_row(0.2)) == pytest.approx(0.2)
    assert estimate_yaw(face_row(-0.3)) == pytest.approx(-0.3)


def test_passes_with_correct_poses():
    r = evaluate_challenge(STEPS, frames_for(STEPS), FakeEngine())
    assert isinstance(r, LivenessResult)
    assert r.status == "passed", r.reasons
    assert r.reasons == []
    assert len(r.details["yaw"]) == 9


def test_turns_are_measured_from_the_users_own_center():
    # Landmarks are rarely perfectly symmetric: this face "looks straight" at yaw 0.10.
    offset = {"center": 0.10, "left": 0.35, "right": -0.15}
    assert evaluate_challenge(STEPS, frames_for(STEPS, yaw=offset), FakeEngine()).status == "passed"
    # ...and a "turn" that is really just the same offset is not a turn.
    lazy = {"center": 0.10, "left": 0.20, "right": -0.15}
    r = evaluate_challenge(STEPS, frames_for(STEPS, yaw=lazy), FakeEngine())
    assert "pose_left_not_met" in r.reasons


def rotate_row(row: np.ndarray, deg: float) -> np.ndarray:
    """Rotate a face's landmarks in the image plane (a photo or a head tilted sideways)."""
    r = row.copy()
    cx, cy = (r[4] + r[6]) / 2, (r[5] + r[7]) / 2
    a = np.deg2rad(deg)
    for i in range(4, 14, 2):
        x, y = r[i] - cx, r[i + 1] - cy
        r[i], r[i + 1] = cx + x * np.cos(a) - y * np.sin(a), cy + x * np.sin(a) + y * np.cos(a)
    return r


@pytest.mark.parametrize("deg", [20, 25, 30])
def test_photo_rotated_in_its_own_plane_fails(deg):
    # Review finding: x-only yaw read an in-plane rotation of a frontal photo as a head turn.
    frames = [("center", {"faces": [face_row(0.0)], "emb": SAME})] * 3
    frames += [("left", {"faces": [rotate_row(face_row(0.0), -deg)], "emb": SAME})] * 3
    frames += [("right", {"faces": [rotate_row(face_row(0.0), deg)], "emb": SAME})] * 3
    r = evaluate_challenge(STEPS, frames, FakeEngine())
    assert r.status == "failed", r.details
    assert "pose_left_not_met" in r.reasons and "pose_right_not_met" in r.reasons


def test_real_turn_with_slight_tilt_still_passes():
    frames = [("center", {"faces": [face_row(0.0)], "emb": SAME})] * 3
    frames += [("left", {"faces": [rotate_row(face_row(0.3), 8)], "emb": SAME})] * 3
    frames += [("right", {"faces": [rotate_row(face_row(-0.3), -8)], "emb": SAME})] * 3
    assert evaluate_challenge(STEPS, frames, FakeEngine()).status == "passed"


def test_strong_roll_is_rejected():
    assert estimate_yaw(rotate_row(face_row(0.3), 25)) is None


def test_flat_photo_tilt_fails():
    # Tilting a flat photo squeezes it evenly, so the nose/eye ratio barely moves.
    flat = {"center": 0.0, "left": 0.02, "right": -0.02}
    r = evaluate_challenge(STEPS, frames_for(STEPS, yaw=flat), FakeEngine())
    assert r.status == "failed"
    assert "pose_left_not_met" in r.reasons
    assert "pose_right_not_met" in r.reasons


def test_wrong_order_fails():
    swapped = {"center": 0.0, "left": -0.25, "right": 0.25}
    r = evaluate_challenge(STEPS, frames_for(STEPS, yaw=swapped), FakeEngine())
    assert r.status == "failed"
    assert "pose_left_not_met" in r.reasons


def test_identity_change_fails():
    r = evaluate_challenge(STEPS, frames_for(STEPS, emb={"right": OTHER}), FakeEngine())
    assert r.status == "failed"
    assert "identity_changed" in r.reasons


def test_multiple_faces_fails():
    frames = frames_for(STEPS)
    frames[4] = ("left", {"faces": [face_row(0.25), face_row(0.25, size=80)], "emb": SAME})
    r = evaluate_challenge(STEPS, frames, FakeEngine())
    assert r.status == "failed"
    assert "multiple_faces" in r.reasons


def test_no_face_is_inconclusive():
    frames = frames_for(STEPS, n=3)
    frames.append(("right", {"faces": [], "emb": SAME}))
    r = evaluate_challenge(STEPS, frames, FakeEngine())
    assert r.status == "inconclusive"
    assert r.reasons == ["face_not_found"]


def test_step_missing_from_frames_fails():
    r = evaluate_challenge(STEPS, frames_for(["center", "left"]), FakeEngine())
    assert r.status == "failed"
    assert "pose_right_not_met" in r.reasons


def test_no_center_frame_fails():
    r = evaluate_challenge(STEPS, frames_for(["left", "right"]), FakeEngine())
    assert r.status == "failed"


def test_pick_selfie_returns_largest_center_face():
    small = {"faces": [face_row(0.0, size=100)], "emb": SAME}
    big = {"faces": [face_row(0.0, size=300)], "emb": SAME}
    frames = [("center", small), ("center", big), ("left", {"faces": [face_row(0.25, size=500)], "emb": SAME})]
    assert pick_selfie(frames, FakeEngine()) is big


def test_providers():
    assert isinstance(get_liveness_provider("none"), NoLiveness)
    assert get_liveness_provider("none").evaluate([], []).status == "not_configured"
    with pytest.raises(ValueError):
        get_liveness_provider("nope")


# --- "look up" step -------------------------------------------------------------------

STEPS4 = ["center", "left", "up", "right"]


def frames4(up_value=0.12, center_up=0.0, n=3):
    rows = {"center": face_row(0.0, up=center_up), "left": face_row(0.25, up=center_up),
            "right": face_row(-0.25, up=center_up), "up": face_row(0.0, up=up_value)}
    return [(s, {"faces": [rows[s]], "emb": SAME}) for s in STEPS4 for _ in range(n)]


def test_estimate_pitch():
    assert estimate_pitch(face_row(0.0)) == pytest.approx(0.5)
    assert estimate_pitch(face_row(0.0, up=0.1)) == pytest.approx(0.4)
    # in-plane rotation (head or photo tilted sideways) doesn't change it
    assert estimate_pitch(rotate_row(face_row(0.0, up=0.1), 10)) == pytest.approx(0.4, abs=1e-4)


def test_passes_with_look_up_step():
    r = evaluate_challenge(STEPS4, frames4(), FakeEngine())
    assert r.status == "passed", r.reasons
    assert r.details["pose_hits"]["up"] == 3


def test_look_up_not_met_when_head_barely_moves():
    r = evaluate_challenge(STEPS4, frames4(up_value=0.03), FakeEngine())
    assert r.status == "failed"
    assert r.reasons == ["pose_up_not_met"]


def test_look_up_measured_from_users_own_center():
    # This face "looks straight" with the nose a bit low (ratio 0.55): +0.10 from there is a raise.
    assert evaluate_challenge(STEPS4, frames4(up_value=0.05, center_up=-0.05), FakeEngine()).status == "passed"
    # ...and the same absolute position is no raise for a face whose centre is already there.
    r = evaluate_challenge(STEPS4, frames4(up_value=0.05, center_up=0.05), FakeEngine())
    assert "pose_up_not_met" in r.reasons


def test_photo_tilted_backwards_fails_look_up():
    # A flat photo tipped back is squeezed evenly top to bottom: the nose stays halfway.
    frames = [(s, {"faces": [face_row({"left": 0.25, "right": -0.25}.get(s, 0.0))], "emb": SAME})
              for s in STEPS4 for _ in range(3)]
    r = evaluate_challenge(STEPS4, frames, FakeEngine())
    assert "pose_up_not_met" in r.reasons


def test_looking_down_is_not_up():
    r = evaluate_challenge(STEPS4, frames4(up_value=-0.15), FakeEngine())
    assert "pose_up_not_met" in r.reasons
