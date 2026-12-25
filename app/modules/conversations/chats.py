"""Reading the copied chats (ADR 0042, 19a): the list with its tabs and filters, one chat
with its messages, who it is with, and a message's files. Every query is limited to
the chats the person may see (`common.visible`); a chat they can't see is not found."""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, and_, exists, false, func, or_, select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.config import get_settings
from app.core.errors import NotFound
from app.identity.schemas import Actor
from app.modules.chatbot import service as bot
from app.modules.conversations import common
from app.modules.conversations.models import (
    ConversationChat,
    ConversationInbox,
    ConversationMessage,
)

PAGE = 50
MAX_MESSAGES = 300
TABS = ("open", "pending", "resolved")
TAB_STATUSES = {"open": ("open", "snoozed"), "pending": ("pending",), "resolved": ("resolved",)}
ASSIGNED = ("anyone", "me", "unassigned")
NOT_CHOSEN = "Branch not chosen yet"


def _zone() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def when(value: datetime | None, now: datetime | None = None) -> str:
    """2m, 14:05, Yesterday, 12 Oct, 12 Oct 2025."""
    if value is None:
        return ""
    now = now or clock.now()
    if now - value < timedelta(hours=1):
        return f"{max(int((now - value).total_seconds() // 60), 0)}m" if now >= value else "now"
    local, today = value.astimezone(_zone()), now.astimezone(_zone()).date()
    if local.date() == today:
        return local.strftime("%H:%M")
    if local.date() == today - timedelta(days=1):
        return "Yesterday"
    if local.year == today.year:
        return f"{local.day} {local.strftime('%b')}"
    return f"{local.day} {local.strftime('%b %Y')}"


def day_label(day: date, today: date) -> str:
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    return f"{day.day} {day.strftime('%b %Y')}"


def mask_phone(phone: str | None) -> str | None:
    """+234 803 ••• 4471: enough to recognise, not enough to copy."""
    if not phone:
        return None
    digits = "".join(c for c in phone if c.isdigit())
    if len(digits) < 8:
        return "•••"
    if digits.startswith("234") and len(digits) >= 10:
        return f"+234 {digits[3:6]} ••• {digits[-4:]}"
    return f"{'+' if phone.strip().startswith('+') else ''}{digits[:3]} ••• {digits[-4:]}"


