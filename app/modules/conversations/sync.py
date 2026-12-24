"""Keeping the copy in step with Chatwoot (ADR 0042).

- `refresh_inboxes` reads the account's inboxes (names and channels change in Chatwoot).
- `sync_all` runs every two minutes, and on Check now: for each shown inbox it copies
  the chats active since its last check (the first time, the last `copy_days` days).
- `refresh_chat` copies one chat and its new messages. The webhook only says which chat
  changed; the ERP then reads it from Chatwoot itself, so a forged call can't put words
  in the copy.

Chatwoot's payloads are untrusted input: every field is checked and cut to size."""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import clock
from app.modules.chatbot import service as bot
from app.modules.conversations import alerts, common, whatsapp
from app.modules.conversations.models import (
    ConversationChat,
    ConversationInbox,
    ConversationMessage,
)

log = logging.getLogger(__name__)

MAX_PAGES = 40  # 25 chats a page, per inbox per check
MAX_MESSAGE_PAGES = 10  # 20 messages a page, per chat
OVERLAP = timedelta(minutes=2)  # the next check repeats a little, in case a change was missed
CHANNEL_TYPES = {
    "channel::whatsapp": "whatsapp",
    "channel::facebookpage": "facebook",
    "channel::instagram": "instagram",
    "channel::webwidget": "website",
    "channel::email": "email",
    "channel::sms": "sms",
    "channel::telegram": "telegram",
}
FILE_TYPES = ("image", "audio", "video", "file")


# ------------------------------------------------------------------ reading payloads


