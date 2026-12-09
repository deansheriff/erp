"""The keeping period (ADR 0038, 16e): every night, transcripts, the bot's turns (with
their passages and tool calls), webhook events and handled notices older than the
period (90 days, to confirm) are deleted. Customer memory stays until someone deletes it;
AI usage stays, for the spend history."""

from datetime import timedelta

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.core import clock
from app.modules.chatbot import common
from app.modules.chatbot.models import (
    ChatbotMessage,
    ChatbotNotice,
    ChatbotPanelLink,
    ChatbotTurn,
    ChatbotWebhookEvent,
)


def purge(db: Session) -> dict[str, int]:
    days = common.settings(db).keep_days
    before = clock.now() - timedelta(days=days)
    counts = {
        "messages": db.execute(
            delete(ChatbotMessage).where(ChatbotMessage.created_at < before)
        ).rowcount,  # type: ignore[attr-defined]
        "turns": db.execute(delete(ChatbotTurn).where(ChatbotTurn.created_at < before)).rowcount,  # type: ignore[attr-defined]
        "events": db.execute(
            delete(ChatbotWebhookEvent).where(ChatbotWebhookEvent.received_at < before)
        ).rowcount,  # type: ignore[attr-defined]
        "notices": db.execute(
            delete(ChatbotNotice).where(
                ChatbotNotice.created_at < before, ChatbotNotice.status != "pending"
            )
        ).rowcount,  # type: ignore[attr-defined]
        # Link codes last ten minutes; a day is plenty to keep them.
        "codes": db.execute(
            delete(ChatbotPanelLink).where(
                ChatbotPanelLink.expires_at < clock.now() - timedelta(days=1)
            )
        ).rowcount,  # type: ignore[attr-defined]
    }
    out = {k: int(v or 0) for k, v in counts.items()}
    if any(out.values()):
        record_by(
            db,
            None,
            "chatbot.keeping.purge",
            entity_type="chatbot_settings",
            entity_id="1",
            changes={"keep_days": days, **out},
        )
    return out
