"""What the chat bot keeps about customers (ADR 0038, 16e), ported from bott's customer
data pages: search, one customer's memory, chats and orders, and the two deletes.

- **Delete memory only:** the name, phone, language, preferences, notes and summaries.
  Chats stay until they're past the keeping period.
- **Delete all stored data:** the memory and every conversation the bot kept for the
  contact: messages, the bot's turns, the conversation records, webhook events and
  waiting notices.

The audit log records counts only, never what was erased. Chatwoot keeps its own copy."""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.identity.schemas import Actor
from app.modules.chatbot import common, handoff
from app.modules.chatbot.models import (
    ChatbotContact,
    ChatbotConversation,
    ChatbotMessage,
    ChatbotNotice,
    ChatbotTurn,
    ChatbotWebhookEvent,
)
from app.modules.pos import service as pos

PAGE = 25


def mask(phone: str) -> str:
    """0803 *** 4412: enough to recognise, not to copy."""
    digits = "".join(c for c in phone or "" if c.isdigit())
    if len(digits) < 7:
        return "—"
    local = "0" + digits[-10:] if len(digits) >= 10 else digits
    return f"{local[:4]} *** {local[-4:]}"


def _orders(db: Session, phone: str, limit: int = 50) -> list[dict[str, Any]]:
    actor = pos.bot_actor(db)
    if actor is None or not phone:
        return []
    return pos.orders_for_phone(db, actor, phone, limit=limit)


@dataclass(frozen=True, slots=True)
class Row:
    id: uuid.UUID
    contact_id: int
    name: str
    phone: str
    language: str
    chats: int
    last_chat: datetime | None
    orders: int


