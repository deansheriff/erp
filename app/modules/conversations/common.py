"""Shared Customer conversations helpers (ADR 0042): permission keys, the settings row,
the Chatwoot reading client, each inbox's branches, and who may see which chat.

Who sees a chat is decided by branch (agreed 2026-12-20):
- people with every branch's conversations see every chat the ERP shows;
- others see a chat when it belongs to the branch on their HR record: the branch the
  customer chose (ADR 0039), or, until they choose, any of its inbox's branches;
- an inbox with no branch is seen only with every branch's conversations."""

import uuid
from urllib.parse import urlsplit

from sqlalchemy import ColumnElement, and_, false, or_, select, true
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.authz import engine
from app.core.errors import Conflict, PermissionDenied
from app.core.secrets import DecryptionFailed, decrypt
from app.identity.schemas import Actor
from app.modules.chatbot import service as bot
from app.modules.conversations.models import (
    ConversationChat,
    ConversationInbox,
    ConversationInboxBranch,
    ConversationSettings,
)
from app.modules.hr import service as hr

READ = "conversations.chat.read"
ALL_BRANCHES = "conversations.all_branches.read"
REPLY = "conversations.chat.reply"
SETTINGS = "conversations.settings.manage"

COPY_DAYS = 30  # to confirm
CHANNEL_LABELS = {
    "whatsapp": "WhatsApp",
    "instagram": "Instagram",
    "facebook": "Facebook",
    "website": "Website chat",
    "email": "Email",
    "sms": "SMS",
    "telegram": "Telegram",
    "other": "Other (API)",
}
STATUS_LABELS = {
    "open": "Open",
    "pending": "Pending",
    "snoozed": "Snoozed",
    "resolved": "Resolved",
}


def can(db: Session, user_id: uuid.UUID, permission: str) -> bool:
    return bool(engine.check(db, user_id, permission))


def require(db: Session, actor: Actor, permission: str) -> None:
    if not can(db, actor.user_id, permission):
        raise PermissionDenied()


def can_read(db: Session, user_id: uuid.UUID) -> bool:
    return can(db, user_id, READ) or can(db, user_id, ALL_BRANCHES)


def require_reader(db: Session, actor: Actor) -> None:
    if not can_read(db, actor.user_id):
        raise PermissionDenied()


def settings(db: Session) -> ConversationSettings:
    row = db.get(ConversationSettings, 1)
    if row is None:
        row = ConversationSettings(id=1, copy_days=COPY_DAYS)
        db.add(row)
        db.flush()
    return row


def audit(
    db: Session, actor: Actor, action: str, entity_type: str, entity_id: object, **changes: object
) -> None:
    record_by(
        db,
        actor,
        f"conversations.{action}",
        entity_type=entity_type,
        entity_id=str(entity_id),
        changes=changes or None,
    )


# ------------------------------------------------------------------ Chatwoot


def connected(db: Session) -> bool:
    """The chat bot's connection gives Chatwoot's address and account."""
    return bot.chatwoot_account(db) is not None


def chatwoot_hosts(db: Session) -> set[str]:
    account = bot.chatwoot_account(db)
    if account is None:
        return set()
    return {urlsplit(u).hostname or "" for u in (account.url, account.public_url) if u}


def open_in_chatwoot(db: Session, chatwoot_id: int) -> str | None:
    account = bot.chatwoot_account(db)
    if account is None:
        return None
    base = (account.public_url or account.url).rstrip("/")
    return f"{base}/app/accounts/{account.account_id}/conversations/{chatwoot_id}"


def client_with(db: Session, token: str) -> bot.ChatwootClient:
    account = bot.chatwoot_account(db)
    if account is None:
        raise Conflict("Connect Chatwoot in Chat bot settings first.")
    return bot.ChatwootClient(account.url, account.account_id, token)


def reader(db: Session) -> bot.ChatwootClient:
    """Chatwoot as the administrator whose token reads every inbox and chat."""
    row = settings(db)
    if not row.reader_token_encrypted:
        raise Conflict("Save a Chatwoot reading token first.")
    try:
        token = decrypt(row.reader_token_encrypted)
    except DecryptionFailed as exc:
        raise Conflict("The reading token can't be read. Save it again.") from exc
    return client_with(db, token)


# ------------------------------------------------------------------ branches


def bot_inbox_ids(db: Session) -> set[int]:
    return set(bot.bot_inbox_branches(db))


def inbox_branches(db: Session) -> dict[int, list[uuid.UUID]]:
    """Each inbox's branches, by Chatwoot inbox number. The chat bot's inboxes keep
    their list in Chat bot settings; the rest keep it here."""
    out = {inbox: branches for inbox, branches in bot.bot_inbox_branches(db).items() if branches}
    bots = bot_inbox_ids(db)
    for inbox_id, branch_id in db.execute(
        select(ConversationInbox.inbox_id, ConversationInboxBranch.branch_id).join(
            ConversationInboxBranch,
            ConversationInboxBranch.conversation_inbox_id == ConversationInbox.id,
        )
    ):
        if inbox_id not in bots:
            out.setdefault(inbox_id, []).append(branch_id)
    return out


def branch_names(db: Session) -> dict[uuid.UUID, str]:
    return hr.branch_names(db)


def home_branch(db: Session, user_id: uuid.UUID) -> uuid.UUID | None:
    employee = hr.employee_of_user(db, user_id)
    return hr.branches_of(db, [employee]).get(employee) if employee else None


def shown_inbox_ids(db: Session) -> list[int]:
    return list(
        db.scalars(
            select(ConversationInbox.inbox_id).where(
                ConversationInbox.shown, ConversationInbox.in_chatwoot
            )
        )
    )


def sees_everything(db: Session, user_id: uuid.UUID) -> bool:
    return can(db, user_id, ALL_BRANCHES)


def visible(db: Session, user_id: uuid.UUID) -> ColumnElement[bool]:
    """A WHERE clause for the chats this person may see (never filter after loading)."""
    shown = shown_inbox_ids(db)
    if not shown:
        return false()
    in_shown = ConversationChat.inbox_id.in_(shown)
    if sees_everything(db, user_id):
        return and_(in_shown, true())
    if not can(db, user_id, READ):
        return false()
    home = home_branch(db, user_id)
    if home is None:
        return false()
    inboxes = [i for i, branches in inbox_branches(db).items() if home in branches]
    chosen_here = ConversationChat.branch_id == home
    unchosen_here = and_(
        ConversationChat.branch_id.is_(None),
        ConversationChat.inbox_id.in_(inboxes) if inboxes else false(),
    )
    return and_(in_shown, or_(chosen_here, unchosen_here))


def visible_branches(db: Session, user_id: uuid.UUID) -> list[tuple[uuid.UUID, str]]:
    """The branches this person can filter by."""
    names = branch_names(db)
    if sees_everything(db, user_id):
        used = {b for branches in inbox_branches(db).values() for b in branches}
        return sorted(((b, names.get(b, "A branch")) for b in used), key=lambda x: x[1])
    home = home_branch(db, user_id)
    return [(home, names.get(home, "Your branch"))] if home and can(db, user_id, READ) else []


def can_see(db: Session, user_id: uuid.UUID, chat_id: uuid.UUID) -> bool:
    return (
        db.scalar(
            select(ConversationChat.id).where(ConversationChat.id == chat_id, visible(db, user_id))
        )
        is not None
    )
