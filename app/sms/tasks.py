"""Celery task for the SMS outbox: sweep it every minute (ADR 0037)."""

from app.core.worker import celery_app
from app.sms import service


@celery_app.task(name="sms.send_pending")  # type: ignore[untyped-decorator]
def send_pending() -> int:
    return service.send_pending()


celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "sms-sweep": {"task": "sms.send_pending", "schedule": 60.0},
}
