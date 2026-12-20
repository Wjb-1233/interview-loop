"""Queue state shared by the worker and API, never labelled by user or job ID."""

import asyncio

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.db.base import session_factory
from app.db.models import LessonVideoJob


async def queue_metrics() -> str:
    try:
        async with asyncio.timeout(2), session_factory() as db:
            states = ("PENDING", "RUNNING", "FAILED")
            counts = dict(
                (
                    await db.execute(
                        select(LessonVideoJob.status, func.count())
                        .where(LessonVideoJob.status.in_(states))
                        .group_by(LessonVideoJob.status)
                    )
                ).all()
            )
    except (TimeoutError, SQLAlchemyError):
        return "lesson_queue_scrape_success 0\n"
    lines = ["lesson_queue_scrape_success 1", "# TYPE lesson_video_jobs gauge"]
    lines.extend(
        f'lesson_video_jobs{{status="{state}"}} {counts.get(state, 0)}' for state in states
    )
    return "\n".join(lines) + "\n"
