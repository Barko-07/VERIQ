"""Decision engine: turns check results into approved / declined / review + reason codes.

Principles:
- Never auto-approve when any required signal is missing or uncertain -> review.
- Decline only on strong negative evidence (expired, underage, clear mismatch, failed liveness).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

DECLINE_REASONS = {"document_expired", "underage", "face_mismatch", "liveness_failed"}


@dataclass
class DecisionInput:
    mrz_found: bool
    mrz_valid: bool
    expiry_date: date | None
    birth_date: date | None
    doc_face_found: bool
    selfie_face_found: bool
    selfie_face_count: int
    face_score: float | None
    liveness: str  # passed | failed | not_configured | inconclusive
    phone_required: bool
    phone_verified: bool
    declared_type: str | None = None       # what the user chose: passport | id_card | driving_licence | residence_permit
    mrz_document_type: str | None = None   # document code from the MRZ, e.g. "P", "I", "ID", "IR"
    fraud_reasons: list[str] = field(default_factory=list)  # doc_checks + reuse; always -> review


# Documents that normally carry an MRZ. Driving licences mostly don't (manual check for now).
MRZ_DOCUMENTS = {"passport", "id_card", "residence_permit"}


@dataclass
class Decision:
    decision: str
    reasons: list[str] = field(default_factory=list)


def _age(birth: date, today: date) -> int:
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


def decide(
    x: DecisionInput,
    *,
    today: date | None = None,
    min_age: int = 18,
    match_threshold: float = 0.42,
    decline_threshold: float = 0.10,
) -> Decision:
    today = today or date.today()
    r: list[str] = []

    if not x.mrz_found:
        if x.declared_type is not None and x.declared_type not in MRZ_DOCUMENTS:
            r.append("manual_document_check")
        else:
            r.append("mrz_not_found")
    elif not x.mrz_valid:
        r.append("mrz_checksum_failed")
    if x.mrz_found and x.declared_type and x.mrz_document_type:
        is_passport = x.mrz_document_type.startswith("P")
        if (x.declared_type == "passport") != is_passport:
            r.append("document_type_mismatch")
    if x.expiry_date and x.expiry_date < today:
        r.append("document_expired")
    if x.birth_date and _age(x.birth_date, today) < min_age:
        r.append("underage")

    if not x.doc_face_found:
        r.append("document_face_not_found")
    if not x.selfie_face_found:
        r.append("selfie_face_not_found")
    elif x.selfie_face_count > 1:
        r.append("multiple_faces")
    if x.face_score is not None:
        if x.face_score < decline_threshold:
            r.append("face_mismatch")
        elif x.face_score < match_threshold:
            r.append("face_match_low_confidence")

    if x.liveness == "failed":
        r.append("liveness_failed")
    elif x.liveness != "passed":
        r.append("liveness_not_verified")

    if x.phone_required and not x.phone_verified:
        r.append("phone_not_verified")

    r.extend(code for code in x.fraud_reasons if code not in r)

    if any(code in DECLINE_REASONS for code in r):
        return Decision("declined", r)
    if r:
        return Decision("review", r)
    return Decision("approved", [])
