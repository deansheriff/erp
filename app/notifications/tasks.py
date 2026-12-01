"""Celery tasks for phone notifications. The beat schedule sweeps pending pushes every
30 seconds, so a push is only delayed, never lost, if the broker was unavailable."""

from app.core.worker import celery_app
from app.notifications import push


@celery_app.task(name="notifications.push_pending")  # type: ignore[untyped-decorator]
def push_pending() -> int:
    return push.push_pending()


celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "notifications-push": {"task": "notifications.push_pending", "schedule": 30.0},
}