def mask_email(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    return f"{email[:2]}•••@{email.split('@', 1)[1]}"


def local_day(value: datetime) -> date:
    return value.astimezone(_zone()).date()


def initials(name: str) -> str:
    parts = [p for p in name.replace("@", " ").split() if p[:1].isalnum()]
    return "".join(p[0] for p in parts[:2]).upper() or "?"


def branch_label(
    chat: ConversationChat,
    branches: dict[int, list[uuid.UUID]],
    names: dict[uuid.UUID, str],
) -> str | None:
    if chat.branch_id:
        return names.get(chat.branch_id, "A branch")
    listed = branches.get(chat.inbox_id, [])
    if len(listed) == 1:
        return names.get(listed[0], "A branch")
    return NOT_CHOSEN if listed else None


@dataclass(frozen=True, slots=True)
class Filters:
    tab: str = "open"
    q: str = ""
    branch: str = ""
    channel: str = ""
    assigned: str = "anyone"
    page: int = 1


def clean(
    tab: str,
    q: str,
    *,
    branch: str = "",
    channel: str = "",
    assigned: str = "anyone",
    page: str = "1",
) -> Filters:
    return Filters(
        tab if tab in TABS else "open",
        " ".join(q.split())[:80],
        branch.strip()[:36],
        channel if channel in common.CHANNEL_LABELS else "",
        assigned if assigned in ASSIGNED else "anyone",
        int(page) if page.isdigit() and 0 < int(page) < 1000 else 1,
    )


@dataclass(frozen=True, slots=True)
class Row:
    id: uuid.UUID
    name: str
    initials: str
    channel: str
    channel_label: str
    preview: str
    when: str
    unread: bool
    branch: str | None
    assignee: str | None
    mine: bool
    status: str


@dataclass(frozen=True, slots=True)
class Listing:
    rows: list[Row]
    counts: dict[str, int]
    more: bool
    branches: list[tuple[uuid.UUID, str]]
    channels: list[tuple[str, str]]


def _channels(db: Session) -> dict[int, str]:
    return dict(db.execute(select(ConversationInbox.inbox_id, ConversationInbox.channel)).all())


def _my_chatwoot_id(db: Session, actor: Actor) -> int | None:
    return bot.chatwoot_user_id(db, actor.user_id)


def _filtered(db: Session, actor: Actor, f: Filters) -> list[ColumnElement[bool]]:
    where: list[ColumnElement[bool]] = [common.visible(db, actor.user_id)]
    if f.q:
        like = f"%{f.q.replace('%', '').replace('_', '')}%"
        digits = "".join(c for c in f.q if c.isdigit())
        phone = ConversationChat.contact_phone.ilike(f"%{digits}%")
        where.append(
            or_(
                ConversationChat.contact_name.ilike(like),
                phone if len(digits) >= 3 else false(),
            )
        )
    if f.branch:
        try:
            branch_id = uuid.UUID(f.branch)
        except ValueError:
            branch_id = None
        if branch_id is not None:
            inboxes = [i for i, b in common.inbox_branches(db).items() if branch_id in b]
            where.append(
                or_(
                    ConversationChat.branch_id == branch_id,
                    and_(
                        ConversationChat.branch_id.is_(None),
                        ConversationChat.inbox_id.in_(inboxes),
                    ),
                )
            )
    if f.channel:
        inboxes = [i for i, c in _channels(db).items() if c == f.channel]
        where.append(ConversationChat.inbox_id.in_(inboxes))
    if f.assigned == "unassigned":
        where.append(ConversationChat.assignee_id.is_(None))
    elif f.assigned == "me":
        mine = _my_chatwoot_id(db, actor)
        where.append(ConversationChat.assignee_id == mine if mine else false())
    return where


def listing(db: Session, actor: Actor, f: Filters) -> Listing:
    common.require_reader(db, actor)
    where = _filtered(db, actor, f)
    counts = {
        tab: int(
            db.scalar(
                select(func.count())
                .select_from(ConversationChat)
                .where(*where, ConversationChat.status.in_(TAB_STATUSES[tab]))
            )
            or 0
        )
        for tab in ("open", "pending")
    }
    chats = list(
        db.scalars(
            select(ConversationChat)
            .where(*where, ConversationChat.status.in_(TAB_STATUSES[f.tab]))
            .order_by(ConversationChat.last_message_at.desc().nulls_last(), ConversationChat.id)
            .offset((f.page - 1) * PAGE)
            .limit(PAGE + 1)
        )
    )
    branches, names, channels = common.inbox_branches(db), common.branch_names(db), _channels(db)
    now, me = clock.now(), _my_chatwoot_id(db, actor)
    rows = [
        Row(
            c.id,
            c.contact_name,
            initials(c.contact_name),
            channels.get(c.inbox_id, "other"),
            common.CHANNEL_LABELS.get(channels.get(c.inbox_id, "other"), "Chat"),
            c.preview,
            when(c.last_message_at, now),
            c.unread > 0,
            branch_label(c, branches, names),
            c.assignee_name,
            me is not None and c.assignee_id == me,
            c.status,
        )
        for c in chats[:PAGE]
    ]
    shown = set(common.shown_inbox_ids(db))
    used_channels = sorted({c for i, c in channels.items() if i in shown})
    return Listing(
        rows,
        counts,
        len(chats) > PAGE,
        common.visible_branches(db, actor.user_id),
        [(c, common.CHANNEL_LABELS.get(c, c)) for c in used_channels],
    )


def waiting(db: Session, actor: Actor) -> int:
    """Open chats whose customer has no answer from staff yet, that are this person's or
    nobody's: the number on the phone's Chat tab."""
    common.require_reader(db, actor)
    answered = exists().where(
        ConversationMessage.chat_id == ConversationChat.id,
        ConversationMessage.kind == "outgoing",
        ConversationMessage.private.is_(False),
        ConversationMessage.sender_kind == "user",
        ConversationMessage.sent_at >= ConversationChat.last_incoming_at,
    )
    mine = _my_chatwoot_id(db, actor)
    return int(
        db.scalar(
            select(func.count())
            .select_from(ConversationChat)
            .where(
                common.visible(db, actor.user_id),
                ConversationChat.status == "open",
                ConversationChat.last_incoming_at.is_not(None),
                or_(
                    ConversationChat.assignee_id.is_(None),
                    ConversationChat.assignee_id == mine if mine else false(),
                ),
                ~answered,
            )
        )
        or 0
    )


# ------------------------------------------------------------------ one chat


@dataclass(frozen=True, slots=True)
class Bubble:
    id: uuid.UUID
    kind: str  # incoming | outgoing | note | activity
    sender: str
    content: str
    time: str
    files: list[dict[str, Any]]
    day: str | None  # a separator before this message
    failed: bool = False  # Chatwoot couldn't deliver it


@dataclass(frozen=True, slots=True)
class Customer:
    name: str
    initials: str
    phone: str | None
    email: str | None
    channel: str
    channel_label: str
    first_contact: date | None
    last_branch: str | None


@dataclass(frozen=True, slots=True)
class Chat:
    id: uuid.UUID
    name: str
    channel: str
    channel_label: str
    status: str
    status_label: str
    branch: str | None
    assignee: str | None
    team: str | None
    chatwoot_url: str | None
    bubbles: list[Bubble]
    earlier: bool  # older messages exist in the copy but aren't shown


def visible_chat(db: Session, actor: Actor, chat_id: uuid.UUID) -> ConversationChat:
    common.require_reader(db, actor)
    chat = db.scalars(
        select(ConversationChat).where(
            ConversationChat.id == chat_id, common.visible(db, actor.user_id)
        )
    ).first()
    if chat is None:
        raise NotFound()
    return chat


def _bubbles(messages: list[ConversationMessage]) -> list[Bubble]:
    zone, today = _zone(), clock.now().astimezone(_zone()).date()
    out: list[Bubble] = []
    last_day: date | None = None
    for m in messages:
        local = m.sent_at.astimezone(zone)
        day = day_label(local.date(), today) if local.date() != last_day else None
        last_day = local.date()
        if m.kind == "activity":
            kind = "activity"
        elif m.private:
            kind = "note"
        elif m.kind == "incoming":
            kind = "incoming"
        else:
            kind = "outgoing"
        sender = m.sender_name or {"bot": "Bot", "user": "Staff"}.get(m.sender_kind, "")
        files = [{**f, "n": n} for n, f in enumerate(m.files or [])]
        out.append(
            Bubble(m.id, kind, sender, m.content, local.strftime("%H:%M"), files, day, m.failed)
        )
    return out


def card(db: Session, chat: ConversationChat) -> Customer:
    """Who the chat is with, as Chatwoot knows them. The caller checked the chat."""
    channel = _channels(db).get(chat.inbox_id, "other")
    branch = branch_label(chat, common.inbox_branches(db), common.branch_names(db))
    first = (
        db.scalar(
            select(func.min(ConversationChat.started_at)).where(
                ConversationChat.contact_id == chat.contact_id
            )
        )
        if chat.contact_id
        else chat.started_at
    )
    started = first or chat.started_at
    last_branch = branch if branch and branch != NOT_CHOSEN else None
    if chat.contact_id:
        remembered = bot.remembered_branch(db, chat.contact_id)
        if remembered:
            last_branch = common.branch_names(db).get(remembered, last_branch)
    return Customer(
        chat.contact_name,
        initials(chat.contact_name),
        mask_phone(chat.contact_phone),
        mask_email(chat.contact_email),
        channel,
        common.CHANNEL_LABELS.get(channel, "Chat"),
        local_day(started) if started else None,
        last_branch,
    )


def chat(db: Session, actor: Actor, chat_id: uuid.UUID) -> Chat:
    found = visible_chat(db, actor, chat_id)
    total = int(
        db.scalar(
            select(func.count())
            .select_from(ConversationMessage)
            .where(ConversationMessage.chat_id == found.id)
        )
        or 0
    )
    messages = list(
        db.scalars(
            select(ConversationMessage)
            .where(ConversationMessage.chat_id == found.id)
            .order_by(ConversationMessage.sent_at.desc(), ConversationMessage.chatwoot_id.desc())
            .limit(MAX_MESSAGES)
        )
    )[::-1]
    channel = _channels(db).get(found.inbox_id, "other")
    label = common.CHANNEL_LABELS.get(channel, "Chat")
    branch = branch_label(found, common.inbox_branches(db), common.branch_names(db))
    return Chat(
        found.id,
        found.contact_name,
        channel,
        label,
        found.status,
        common.STATUS_LABELS.get(found.status, found.status),
        branch,
        found.assignee_name,
        found.team_name,
        common.open_in_chatwoot(db, found.chatwoot_id),
        _bubbles(messages),
        total > len(messages),
    )


def version(view: Chat) -> str:
    """Changes whenever what the open chat shows changes, so an open page asks "anything
    since this?" and usually gets nothing back."""
    seen = (view.status, view.assignee, view.team, view.branch, view.name, view.bubbles)
    return hashlib.sha256(repr(seen).encode()).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class FileLink:
    url: str
    type: str
    name: str


def file(db: Session, actor: Actor, chat_id: uuid.UUID, message_id: uuid.UUID, n: int) -> FileLink:
    found = visible_chat(db, actor, chat_id)
    message = db.get(ConversationMessage, message_id)
    if message is None or message.chat_id != found.id or not 0 <= n < len(message.files or []):
        raise NotFound()
    item = message.files[n]
    return FileLink(
        str(item.get("url", "")), str(item.get("type", "file")), str(item.get("name", ""))
    )
