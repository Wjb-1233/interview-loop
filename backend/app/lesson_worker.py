"""Run the persistent lesson queue in the API or in a dedicated process."""

import argparse
import asyncio
import logging

from sqlalchemy import update

from app.core.config import settings
from app.core.logging import configure_logging
from app.db.base import engine, session_factory
from app.db.migrations import assert_database_is_current
from app.db.models import LessonVideoJob, now
from app.features.plans.lesson_videos import (
    JOB_POLL_SECONDS,
    fail_overdue_jobs,
    process_next_job,
    reset_stale_jobs,
)
from app.infrastructure.llm import llm_gateway
from app.infrastructure.rate_limit import rate_limiter

logger = logging.getLogger(__name__)


async def heartbeat(job_id: str, lease: str) -> None:
    while True:
        await asyncio.sleep(20)
        async with session_factory() as db, db.begin():
            result = await db.execute(
                update(LessonVideoJob)
                .where(
                    LessonVideoJob.id == job_id,
                    LessonVideoJob.lease_id == lease,
                    LessonVideoJob.status == "RUNNING",
                )
                .values(updated_at=now())
            )
            if not result.rowcount:
                return


async def tick() -> None:
    async with session_factory() as db:
        await reset_stale_jobs(db, timeout_seconds=120)
        await fail_overdue_jobs(db)
        result = await process_next_job(db, heartbeat=heartbeat)
        if result:
            logger.info(
                "lesson_video.processed job=%s status=%s", result["jobId"], result["status"]
            )


async def run_worker(*, once: bool = False) -> None:
    if once:
        await tick()
        return
    while True:
        try:
            await tick()
        except Exception:
            logger.exception("lesson_video.worker_failed")
        await asyncio.sleep(JOB_POLL_SECONDS)


async def main(once: bool) -> None:
    configure_logging(settings.log_level)
    try:
        if settings.environment == "production":
            await assert_database_is_current()
        await rate_limiter.initialize()
        async with llm_gateway.connection_pool():
            await run_worker(once=once)
    finally:
        await rate_limiter.close()
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Process at most one job and exit")
    asyncio.run(main(parser.parse_args().once))
