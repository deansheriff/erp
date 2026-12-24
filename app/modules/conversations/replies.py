"""Answering customers from the ERP (ADR 0042, 19b): replies and private notes with a
file, assigning, and the chat's status. Everything goes to Chatwoot with the person's own
token, so it is under their name and Chatwoot's own access rules apply; the copy is then
brought up to date from Chatwoot's answer.

A reply (not a note) takes the chat over: it opens the chat, which keeps the bot out of
it, and assigns it to the sender when nobody has it (agreed 2026-12-23).

Once WhatsApp's 24 hours have passed, the reply is a template a manager switched on (19c)."""

import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.files import scanner
from app.files.detect import detect
from app.files.service import sanitise_filename
from app.identity.models import User
from app.identity.schemas import Actor
from app.modules.chatbot import service as bot
from app.modules.conversations import alerts, chats, common, sync, whatsapp
from app.modules.conversations.models import ConversationChat, ConversationInbox

log = logging.getLogger(__name__)

MAX_LENGTH = 4000
MAX_FILE = 15 * 1024 * 1024  # to confirm; WhatsApp takes photos up to 5 MB
WHATSAPP_PHOTO = 5 * 1024 * 1024
WINDOW = timedelta(hours=24)  # WhatsApp's own rule
STATUSES = ("open", "pending", "resolved")
FILE_TYPES = {
    "image/png",
    "image/jpeg",
    "image/webp",
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "audio/mpeg",
    "audio/ogg",
    "video/mp4",
}


@dataclass(frozen=True, slots=True)
class Person:
    user_id: uuid.UUID
    name: str
    chatwoot_id: int


@dataclass(frozen=True, slots=True)
class Box:
    """What the reply box may do now."""

    may_reply: bool  # has the permission
    has_token: bool
    sender: str
    window_closed: bool  # WhatsApp, more than 24 hours after the customer's last message
    bot_answering: bool
    bot_inbox: bool
    resolved: bool
    assignee_user: uuid.UUID | None
    people: list[Person]


@dataclass(frozen=True, slots=True)
class Upload:
    filename: str | None
    data: bytes


def _channel(db: Session, chat: ConversationChat) -> str:
    return (
        db.scalar(
            select(ConversationInbox.channel).where(ConversationInbox.inbox_id == chat.inbox_id)
        )
        or "other"
    )


def window_closed(db: Session, chat: ConversationChat) -> bool:
    if _channel(db, chat) != "whatsapp":
        return False
    return chat.last_incoming_at is None or clock.now() - chat.last_incoming_at >= WINDOW


def people(db: Session, chat: ConversationChat) -> list[Person]:
    """Who the chat may be given to: colleagues who saved their Chatwoot token, may
    reply, and see this chat."""
    known = bot.chatwoot_user_ids(db)
    if not known:
        return []
    found = []
    for user in db.scalars(select(User).where(User.id.in_(known), User.status == "active")):
        if common.can(db, user.id, common.REPLY) and common.can_see(db, user.id, chat.id):
            found.append(Person(user.id, user.full_name or user.email, known[user.id]))
    return sorted(found, key=lambda p: p.name.lower())


def box(db: Session, actor: Actor, chat_id: uuid.UUID) -> Box:
    chat = chats.visible_chat(db, actor, chat_id)
    may = common.can(db, actor.user_id, common.REPLY)
    token = bot.agent_token(db, actor) if may else None
    listed = people(db, chat) if token else []
    bot_inbox = chat.inbox_id in common.bot_inbox_ids(db)
    return Box(
        may,
        token is not None,
        (token.chatwoot_name if token else None) or actor.full_name or actor.email,
        window_closed(db, chat),
        bot_inbox and chat.status == "pending",
        bot_inbox,
        chat.status == "resolved",
        next((p.user_id for p in listed if p.chatwoot_id == chat.assignee_id), None),
        listed,
    )


