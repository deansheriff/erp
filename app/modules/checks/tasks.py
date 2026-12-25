"""Checks background tasks (ADR 0043): a quick look every five minutes, which also sends
the morning message when it's due, and a full pass overnight."""

from celery.schedules import crontab

from app.core.db import session_scope
from app.core.worker import celery_app
from app.modules.checks import sweep


@celery_app.task(name="checks.quick_look")  # type: ignore[untyped-decorator]
def quick_look() -> int:
    with session_scope() as db:
        found = sweep.run(db)
    with session_scope() as db:
        sweep.morning_message(db)
    return found


@celery_app.task(name="checks.full_look")  # type: ignore[untyped-decorator]
def full_look() -> int:
    with session_scope() as db:
        return sweep.run(db, full=True)


celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "checks-quick": {"task": "checks.quick_look", "schedule": crontab(minute="*/5")},
    "checks-full": {
        "task": "checks.full_look",
        "schedule": crontab(hour=1, minute=2),  # 02:02 in Lagos
    },
}
