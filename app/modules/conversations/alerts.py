"""Telling staff about customers who write (ADR 0042, 19b; agreed 2026-12-23).

- A chat assigned to someone: that person hears about each new customer message.
- A chat nobody has: everyone who may reply at the chat's branch hears once, until
  someone answers or takes it. Until the customer chooses a branch, that is every branch
  of the inbox; an inbox with no branch tells the repliers who see every branch.
- A chat the bot is answering (pending) tells nobody; it does once the bot hands over.

Runs after each copy. An inbox's first copy tells nobody: its chats are old news.
Notifications say who and where, never what the customer wrote."""

import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.identity.schemas import Actor
from app.modules.chatbot import service as bot
from app.modules.conversations import common
from app.modules.conversations.models import (
    ConversationChat,
    ConversationInbox,
    ConversationMessage,
)
from app.notifications import service as notifications

RECENT = timedelta(hours=24)  # an older message found late isn't worth a sound
ENTITY = "conversation_chat"


def link(chat: ConversationChat) -> str:
    return f"/conversations?c={chat.id}"


def _answered(db: Session, chat: ConversationChat) -> bool:
    """Staff (not the bot) wrote to the customer after their last message."""
    return (
        db.scalar(
            select(ConversationMessage.id)
            .where(
                ConversationMessage.chat_id == chat.id,
                ConversationMessage.kind == "outgoing",
                ConversationMessage.private.is_(False),
                ConversationMessage.sender_kind == "user",
                ConversationMessage.sent_at >= chat.last_incoming_at,
            )
            .limit(1)
        )
        is not None
    )


def branches_of(db: Session, chat: ConversationChat) -> list[uuid.UUID]:
    if chat.branch_id is not None:
        return [chat.branch_id]
    return common.inbox_branches(db).get(chat.inbox_id, [])


def repliers(db: Session, chat: ConversationChat) -> list[uuid.UUID]:
    """Who hears about a chat nobody has."""
    branches = branches_of(db, chat)

    def told(actor: Actor) -> bool:
        if not common.can(db, actor.user_id, common.REPLY):
            return False
        if branches:
            return common.home_branch(db, actor.user_id) in branches
        return common.sees_everything(db, actor.user_id)

    return notifications.deciders(db, told)


def _place(db: Session, chat: ConversationChat) -> str:
    names = common.branch_names(db)
    return ", ".join(names[b] for b in branches_of(db, chat) if b in names)


def after_copy(db: Session, chat: ConversationChat, previous: datetime | None) -> None:
    """`previous` is the customer's last message time before this copy."""
    if chat.status != "open" or chat.last_incoming_at is None or _answered(db, chat):
        chat.waiting_told_at = None
        return
    inbox = db.scalars(
        select(ConversationInbox).where(ConversationInbox.inbox_id == chat.inbox_id)
    ).first()
    if inbox is None or inbox.synced_to is None:
        return
    if clock.now() - chat.last_incoming_at > RECENT:
        return
    channel = common.CHANNEL_LABELS.get(inbox.channel, "chat")
    if chat.assignee_id is not None:
        chat.waiting_told_at = None
        if previous is not None and chat.last_incoming_at <= previous:
            return
        mine = [u for u, c in bot.chatwoot_user_ids(db).items() if c == chat.assignee_id]
        notifications.notify(
            db,
            [u for u in mine if common.can_see(db, u, chat.id)],
            "message",
            f"New message from {chat.contact_name}",
            context=channel,
            link=link(chat),
            entity_type=ENTITY,
            entity_id=str(chat.id),
        )
        return
    if chat.waiting_told_at is not None:
        return
    chat.waiting_told_at = clock.now()
    place = _place(db, chat)
    notifications.notify(
        db,
        repliers(db, chat),
        "message",
        f"{chat.contact_name} is waiting for a reply",
        context=f"{channel} · {place}" if place else channel,
        link=link(chat),
        entity_type=ENTITY,
        entity_id=str(chat.id),
    )


def assigned(db: Session, actor: Actor, chat: ConversationChat, user_id: uuid.UUID) -> None:
    notifications.notify(
        db,
        [user_id],
        "message",
        f"{actor.full_name or 'A colleague'} gave you {chat.contact_name}'s chat",
        context=_place(db, chat) or None,
        link=link(chat),
        entity_type=ENTITY,
        entity_id=str(chat.id),
        exclude=actor.user_id,
    )