def save_token(db: Session, actor: Actor, token: str) -> None:
    common.require(db, actor, common.REPLY)
    bot.save_agent_token(db, actor, token)


def _chat(db: Session, actor: Actor, chat_id: uuid.UUID) -> ConversationChat:
    common.require(db, actor, common.REPLY)
    return chats.visible_chat(db, actor, chat_id)


def _refused(exc: bot.ChatwootError) -> Conflict:
    if exc.status == 401:
        return Conflict(
            "Chatwoot didn't accept your access token, or your Chatwoot user isn't in this "
            "inbox. Ask your administrator."
        )
    if exc.status in (403, 404):
        return Conflict("Your Chatwoot user can't open this chat. Ask to be added to its inbox.")
    return Conflict(exc.message)


def _file(db: Session, chat: ConversationChat, upload: Upload) -> tuple[str, bytes, str]:
    def no(message: str) -> ValidationFailed:
        return ValidationFailed(field_errors={"file": message})

    if len(upload.data) > MAX_FILE:
        raise no("This file is too large. The limit is 15 MB.")
    kind = detect(upload.data)
    if kind not in FILE_TYPES:
        raise no("Send a photo, PDF, Word or Excel file, voice note or MP4 video.")
    if (
        kind.startswith("image/")
        and len(upload.data) > WHATSAPP_PHOTO
        and _channel(db, chat) == "whatsapp"
    ):
        raise no("WhatsApp takes photos up to 5 MB. Send a smaller one.")
    try:
        result = scanner.get_scanner().scan([upload.data])
    except scanner.ScannerUnavailable as exc:
        raise no("The file couldn't be checked for viruses. Try again shortly.") from exc
    if not result.clean:
        log.warning("conversations.file_infected", extra={"detail": result.detail})
        raise no("This file didn't pass the virus check, so it wasn't sent.")
    return sanitise_filename(upload.filename), upload.data, kind


def send(
    db: Session,
    actor: Actor,
    chat_id: uuid.UUID,
    content: str,
    *,
    private: bool = False,
    upload: Upload | None = None,
) -> str | None:
    """Send a reply or a private note. Returns a warning when the message went but the
    take-over didn't."""
    chat = _chat(db, actor, chat_id)
    text = content.replace("\r\n", "\n").strip()
    if not text and upload is None:
        raise ValidationFailed(field_errors={"content": "Write the message."})
    if len(text) > MAX_LENGTH:
        raise ValidationFailed(field_errors={"content": "Keep it under 4,000 characters."})
    if not private and window_closed(db, chat):
        raise Conflict(
            "It's been more than 24 hours since the customer wrote. WhatsApp only allows "
            "approved templates now."
        )
    file = _file(db, chat, upload) if upload is not None else None
    warning = None
    with bot.agent_client(db, actor) as client:
        try:
            if file is None:
                sent = client.send_message(chat.chatwoot_id, text, private=private)
            else:
                sent = client.send_file(chat.chatwoot_id, text, file, private=private)
        except bot.ChatwootError as exc:
            raise _refused(exc) from exc
        # From here the customer has the message: nothing below may fail the request.
        if not private:
            warning = _take_over(db, actor, chat, client)
    sync.save_sent(db, chat, sent)
    if not private:
        chat.waiting_told_at = None
    common.audit(
        db,
        actor,
        "note" if private else "reply",
        "conversation_chat",
        chat.id,
        length=len(text),
        file=file is not None,
    )
    return warning


def templates(db: Session, actor: Actor, chat_id: uuid.UUID) -> list[whatsapp.Template]:
    """What this person could send in this chat once WhatsApp's 24 hours have passed."""
    chat = chats.visible_chat(db, actor, chat_id)
    if not common.can(db, actor.user_id, common.REPLY) or _channel(db, chat) != "whatsapp":
        return []
    return whatsapp.offered(db, chat.inbox_id)


