"""Chat bot background tasks (ADR 0038): answering a customer's message and summarising a
resolved chat, queued by the webhook so Chatwoot gets its 200 at once; and, every minute,
sending the messages that tell customers their order was accepted or rejected (16c); and,
nightly, deleting chats past the keeping period (16e)."""

import logging
from typing import Any

from celery.schedules import crontab

from app.core.db import session_scope
from app.core.worker import celery_app
from app.modules.chatbot import keeping, memory, notices, pipeline

log = logging.getLogger(__name__)


@celery_app.task(name="chatbot.process_message")  # type: ignore[untyped-decorator]
def process_message(payload: dict[str, Any]) -> None:
    conversation_id = pipeline.conversation_id_of(payload)
    try:
        with session_scope() as db:
            pipeline.process(db, payload)
    except Exception:
        log.exception("chatbot.process_failed", extra={"conversation_id": conversation_id})
        with session_scope() as db:
            pipeline.failed(db, conversation_id)


@celery_app.task(name="chatbot.summarise")  # type: ignore[untyped-decorator]
def summarise(conversation_id: int) -> None:
    try:
        with session_scope() as db:
            memory.summarise_closed(db, conversation_id)
    except Exception:
        log.exception("chatbot.summarise_failed", extra={"conversation_id": conversation_id})


@celery_app.task(name="chatbot.send_notices")  # type: ignore[untyped-decorator]
def send_notices() -> int:
    with session_scope() as db:
        return notices.send_pending(db)


celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "chatbot-send-notices": {"task": "chatbot.send_notices", "schedule": 60.0},
}


@celery_app.task(name="chatbot.purge")  # type: ignore[untyped-decorator]
def purge() -> dict[str, int]:
    with session_scope() as db:
        return keeping.purge(db)


celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "chatbot-purge": {"task": "chatbot.purge", "schedule": crontab(hour=2, minute=10)},
}
