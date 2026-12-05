"""Point of sale background tasks: expire loyalty points once a day (ADR 0037)."""

from celery.schedules import crontab

from app.core import clock
from app.core.db import session_scope
from app.core.worker import celery_app
from app.modules.pos import loyalty


@celery_app.task(name="pos.expire_points")  # type: ignore[untyped-decorator]
def expire_points() -> int:
    with session_scope() as db:
        return loyalty.expire(db, clock.today())


celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "pos-expire-points": {
        "task": "pos.expire_points",
        "schedule": crontab(hour=0, minute=15),  # 01:15 in Lagos
    },
}
