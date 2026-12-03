from datetime import date

from veriq.services.decision import DecisionInput, decide

TODAY = date(2026, 11, 20)


def good(**over) -> DecisionInput:
    base = dict(
        mrz_found=True,
        mrz_valid=True,
        expiry_date=date(2030, 1, 1),
        birth_date=date(1995, 5, 5),
        doc_face_found=True,
        selfie_face_found=True,
        selfie_face_count=1,
        face_score=0.62,
        liveness="passed",
        phone_required=True,
        phone_verified=True,
    )
    base.update(over)
    return DecisionInput(**base)


def test_all_good_is_approved():
    d = decide(good(), today=TODAY)
    assert d.decision == "approved"
    assert d.reasons == []


def test_expired_document_declined():
    d = decide(good(expiry_date=date(2020, 1, 1)), today=TODAY)
    assert d.decision == "declined"
    assert "document_expired" in d.reasons


def test_underage_declined():
    d = decide(good(birth_date=date(2012, 1, 1)), today=TODAY, min_age=18)
    assert d.decision == "declined"
    assert "underage" in d.reasons


def test_clear_face_mismatch_declined():
    d = decide(good(face_score=0.05), today=TODAY)
    assert d.decision == "declined"
    assert "face_mismatch" in d.reasons


def test_borderline_face_goes_to_review():
    d = decide(good(face_score=0.30), today=TODAY)
    assert d.decision == "review"
    assert "face_match_low_confidence" in d.reasons


def test_liveness_not_configured_never_auto_approves():
    d = decide(good(liveness="not_configured"), today=TODAY)
    assert d.decision == "review"
    assert "liveness_not_verified" in d.reasons


def test_liveness_failed_declined():
    d = decide(good(liveness="failed"), today=TODAY)
    assert d.decision == "declined"
    assert "liveness_failed" in d.reasons


def test_mrz_not_readable_review():
    d = decide(good(mrz_found=False, mrz_valid=False, expiry_date=None, birth_date=None), today=TODAY)
    assert d.decision == "review"
    assert "mrz_not_found" in d.reasons


def test_mrz_checksum_failure_review():
    d = decide(good(mrz_valid=False), today=TODAY)
    assert d.decision == "review"
    assert "mrz_checksum_failed" in d.reasons


def test_multiple_faces_in_selfie_review():
    d = decide(good(selfie_face_count=2), today=TODAY)
    assert d.decision == "review"
    assert "multiple_faces" in d.reasons


def test_phone_not_verified_review_when_required():
    assert decide(good(phone_verified=False), today=TODAY).decision == "review"
    assert decide(good(phone_verified=False, phone_required=False), today=TODAY).decision == "approved"


def test_no_face_on_document_review():
    d = decide(good(doc_face_found=False, face_score=None), today=TODAY)
    assert d.decision == "review"
    assert "document_face_not_found" in d.reasons


def test_calibrated_face_thresholds_from_benchmark():
    # docs/BENCHMARK.md §3: match >= 0.42 (0/3000 LFW impostors), decline < 0.10.
    assert decide(good(face_score=0.40), today=TODAY).decision == "review"
    assert decide(good(face_score=0.43), today=TODAY).decision == "approved"
    assert decide(good(face_score=0.15), today=TODAY).decision == "review"
    assert decide(good(face_score=0.08), today=TODAY).decision == "declined"


def test_driving_licence_without_mrz_goes_to_manual_check_not_mrz_error():
    d = decide(good(mrz_found=False, mrz_valid=False, expiry_date=None, birth_date=None,
                    declared_type="driving_licence"), today=TODAY)
    assert d.decision == "review"
    assert "manual_document_check" in d.reasons
    assert "mrz_not_found" not in d.reasons


def test_declared_passport_but_mrz_says_id_card_is_flagged():
    d = decide(good(declared_type="passport", mrz_document_type="I"), today=TODAY)
    assert d.decision == "review"
    assert "document_type_mismatch" in d.reasons


def test_declared_id_card_matching_mrz_is_fine():
    assert decide(good(declared_type="id_card", mrz_document_type="ID"), today=TODAY).decision == "approved"
    assert decide(good(declared_type="passport", mrz_document_type="P"), today=TODAY).decision == "approved"


def test_fraud_reason_routes_to_review():
    d = decide(good(fraud_reasons=["pinfl_birth_date_mismatch"]), today=TODAY)
    assert d.decision == "review"
    assert d.reasons == ["pinfl_birth_date_mismatch"]


def test_fraud_reason_does_not_hide_a_decline():
    d = decide(good(fraud_reasons=["document_used_by_other_user"], liveness="failed"), today=TODAY)
    assert d.decision == "declined"
