"""What other modules use of chat (ADR 0034, ADR 0041 18d).

- **Bots**: a module whose accounts take part in direct messages (the AI workforce's
  agents) registers hooks. Chat then lists those accounts for the people allowed to talk
  to them, lets those people open a direct message with them, and hands each message sent
  there to the module. Chat never imports the module.
- **Posting as an account**: the module answers in the direct message with `post_as`,
  optionally with a card (a title, a line and links within the app).
"""

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.identity.schemas import Actor
from app.modules.chat import common
from app.modules.chat.models import BODY_LIMIT, ChatMember, Conversation, Message

LINK = re.compile(r"^/(?!/)[A-Za-z0-9/_\-.?=&+%:#]*$")
MAX_CARD_LINKS = 4


@dataclass(frozen=True, slots=True)
class BotInfo:
    """What the chat page shows about a bot: a subtitle, a status line, and where its
    work is."""

    subtitle: str
    status: str = ""
    busy: bool = False  # working now: the page checks the status line again
    link: str | None = None
    link_label: str = ""
    note: str = ""  # under the composer


@dataclass(frozen=True, slots=True)
class BotHooks:
    # Is this account a bot (whoever asks)?
    is_bot: Callable[[Session, uuid.UUID], bool]
    # The bots this person may message: (user id, name, a line about it).
    listed: Callable[[Session, Actor], list[tuple[uuid.UUID, str, str]]]
    # May this person message this bot?
    can_talk: Callable[[Session, Actor, uuid.UUID], bool]
    # A message the person sent the bot (inside the sending transaction): the bot's
    # account, the text, and whether a file came with it.
    received: Callable[[Session, Actor, uuid.UUID, str, bool], None]
    # The header and composer details for a conversation with the bot.
    info: Callable[[Session, Actor, uuid.UUID], BotInfo | None]


_HOOKS: list[BotHooks] = []


def register_bot(hooks: BotHooks) -> None:
    if hooks not in _HOOKS:
        _HOOKS.append(hooks)


def _hooks_for(db: Session, user_id: uuid.UUID) -> BotHooks | None:
    return next((h for h in _HOOKS if h.is_bot(db, user_id)), None)


def is_bot(db: Session, user_id: uuid.UUID) -> bool:
    return _hooks_for(db, user_id) is not None


def listed_bots(db: Session, actor: Actor) -> list[tuple[uuid.UUID, str, str]]:
    return [row for h in _HOOKS for row in h.listed(db, actor)]


def uses_chat(db: Session, user_id: uuid.UUID) -> bool:
    return common.can(db, user_id, common.USE)


def can_talk(db: Session, actor: Actor, user_id: uuid.UUID) -> bool:
    hooks = _hooks_for(db, user_id)
    return hooks is not None and hooks.can_talk(db, actor, user_id)


def direct_bot(db: Session, conversation: Conversation, viewer: uuid.UUID) -> uuid.UUID | None:
    """The bot on the other side of a direct message, if it is one."""
    if conversation.kind != "direct":
        return None
    others = [u for u in common.member_ids(db, conversation.id) if u != viewer]
    return others[0] if others and is_bot(db, others[0]) else None


def bot_info(db: Session, actor: Actor, conversation: Conversation) -> BotInfo | None:
    bot = direct_bot(db, conversation, actor.user_id)
    hooks = _hooks_for(db, bot) if bot else None
    return hooks.info(db, actor, bot) if hooks and bot else None


def hand_to_bot(
    db: Session, actor: Actor, conversation: Conversation, message: Message, *, attached: bool
) -> None:
    """After a person's message in a direct message with a bot: the bot has "read" it
    (it never gets chat's emails) and its module takes it."""
    bot = direct_bot(db, conversation, actor.user_id)
    hooks = _hooks_for(db, bot) if bot else None
    if hooks is None or bot is None:
        return
    member = db.scalars(
        select(ChatMember).where(
            ChatMember.conversation_id == conversation.id, ChatMember.user_id == bot
        )
    ).one_or_none()
    if member is not None:
        member.last_read_message_id = message.id
    hooks.received(db, actor, bot, message.body, attached)


def direct_between(db: Session, person: uuid.UUID, bot: uuid.UUID) -> uuid.UUID:
    """The direct message between a person and a bot, created the first time (no
    permission checks: the bot's module has checked)."""
    key = ":".join(sorted((str(person), str(bot))))
    found = db.scalar(select(Conversation.id).where(Conversation.direct_key == key))
    if found is not None:
        return found
    row = Conversation(kind="direct", direct_key=key, created_by=person)
    db.add(row)
    db.flush()
    db.add_all(
        [
            ChatMember(conversation_id=row.id, user_id=person),
            ChatMember(conversation_id=row.id, user_id=bot),
        ]
    )
    db.flush()
    return row.id


def _card(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw:
        return None
    links = [
        {"label": str(link.get("label", ""))[:60], "href": str(link.get("href", ""))}
        for link in raw.get("links") or []
        if isinstance(link, dict) and LINK.match(str(link.get("href", "")))
    ][:MAX_CARD_LINKS]
    return {
        "title": str(raw.get("title", ""))[:120],
        "text": str(raw.get("text", ""))[:300],
        "tone": str(raw.get("tone", "neutral"))[:10],
        "links": links,
    }


def post_as(
    db: Session,
    sender: uuid.UUID,
    conversation_id: uuid.UUID,
    body: str,
    card: dict[str, Any] | None = None,
) -> uuid.UUID:
    """A message from an account that doesn't use chat's pages (a bot), with an optional
    card. The sender must be a member; it doesn't notify anyone but the open pages (its
    module notifies the person in its own words)."""
    member = db.scalars(
        select(ChatMember).where(
            ChatMember.conversation_id == conversation_id, ChatMember.user_id == sender
        )
    ).one_or_none()
    conversation = db.get(Conversation, conversation_id)
    if member is None or conversation is None:
        raise ValueError("The sender isn't in this conversation.")
    text = (body or "").strip()
    if len(text) > BODY_LIMIT:
        text = text[: BODY_LIMIT - 1] + "…"
    message = Message(
        conversation_id=conversation_id, sender_id=sender, body=text, card=_card(card)
    )
    db.add(message)
    db.flush()
    conversation.last_message_at = clock.now()
    member.last_read_message_id = message.id
    db.flush()
    common.notify(db, conversation_id, "message", message=str(message.id))
    return message.id
