"""Customer conversations background tasks (ADR 0042): copying one chat after Chatwoot's
webhook says it changed, and, every two minutes, checking every shown inbox for changes
the webhook missed."""

import logging

from app.core.db import session_scope
from app.core.worker import celery_app
from app.modules.chatbot import service as bot
from app.modules.conversations import sync

log = logging.getLogger(__name__)
SYNC_SECONDS = 120.0


@celery_app.task(name="conversations.refresh_chat")  # type: ignore[untyped-decorator]
def refresh_chat(chatwoot_id: int) -> None:
    try:
        with session_scope() as db:
            sync.refresh_chat(db, chatwoot_id)
    except bot.ChatwootError as exc:
        log.warning(
            "conversations.refresh_failed",
            extra={"conversation_id": chatwoot_id, "status": exc.status},
        )
    except Exception:
        log.exception("conversations.refresh_failed", extra={"conversation_id": chatwoot_id})


@celery_app.task(name="conversations.sync")  # type: ignore[untyped-decorator]
def sync_all() -> int:
    with session_scope() as db:
        return sync.sync_all(db)


celery_app.conf.beat_schedule = {
    **(celery_app.conf.beat_schedule or {}),
    "conversations-sync": {"task": "conversations.sync", "schedule": SYNC_SECONDS},
}