def _int(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if 0 < number < 2**31 else None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text(value: Any, size: int) -> str:
    return value.strip()[:size] if isinstance(value, str) else ""


def _when(value: Any) -> datetime | None:
    """Chatwoot sends Unix seconds (or, in some events, an ISO time)."""
    if isinstance(value, (int, float)) and value > 0:
        return datetime.fromtimestamp(value, UTC)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def channel_of(inbox: dict[str, Any]) -> str:
    kind = _text(inbox.get("channel_type"), 60).lower()
    if kind == "channel::twiliosms":
        medium = _text(inbox.get("medium"), 20).lower()
        return "whatsapp" if medium == "whatsapp" else "sms"
    return CHANNEL_TYPES.get(kind, "other")


KINDS: dict[Any, str] = {
    0: "incoming",
    1: "outgoing",
    2: "activity",
    3: "template",
    "incoming": "incoming",
    "outgoing": "outgoing",
    "activity": "activity",
    "template": "template",
}


def _kind(value: Any) -> str:
    if isinstance(value, str) and value.isdigit():
        value = int(value)
    return KINDS.get(value, "activity")


def _sender(message: dict[str, Any], kind: str) -> tuple[str, str]:
    """Who sent it: (contact | user | bot | system, their name)."""
    if kind == "activity":
        return "system", ""
    sender = _dict(message.get("sender"))
    name = _text(sender.get("available_name") or sender.get("name"), 255)
    raw = _text(message.get("sender_type") or sender.get("type"), 20).lower().replace("_", "")
    if raw == "contact" or (not raw and kind == "incoming"):
        return "contact", name
    if raw == "agentbot":
        return "bot", name or "Bot"
    if raw == "user":
        return "user", name
    return "system", name


def _files(message: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for item in message.get("attachments") or []:
        if not isinstance(item, dict):
            continue
        url = _text(item.get("data_url"), 2000)
        if not url.startswith(("http://", "https://")):
            continue
        kind = _text(item.get("file_type"), 10).lower()
        out.append(
            {
                "type": kind if kind in FILE_TYPES else "file",
                "url": url,
                "name": _text(item.get("file_name") or item.get("extension"), 120)
                or ("Photo" if kind == "image" else "File"),
                "size": _int(item.get("file_size")),
            }
        )
        if len(out) >= 10:
            break
    return out


def _preview(content: str, files: list[dict[str, Any]]) -> str:
    if content:
        return " ".join(content.split())[:200]
    if files:
        return "Photo" if files[0]["type"] == "image" else "File"
    return ""


# ------------------------------------------------------------------ inboxes


def refresh_inboxes(db: Session, client: bot.ChatwootClient) -> int:
    """Copy the account's inbox list. Inboxes gone from Chatwoot stop showing."""
    seen: set[int] = set()
    existing = {r.inbox_id: r for r in db.scalars(select(ConversationInbox))}
    for item in client.list_inboxes():
        inbox_id = _int(item.get("id"))
        if inbox_id is None:
            continue
        seen.add(inbox_id)
        name = _text(item.get("name"), 255) or f"Inbox {inbox_id}"
        row = existing.get(inbox_id)
        if row is None:
            row = ConversationInbox(inbox_id=inbox_id, name=name, channel=channel_of(item))
            db.add(row)
            db.flush()
        else:
            row.name, row.channel, row.in_chatwoot = name, channel_of(item), True
        if row.channel == "whatsapp":
            whatsapp.copy(db, row, item)
    for inbox_id, row in existing.items():
        if inbox_id not in seen:
            row.in_chatwoot = False
    db.flush()
    return len(seen)


# ------------------------------------------------------------------ chats


def _chosen_branch(db: Session, chatwoot_id: int) -> uuid.UUID | None:
    """In a shared inbox, the branch the customer chose with the bot (ADR 0039)."""
    return bot.chosen_branch(db, chatwoot_id)


def _save_chat(db: Session, conv: dict[str, Any], inbox_id: int) -> ConversationChat | None:
    chatwoot_id = _int(conv.get("id"))
    if chatwoot_id is None:
        return None
    meta = _dict(conv.get("meta"))
    sender, assignee, team = (
        _dict(meta.get("sender")),
        _dict(meta.get("assignee")),
        _dict(meta.get("team")),
    )
    status = _text(conv.get("status"), 10)
    row = db.scalar(select(ConversationChat).where(ConversationChat.chatwoot_id == chatwoot_id))
    if row is None:
        row = ConversationChat(chatwoot_id=chatwoot_id, inbox_id=inbox_id, status="open")
        db.add(row)
    row.inbox_id = inbox_id
    row.status = status if status in common.STATUS_LABELS else "open"
    row.contact_id = _int(sender.get("id"))
    row.contact_name = _text(sender.get("name"), 255) or "Customer"
    row.contact_phone = _text(sender.get("phone_number"), 40) or None
    row.contact_email = _text(sender.get("email"), 255) or None
    row.assignee_id = _int(assignee.get("id"))
    row.assignee_name = _text(assignee.get("available_name") or assignee.get("name"), 255) or None
    row.team_id = _int(team.get("id")) or _int(conv.get("team_id"))
    row.team_name = _text(team.get("name"), 255) or None
    row.branch_id = _chosen_branch(db, chatwoot_id)
    row.unread = _int(conv.get("unread_count")) or 0
    row.last_message_at = _when(conv.get("last_activity_at")) or _when(conv.get("timestamp"))
    row.started_at = _when(conv.get("created_at")) or row.started_at
    db.flush()
    return row


def _save_messages(db: Session, chat: ConversationChat, messages: list[dict[str, Any]]) -> int:
    """Copy new messages (and edits). Returns how many were new."""
    ids = [i for i in (_int(m.get("id")) for m in messages) if i is not None]
    known = {
        r.chatwoot_id: r
        for r in db.scalars(
            select(ConversationMessage).where(ConversationMessage.chatwoot_id.in_(ids))
        )
    }
    new = 0
    for m in messages:
        mid = _int(m.get("id"))
        sent = _when(m.get("created_at"))
        if mid is None or sent is None:
            continue
        kind = _kind(m.get("message_type"))
        sender_kind, sender_name = _sender(m, kind)
        values = {
            "kind": kind,
            "private": bool(m.get("private")),
            "content": _text(m.get("content"), 20_000),
            "sender_kind": sender_kind,
            "sender_name": sender_name,
            "files": _files(m),
            "sent_at": sent,
            "failed": _text(m.get("status"), 20).lower() == "failed",
        }
        row = known.get(mid)
        if row is None:
            db.add(ConversationMessage(chat_id=chat.id, chatwoot_id=mid, **values))
            new += 1
        elif row.chat_id == chat.id:
            for key, value in values.items():
                setattr(row, key, value)
    db.flush()
    return new


def _summarise(db: Session, chat: ConversationChat) -> None:
    """The preview line and the customer's last message time, from the copy."""
    last = db.scalars(
        select(ConversationMessage)
        .where(
            ConversationMessage.chat_id == chat.id,
            ConversationMessage.kind != "activity",
            ConversationMessage.private.is_(False),
        )
        .order_by(ConversationMessage.sent_at.desc())
        .limit(1)
    ).first()
    if last is not None:
        chat.preview = _preview(last.content, last.files)
        chat.last_message_at = max(filter(None, (chat.last_message_at, last.sent_at)))
    chat.last_incoming_at = db.scalar(
        select(func.max(ConversationMessage.sent_at)).where(
            ConversationMessage.chat_id == chat.id, ConversationMessage.kind == "incoming"
        )
    )
    db.flush()


def _copy_messages(
    db: Session, client: bot.ChatwootClient, chat: ConversationChat, floor: datetime
) -> None:
    """The latest messages, then older pages until one is already copied or older than
    the copy window."""
    before: int | None = None
    for _ in range(MAX_MESSAGE_PAGES):
        page = client.list_messages(chat.chatwoot_id, before=before)
        if not page:
            break
        new = _save_messages(db, chat, page)
        ids = [i for i in (_int(m.get("id")) for m in page) if i is not None]
        oldest_at = min((t for t in (_when(m.get("created_at")) for m in page) if t), default=None)
        if new < len(ids) or not ids or oldest_at is None or oldest_at < floor:
            break
        before = min(ids)
    last_incoming = chat.last_incoming_at
    _summarise(db, chat)
    alerts.after_copy(db, chat, last_incoming)


def _shown(db: Session, inbox_id: int | None) -> bool:
    return inbox_id is not None and inbox_id in common.shown_inbox_ids(db)


def refresh_chat(db: Session, chatwoot_id: int) -> bool:
    """Copy one chat now (after a webhook). False if it isn't in a shown inbox."""
    client = common.reader(db)
    with client:
        conv = client.get_conversation(chatwoot_id)
        if not isinstance(conv, dict):
            return False
        inbox_id = _int(conv.get("inbox_id"))
        if inbox_id is None or not _shown(db, inbox_id):
            return False
        chat = _save_chat(db, conv, inbox_id)
        if chat is None:
            return False
        _copy_messages(db, client, chat, _floor(db))
    return True


def _floor(db: Session) -> datetime:
    return clock.now() - timedelta(days=common.settings(db).copy_days)


def _sync_inbox(
    db: Session, client: bot.ChatwootClient, inbox: ConversationInbox, started: datetime
) -> int:
    floor = _floor(db)
    since = max(inbox.synced_to or floor, floor)
    copied = 0
    for page in range(1, MAX_PAGES + 1):
        convs = client.list_conversations(inbox.inbox_id, page)
        if not convs:
            break
        recent = 0
        for conv in convs:
            active = _when(conv.get("last_activity_at")) or _when(conv.get("timestamp"))
            if active is None or active < since:
                continue
            recent += 1
            chat = _save_chat(db, conv, inbox.inbox_id)
            if chat is not None:
                _copy_messages(db, client, chat, floor)
                copied += 1
        if recent == 0:  # a whole page older than the last check: the rest are older too
            break
    inbox.synced_to = started - OVERLAP
    db.flush()
    return copied


def sync_all(db: Session) -> int:
    """Copy every shown inbox's recent chats. Records how it went on the settings."""
    row = common.settings(db)
    started = clock.now()
    row.last_sync_at = started
    if not row.reader_token_encrypted or not common.connected(db):
        row.last_sync_ok = False
        row.last_sync_message = "Waiting for the Chatwoot connection and a reading token."
        db.flush()
        return 0
    copied = 0
    try:
        client = common.reader(db)
        with client:
            refresh_inboxes(db, client)
            for inbox in db.scalars(
                select(ConversationInbox)
                .where(ConversationInbox.shown, ConversationInbox.in_chatwoot)
                .order_by(ConversationInbox.inbox_id)
            ):
                copied += _sync_inbox(db, client, inbox, started)
    except bot.ChatwootError as exc:
        row.last_sync_ok = False
        row.last_sync_message = exc.message[:300]
        db.flush()
        return copied
    row.last_sync_ok = True
    row.last_sync_message = f"{copied} chat{'s' if copied != 1 else ''} copied."
    db.flush()
    return copied


def save_sent(db: Session, chat: ConversationChat, message: Any) -> None:
    """Copy the message Chatwoot returned for a reply sent from the ERP, so it shows at
    once. The webhook may be copying the same message right now: whichever is second does
    nothing."""
    if not isinstance(message, dict):
        return
    try:
        with db.begin_nested():
            _save_messages(db, chat, [message])
    except IntegrityError:
        return
    _summarise(db, chat)


# ------------------------------------------------------------------ the webhook


WEBHOOK_EVENTS = (
    "message_created",
    "message_updated",
    "conversation_created",
    "conversation_updated",
    "conversation_status_changed",
)


def webhook_target(db: Session, payload: dict[str, Any]) -> int | None:
    """The chat a webhook call is about, if it's an event we copy and its inbox shows."""
    if payload.get("event") not in WEBHOOK_EVENTS:
        return None
    conv = _dict(payload.get("conversation"))
    if conv:
        chatwoot_id = _int(conv.get("display_id")) or _int(conv.get("id"))
        inbox_id = _int(conv.get("inbox_id")) or _int(_dict(payload.get("inbox")).get("id"))
    else:
        chatwoot_id = _int(payload.get("display_id")) or _int(payload.get("id"))
        inbox_id = _int(payload.get("inbox_id")) or _int(_dict(payload.get("inbox")).get("id"))
    if chatwoot_id is None or not _shown(db, inbox_id):
        return None
    return chatwoot_id
