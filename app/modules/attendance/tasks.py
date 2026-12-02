"""Celery tasks for attendance: the clock-in reminder (ADR 0036). Runs every minute and
sends each person at most one reminder per work day."""

from app.core.db import session_scope
from app.core.worker import celery_app
from app.modules.attendance import service


@celery_app.task(name="attendance.clock_in_reminders")  # type: ignore[untyped-decorator]
def clock_in_reminders() -> int:
    with session_scope() as db:
        return service.send_clock_in_reminders(db)


celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "attendance-clock-in-reminders": {
        "task": "attendance.clock_in_reminders",
        "schedule": 60.0,
    },
}
