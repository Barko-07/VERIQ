"""Verification session lifecycle: the one place that says which status changes are allowed.

    created ─┬─▶ in_progress ─┬─▶ processing ─┬─▶ approved
             │                │               ├─▶ declined
             │                │               └─▶ review ─┬─▶ approved
             │                │                           ├─▶ declined
             │                │                           └─▶ resubmission_required
             └────────────────┴─▶ declined (last liveness attempt failed) | canceled | expired

Every change goes through `move`, a compare-and-set on the current status: two requests
racing (double submit, two reviewers, a re-queued job) can't both win.
"""

from __future__ import annotations

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import set_committed_value

from ..models import VerificationSession

EDITABLE = frozenset({"created", "in_progress"})
TERMINAL = frozenset({"approved", "declined", "resubmission_required", "canceled", "expired"})

TRANSITIONS: dict[str, frozenset[str]] = {
    "created": frozenset({"in_progress", "processing", "declined", "canceled", "expired"}),
    "in_progress": frozenset({"processing", "declined", "canceled", "expired"}),
    "processing": frozenset({"approved", "declined", "review"}),
    "review": frozenset({"approved", "declined", "resubmission_required"}),
    **{s: frozenset() for s in TERMINAL},
}
STATUSES = frozenset(TRANSITIONS)


class InvalidTransition(Exception):
    def __init__(self, old: str, new: str) -> None:
        super().__init__(f"{old} -> {new}")
        self.old, self.new = old, new


def can_transition(old: str, new: str) -> bool:
    return new in TRANSITIONS.get(old, frozenset())


async def move(db: AsyncSession, s: VerificationSession, new: str, **values) -> bool:  # noqa: ANN003
    """Change the status from what `s` holds now to `new`, with other columns in the same write.

    Returns False when another request changed the status first (nothing is written).
    Raises InvalidTransition when the table does not allow the change at all.
    """
    old = s.status
    if not can_transition(old, new):
        raise InvalidTransition(old, new)
    res = await db.execute(
        update(VerificationSession)
        .where(VerificationSession.id == s.id, VerificationSession.status == old)
        .values(status=new, **values)
        .execution_options(synchronize_session=False)
    )
    if res.rowcount != 1:
        return False
    # Mirror the write on the loaded object without marking it dirty (no second UPDATE).
    set_committed_value(s, "status", new)
    for k, v in values.items():
        set_committed_value(s, k, v)
    return True