def search(db: Session, actor: Actor, q: str = "", page: int = 1) -> tuple[list[Row], int]:
    """Customers the bot remembers, newest chat first: (rows on this page, total)."""
    common.require(db, actor, common.CUSTOMERS)
    query = select(ChatbotContact)
    text = " ".join(q.split())[:100]
    if text:
        digits = "".join(c for c in text if c.isdigit())
        conditions = [ChatbotContact.name.ilike(f"%{text}%")]
        if len(digits) >= 4:
            conditions.append(ChatbotContact.phone.ilike(f"%{digits[-10:]}%"))
        query = query.where(or_(*conditions))
    total = int(db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    stats = (
        select(
            ChatbotConversation.contact_id,
            func.count().label("chats"),
            func.max(ChatbotConversation.last_message_at).label("last"),
        )
        .group_by(ChatbotConversation.contact_id)
        .subquery()
    )
    rows = db.execute(
        query.add_columns(stats.c.chats, stats.c.last)
        .outerjoin(stats, stats.c.contact_id == ChatbotContact.contact_id)
        .order_by(stats.c.last.desc().nulls_last(), ChatbotContact.name)
        .offset((max(page, 1) - 1) * PAGE)
        .limit(PAGE)
    ).all()
    return [
        Row(
            c.id,
            c.contact_id,
            c.name,
            mask(c.phone),
            c.preferred_language,
            int(chats or 0),
            last,
            len(_orders(db, c.phone)),
        )
        for c, chats, last in rows
    ], total


@dataclass
class Chat:
    conversation_id: int
    started: datetime
    branch: str
    messages: list[ChatbotMessage]
    outcome: str
    handed_off: bool
    red_flag: bool


@dataclass
class Detail:
    contact: ChatbotContact
    phone: str
    chats: list[Chat] = field(default_factory=list)
    orders: list[dict[str, Any]] = field(default_factory=list)
    past: list[tuple[date | None, str]] = field(default_factory=list)  # summaries, newest first
    last_branch: str = ""  # ADR 0039: suggested next time in a shared inbox


def past_chats(summaries: list[Any] | None) -> list[tuple[date | None, str]]:
    out: list[tuple[date | None, str]] = []
    for entry in reversed(summaries or []):
        try:
            day: date | None = date.fromisoformat(str(entry.get("date", "")))
        except ValueError:
            day = None
        out.append((day, str(entry.get("summary", ""))))
    return out


def detail(db: Session, actor: Actor, row_id: uuid.UUID) -> Detail:
    common.require(db, actor, common.CUSTOMERS)
    person = db.get(ChatbotContact, row_id)
    if person is None:
        raise NotFound()
    names = {b.id: b.name for b in pos.restaurant_branches(db)}
    chats = []
    for conv in db.scalars(
        select(ChatbotConversation)
        .where(ChatbotConversation.contact_id == person.contact_id)
        .order_by(ChatbotConversation.created_at.desc())
    ):
        messages = list(
            db.scalars(
                select(ChatbotMessage)
                .where(ChatbotMessage.conversation_id == conv.conversation_id)
                .order_by(
                    ChatbotMessage.created_at, ChatbotMessage.chatwoot_message_id.nulls_last()
                )
            )
        )
        category = conv.handoff_category or ""
        chats.append(
            Chat(
                conv.conversation_id,
                conv.created_at,
                names.get(conv.branch_id, "") if conv.branch_id else "",
                messages,
                f"Handed off · {handoff.LABELS.get(category, category)}"
                if conv.bot_state == "handed_off"
                else "Answered",
                conv.bot_state == "handed_off",
                category in handoff.RED_FLAGS,
            )
        )
    return Detail(
        person,
        mask(person.phone),
        chats,
        _orders(db, person.phone, limit=10),
        past_chats(person.summaries),
        names.get(person.last_branch_id, "A former branch") if person.last_branch_id else "",
    )


@dataclass(frozen=True, slots=True)
class Erased:
    memory: int
    conversations: int = 0
    messages: int = 0
    turns: int = 0
    events: int = 0
    notices: int = 0


def _count(db: Session, model: Any, *where: Any) -> int:
    return int(db.scalar(select(func.count()).select_from(model).where(*where)) or 0)


def delete_memory(db: Session, actor: Actor, row_id: uuid.UUID) -> Erased:
    common.require(db, actor, common.CUSTOMERS)
    person = db.get(ChatbotContact, row_id)
    if person is None:
        raise NotFound()
    contact_id = person.contact_id
    db.delete(person)
    db.flush()
    common.audit(db, actor, "customer.delete_memory", "chatbot_contact", contact_id, memory=1)
    return Erased(memory=1)


def delete_all(db: Session, actor: Actor, row_id: uuid.UUID) -> Erased:
    common.require(db, actor, common.CUSTOMERS)
    person = db.get(ChatbotContact, row_id)
    if person is None:
        raise NotFound()
    contact_id = person.contact_id
    ids = list(
        db.scalars(
            select(ChatbotConversation.conversation_id).where(
                ChatbotConversation.contact_id == contact_id
            )
        )
    )
    erased = Erased(
        memory=1,
        conversations=len(ids),
        messages=_count(db, ChatbotMessage, ChatbotMessage.conversation_id.in_(ids)),
        turns=_count(db, ChatbotTurn, ChatbotTurn.conversation_id.in_(ids)),
        events=_count(db, ChatbotWebhookEvent, ChatbotWebhookEvent.conversation_id.in_(ids)),
        notices=_count(db, ChatbotNotice, ChatbotNotice.conversation_id.in_(ids)),
    )
    for model, column in (
        (ChatbotMessage, ChatbotMessage.conversation_id),
        (ChatbotTurn, ChatbotTurn.conversation_id),
        (ChatbotWebhookEvent, ChatbotWebhookEvent.conversation_id),
        (ChatbotNotice, ChatbotNotice.conversation_id),
        (ChatbotConversation, ChatbotConversation.conversation_id),
    ):
        db.execute(delete(model).where(column.in_(ids)))
    db.delete(person)
    db.flush()
    common.audit(
        db,
        actor,
        "customer.delete_all",
        "chatbot_contact",
        contact_id,
        memory=1,
        conversations=erased.conversations,
        messages=erased.messages,
        turns=erased.turns,
        events=erased.events,
        notices=erased.notices,
    )
    return erased
