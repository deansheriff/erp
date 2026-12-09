"""What the bot remembers about a customer (ADR 0038), ported from bott: their name,
language, preferences and notes, and summaries of past chats, written when a chat is
resolved. The phone is kept to match orders but never sent to the AI provider."""

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import Conflict
from app.modules.assistant import service as assistant
from app.modules.chatbot import copilot, spend
from app.modules.chatbot.models import ChatbotContact, ChatbotConversation, ChatbotMessage

MAX_SUMMARIES = 5
log = logging.getLogger(__name__)


def contact(
    db: Session, contact_id: int | None, name: str = "", phone: str = ""
) -> ChatbotContact | None:
    if not contact_id:
        return None
    row = db.scalars(select(ChatbotContact).where(ChatbotContact.contact_id == contact_id)).first()
    if row is None:
        row = ChatbotContact(contact_id=contact_id, name=name[:255], phone=phone[:32], summaries=[])
        db.add(row)
        db.flush()
    else:
        if name and not row.name:
            row.name = name[:255]
        if phone and not row.phone:
            row.phone = phone[:32]
    return row


def profile(row: ChatbotContact | None) -> dict[str, Any]:
    """What the model may see (never the phone)."""
    if row is None:
        return {}
    return {
        "name": row.name,
        "preferred_language": row.preferred_language,
        "preferences": row.preferences[:400],
        "notes": row.notes[:400],
        "previous_chats": (row.summaries or [])[-2:],
    }


def summarise_closed(db: Session, conversation_id: int) -> None:
    """Once per resolved chat: a short summary added to the customer's memory."""
    state = db.scalars(
        select(ChatbotConversation).where(ChatbotConversation.conversation_id == conversation_id)
    ).first()
    if state is None or state.summarized_at is not None or not state.contact_id:
        return
    rows = list(
        db.scalars(
            select(ChatbotMessage)
            .where(
                ChatbotMessage.conversation_id == conversation_id, ChatbotMessage.private.is_(False)
            )
            .order_by(ChatbotMessage.created_at.desc())
            .limit(30)
        )
    )
    state.summarized_at = clock.now()
    if not rows:
        return
    transcript = "\n".join(
        f"{'Customer' if r.direction == 'incoming' else 'Restaurant'}: {r.content[:300]}"
        for r in reversed(rows)
    )
    try:
        summary = copilot.closed_chat_summary(db, transcript, conversation_id)
    except (spend.CapReached, Conflict, assistant.ProviderError):
        log.info("chatbot.summary_skipped", extra={"conversation_id": conversation_id})
        return
    row = contact(db, state.contact_id)
    if row is not None and summary:
        entry = {"date": clock.today().isoformat(), "summary": summary}
        row.summaries = [*(row.summaries or []), entry][-MAX_SUMMARIES:]
