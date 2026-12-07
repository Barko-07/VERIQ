"""Background worker: verification processing, webhook delivery, retention and expiry.

Run: python -m veriq.worker
"""

from __future__ import annotations

import asyncio
import logging
import signal
import uuid
from datetime import timedelta

from sqlalchemy import delete, func, or_, select, update

from . import db
from .config import get_settings
from .models import Artifact, Job, VerificationSession, utcnow
from .services import events, jobs, lifecycle, pipeline
from .services.erasure import FINISHED, PII_FIELDS
from .services.storage import LocalStorage

log = logging.getLogger("veriq.worker")
HOUSEKEEPING_EVERY = 300  # seconds


async def run_job(session, job) -> None:  # noqa: ANN001
    if job.kind == "process_session":
        await pipeline.process_session(session, uuid.UUID(job.payload["session_id"]))
    elif job.kind == "deliver_webhook":
        await events.deliver(session, job.payload)
    else:
        raise ValueError(f"unknown job kind {job.kind}")


async def process_one() -> bool:
    """Claim and run one job. Returns False when the queue is empty."""
    sm = db.sessionmaker()
    async with sm() as session:
        job = await jobs.claim(session)
        if job is None:
            return False
        # Plain copies: the rollback below expires `job`, and touching an expired attribute
        # in async code raises MissingGreenlet, which used to escape and kill the job's retry.
        job_id, kind, payload = job.id, job.kind, dict(job.payload)
        try:
            await run_job(session, job)
            await jobs.finish(session, job)
        except Exception as e:  # noqa: BLE001
            log.exception("job %s (%s) failed", job_id, kind)
            await session.rollback()
            job = await session.get(Job, job_id)
            if kind == "process_session" and job.attempts >= jobs.MAX_ATTEMPTS["process_session"]:
                s = await session.get(VerificationSession, uuid.UUID(payload["session_id"]))
                if s and s.status == "processing" and await lifecycle.move(
                        session, s, "review", decision="review", reasons=["processing_error"]):
                    await events.emit(session, s, "verification.review_required")
            await jobs.finish(session, job, error=f"{type(e).__name__}: {e}")
    return True


async def housekeeping() -> None:
    settings = get_settings()
    storage = LocalStorage(settings.storage_dir)
    async with db.sessionmaker()() as session:
        now = utcnow()
        await session.execute(
            update(VerificationSession)
            .where(VerificationSession.status.in_(("created", "in_progress")), VerificationSession.expires_at < now)
            .values(status="expired")
        )
        cutoff = now - timedelta(days=settings.retention_days)
        old = (
            await session.execute(select(Artifact).where(Artifact.deleted_at.is_(None), Artifact.created_at < cutoff))
        ).scalars().all()
        for a in old:
            storage.delete(a.storage_key)
            a.deleted_at = now
        # Personal data of finished sessions (audit V9); sessions still in review keep theirs.
        pii_cutoff = now - timedelta(days=settings.pii_retention_days or settings.retention_days)
        purged = await session.execute(
            update(VerificationSession)
            .where(
                VerificationSession.status.in_(FINISHED),
                func.coalesce(VerificationSession.completed_at, VerificationSession.created_at) < pii_cutoff,
                or_(*(getattr(VerificationSession, f).is_not(None) for f in PII_FIELDS)),
            )
            .values(**PII_FIELDS)
        )
        # Finished jobs carry event payloads (external_ref); nobody reads them after delivery.
        await session.execute(delete(Job).where(Job.status.in_(("done", "failed")), Job.created_at < pii_cutoff))
        await session.commit()
        if old or purged.rowcount:
            log.info("retention: deleted %d artifacts, purged personal data of %d sessions", len(old), purged.rowcount)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()
    if not settings.is_production:
        await db.create_all()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows
            pass
    log.info("worker started")
    last_hk = 0.0
    while not stop.is_set():
        if loop.time() - last_hk > HOUSEKEEPING_EVERY:
            await housekeeping()
            last_hk = loop.time()
        if not await process_one():
            try:
                await asyncio.wait_for(stop.wait(), timeout=1.0)
            except TimeoutError:
                pass
    await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
