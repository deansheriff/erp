"""AI workforce background tasks (ADR 0041): running a task step by step, each step in
its own transaction so its progress shows as it happens, and a sweep that picks up
queued tasks a missed message left behind."""

import uuid
from datetime import timedelta

from celery.schedules import crontab
from sqlalchemy import or_, select

from app.core import clock
from app.core.db import session_scope
from app.core.worker import celery_app
from app.modules.agents import run
from app.modules.agents.models import AgentTask

MAX_STEPS_PER_RUN = 200  # the step budget pauses a task long before this


@celery_app.task(name="agents.run_task")  # type: ignore[untyped-decorator]
def run_task(task_id: str) -> int:
    key = uuid.UUID(task_id)
    steps = 0
    for _ in range(MAX_STEPS_PER_RUN):
        with session_scope() as db:
            again = run.step(db, key)
        steps += 1
        if not again:
            break
    return steps


@celery_app.task(name="agents.sweep")  # type: ignore[untyped-decorator]
def sweep() -> int:
    """Queued tasks, and working ones untouched for 10 minutes (a worker stopped)."""
    stale = clock.now() - timedelta(minutes=10)
    with session_scope() as db:
        ids = list(
            db.scalars(
                select(AgentTask.id).where(
                    or_(
                        AgentTask.status == "queued",
                        (AgentTask.status == "working") & (AgentTask.updated_at < stale),
                    )
                )
            )
        )
    for task_id in ids:
        run.request_run(task_id)
    return len(ids)


celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "agents-sweep": {"task": "agents.sweep", "schedule": crontab(minute="*")},
}


@celery_app.task(name="agents.expire_drafts")  # type: ignore[untyped-decorator]
def expire_drafts() -> int:
    from app.modules.agents import work  # noqa: PLC0415

    with session_scope() as db:
        return work.expire_due(db)


celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "agents-expire-drafts": {"task": "agents.expire_drafts", "schedule": crontab(minute=15)},
}


@celery_app.task(name="agents.remove_old_files")  # type: ignore[untyped-decorator]
def remove_old_files() -> int:
    from app.modules.agents import work  # noqa: PLC0415

    with session_scope() as db:
        return work.remove_old_files(db)


celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "agents-remove-old-files": {
        "task": "agents.remove_old_files",
        "schedule": crontab(hour=1, minute=45),  # 02:45 in Lagos
    },
}