def send_template(
    db: Session, actor: Actor, chat_id: uuid.UUID, template_id: uuid.UUID, given: dict[str, str]
) -> str | None:
    """Write again to a customer after WhatsApp's 24 hours, with a template. Returns a
    warning like `send`."""
    chat = _chat(db, actor, chat_id)
    if not window_closed(db, chat):
        raise Conflict("You can type freely now: it's less than 24 hours since they wrote.")
    template = whatsapp.find(db, chat.inbox_id, template_id)
    if template is None:
        raise Conflict("That template isn't available any more. Choose another one.")
    filled = whatsapp.fill(template, given)
    with bot.agent_client(db, actor) as client:
        try:
            sent = client.send_template(chat.chatwoot_id, filled.text, filled.params)
        except bot.ChatwootError as exc:
            raise _refused(exc) from exc
        # The message is on its way: nothing below may fail the request.
        warning = _take_over(db, actor, chat, client)
    sync.save_sent(db, chat, sent)
    chat.waiting_told_at = None
    common.audit(
        db,
        actor,
        "template",
        "conversation_chat",
        chat.id,
        template=template.name,
        language=template.language,
    )
    return warning


def _take_over(
    db: Session, actor: Actor, chat: ConversationChat, client: bot.ChatwootClient
) -> str | None:
    try:
        if chat.status != "open":
            client.toggle_status(chat.chatwoot_id, "open")
            chat.status = "open"
            bot.status_set_by_person(db, chat.chatwoot_id, "open")
        me = bot.chatwoot_user_id(db, actor.user_id)
        if chat.assignee_id is None and me is not None:
            client.assign_agent(chat.chatwoot_id, me)
            chat.assignee_id = me
            # Chatwoot's own name for them, as the next copy will have it.
            chat.assignee_name = (
                bot.chatwoot_name(db, actor.user_id) or actor.full_name or actor.email
            )
    except bot.ChatwootError as exc:
        log.warning("conversations.take_over_failed", extra={"status": exc.status})
        return "Sent, but Chatwoot didn't open the chat or assign it to you. Do that yourself."
    return None


def set_status(db: Session, actor: Actor, chat_id: uuid.UUID, status: str) -> None:
    if status not in STATUSES:
        raise ValidationFailed(field_errors={"status": "Choose open, pending or resolved."})
    chat = _chat(db, actor, chat_id)
    if chat.status == status:
        return
    with bot.agent_client(db, actor) as client:
        try:
            client.toggle_status(chat.chatwoot_id, status)
        except bot.ChatwootError as exc:
            raise _refused(exc) from exc
    before, chat.status = chat.status, status
    if status != "open":
        chat.waiting_told_at = None
    bot.status_set_by_person(db, chat.chatwoot_id, status)
    common.audit(db, actor, "status", "conversation_chat", chat.id, before=before, after=status)


def assign(db: Session, actor: Actor, chat_id: uuid.UUID, user_id: uuid.UUID | None) -> None:
    """Give the chat to yourself, a colleague, or nobody."""
    chat = _chat(db, actor, chat_id)
    person = None
    if user_id is not None:
        person = next((p for p in people(db, chat) if p.user_id == user_id), None)
        if person is None:
            raise NotFound()
    new = person.chatwoot_id if person else None
    if chat.assignee_id == new:
        return
    with bot.agent_client(db, actor) as client:
        try:
            client.assign_agent(chat.chatwoot_id, new)
        except bot.ChatwootError as exc:
            raise _refused(exc) from exc
    chat.assignee_id = new
    chat.assignee_name = (bot.chatwoot_name(db, person.user_id) or person.name) if person else None
    if person is not None:
        chat.waiting_told_at = None
        alerts.assigned(db, actor, chat, person.user_id)
    db.flush()
    common.audit(
        db,
        actor,
        "assign",
        "conversation_chat",
        chat.id,
        to=str(person.user_id) if person else None,
    )
