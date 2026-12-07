"""Postgres-backed job queue (works on SQLite for dev). Lease-based: crashed jobs are re-queued."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import case, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Job, utcnow

log = logging.getLogger("veriq.jobs")
LEASE = timedelta(minutes=10)
MAX_ATTEMPTS = {"process_session": 3, "deliver_webhook": 8}


def enqueue(db: AsyncSession, kind: str, payload: dict, delay: timedelta | None = None,
            ref: str | None = None) -> None:
    """`ref`: an indexed id to find the job by (the endpoint id for webhook deliveries)."""
    db.add(Job(kind=kind, payload=payload, ref=ref, run_after=utcnow() + (delay or timedelta())))


async def claim(db: AsyncSession) -> Job | None:
    now = utcnow()
    # Recover jobs whose lease expired (worker crashed mid-job).
    await db.execute(
        update(Job).where(Job.status == "running", Job.run_after < now).values(status="queued")
    )
    job = (
        await db.execute(
            select(Job)
            .where(Job.status == "queued", Job.run_after <= now)
            # Verifications first (audit V5): a webhook backlog must not delay decisions.
            .order_by(case((Job.kind == "process_session", 0), else_=1), Job.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
    ).scalar_one_or_none()
    if job:
        job.status, job.attempts, job.run_after = "running", job.attempts + 1, now + LEASE
    await db.commit()
    return job


async def finish(db: AsyncSession, job: Job, error: str | None = None) -> None:
    if error is None:
        job.status, job.last_error = "done", None
    elif job.attempts >= MAX_ATTEMPTS.get(job.kind, 3):
        job.status, job.last_error = "failed", error[:2000]
        # No more automatic attempts (audit V20): make it loud for the operator's log alerts.
        log.error("job %s (%s) failed permanently after %s attempts: %s", job.id, job.kind, job.attempts, error[:200])
    else:
        backoff = timedelta(seconds=min(30 * 2 ** (job.attempts - 1), 6 * 3600))
        job.status, job.last_error, job.run_after = "queued", error[:2000], utcnow() + backoff
    await db.commit()
