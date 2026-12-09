"""Chat bot background tasks (ADR 0038): answering a customer's message and summarising a
resolved chat, queued by the webhook so Chatwoot gets its 200 at once."""

import logging
from typing import Any

from app.core.db import session_scope
from app.core.worker import celery_app
from app.modules.chatbot import memory, pipeline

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
