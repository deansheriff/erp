"""Recruitment background tasks (ADR 0040): closing jobs after their closing date,
dropping the careers page's rate-limit records after a day, rejection emails, interview
reminders, expiring unanswered offers, sending new hires their invite on their start
date, and deleting applications once the keeping period has passed."""

from celery.schedules import crontab

from app.core.db import session_scope
from app.core.worker import celery_app
from app.modules.recruitment import careers, interviews, jobs, keeping, offers, pipeline


@celery_app.task(name="recruitment.close_expired_jobs")  # type: ignore[untyped-decorator]
def close_expired_jobs() -> int:
    with session_scope() as db:
        closed = jobs.close_expired(db)
        careers.prune_attempts(db)
        return closed


@celery_app.task(name="recruitment.send_rejection_emails")  # type: ignore[untyped-decorator]
def send_rejection_emails() -> int:
    with session_scope() as db:
        return pipeline.send_due(db)


@celery_app.task(name="recruitment.interview_reminders")  # type: ignore[untyped-decorator]
def interview_reminders() -> int:
    with session_scope() as db:
        return interviews.remind_due(db)


@celery_app.task(name="recruitment.expire_offers")  # type: ignore[untyped-decorator]
def expire_offers() -> int:
    with session_scope() as db:
        return offers.expire_due(db)


@celery_app.task(name="recruitment.invite_hires")  # type: ignore[untyped-decorator]
def invite_hires() -> int:
    with session_scope() as db:
        return offers.invite_due(db)


@celery_app.task(name="recruitment.clean_up_applications")  # type: ignore[untyped-decorator]
def clean_up_applications() -> int:
    with session_scope() as db:
        return keeping.clean_up_due(db)


celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "recruitment-clean-up-applications": {
        "task": "recruitment.clean_up_applications",
        "schedule": crontab(hour=1, minute=30),  # 02:30 in Lagos
    },
    "recruitment-close-expired-jobs": {
        "task": "recruitment.close_expired_jobs",
        "schedule": crontab(hour=23, minute=5),  # 00:05 in Lagos, after the closing date
    },
    "recruitment-interview-reminders": {
        "task": "recruitment.interview_reminders",
        "schedule": crontab(hour=7, minute=0),  # 08:00 in Lagos (to confirm)
    },
    "recruitment-expire-offers": {
        "task": "recruitment.expire_offers",
        "schedule": crontab(minute="*/15"),
    },
    "recruitment-invite-hires": {
        "task": "recruitment.invite_hires",
        "schedule": crontab(hour=6, minute=0),  # 07:00 in Lagos on the start date (to confirm)
    },
    "recruitment-send-rejection-emails": {
        "task": "recruitment.send_rejection_emails",
        "schedule": crontab(minute="*/15"),
    },
}
