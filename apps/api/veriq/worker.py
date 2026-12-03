"""Background worker: verification processing, webhook delivery, retention and expiry.

Run: python -m veriq.worker
"""

from __future__ import annotations

import asyncio
import logging
import signal
import uuid
from datetime import timedelta

from sqlalchemy import select, update

from . import db
from .config import get_settings
from .models import Artifact, VerificationSession, utcnow
from .services import events, jobs, pipeline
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
        try:
            await run_job(session, job)
            await jobs.finish(session, job)
        except Exception as e:  # noqa: BLE001
            log.exception("job %s (%s) failed", job.id, job.kind)
            await session.rollback()
            job = await session.merge(job)
            if job.kind == "process_session" and job.attempts >= jobs.MAX_ATTEMPTS["process_session"]:
                s = await session.get(VerificationSession, uuid.UUID(job.payload["session_id"]))
                if s and s.status == "processing":
                    s.status, s.decision, s.reasons = "review", "review", ["processing_error"]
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
        await session.commit()
        if old:
            log.info("retention: deleted %d artifacts", len(old))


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
