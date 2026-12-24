"""Conversations settings (ADR 0042): which Chatwoot inboxes staff see in the ERP and
their branches, the reading token (a Chatwoot administrator's, so every inbox can be
read), the webhook address, and how far back chats are copied."""

import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.errors import NotFound, ValidationFailed
from app.core.secrets import DecryptionFailed, decrypt, encrypt
from app.identity.schemas import Actor
from app.modules.chatbot import service as bot
from app.modules.conversations import common, sync, whatsapp
from app.modules.conversations.models import (
    SUPPORTED_CHANNELS,
    ConversationInbox,
    ConversationInboxBranch,
    ConversationTemplate,
)
from app.modules.hr import service as hr

WEBHOOK_PATH = "/webhooks/chatwoot/conversations/"
MAX_BRANCHES = 50
READER_FIELD = "reader_token"  # the form field


@dataclass(frozen=True, slots=True)
class InboxRow:
    id: uuid.UUID
    inbox_id: int
    name: str
    channel: str
    channel_label: str
    shown: bool
    supported: bool
    in_chatwoot: bool
    bot: bool  # the chat bot answers it; its branches are set in Chat bot settings
    branches: list[tuple[uuid.UUID, str]]

    @property
    def has_templates(self) -> bool:
        return self.channel == "whatsapp"


@dataclass(frozen=True, slots=True)
class SettingsView:
    connected: bool
    inboxes: list[InboxRow]
    copy_days: int
    reader_hint: str | None
    reader_name: str | None
    webhook_ready: bool
    last_sync_at: datetime | None
    last_sync_ok: bool | None
    last_sync_message: str | None
    last_webhook_at: datetime | None


def supported(channel: str) -> bool:
    """Agreed channels (2026-12-20), plus API inboxes, which often carry WhatsApp."""
    return channel in SUPPORTED_CHANNELS or channel == "other"


def view(db: Session, actor: Actor) -> SettingsView:
    common.require(db, actor, common.SETTINGS)
    row = common.settings(db)
    names = common.branch_names(db)
    branches = common.inbox_branches(db)
    bots = common.bot_inbox_ids(db)
    inboxes = [
        InboxRow(
            r.id,
            r.inbox_id,
            r.name,
            r.channel,
            common.CHANNEL_LABELS.get(r.channel, r.channel),
            r.shown,
            supported(r.channel),
            r.in_chatwoot,
            r.inbox_id in bots,
            [(b, names.get(b, "A branch")) for b in branches.get(r.inbox_id, [])],
        )
        for r in db.scalars(
            select(ConversationInbox).order_by(
                ConversationInbox.in_chatwoot.desc(), ConversationInbox.name
            )
        )
    ]
    return SettingsView(
        common.connected(db),
        inboxes,
        row.copy_days,
        row.reader_token_hint,
        row.reader_name,
        bool(row.webhook_key_encrypted),
        row.last_sync_at,
        row.last_sync_ok,
        row.last_sync_message,
        row.last_webhook_at,
    )


def branch_choices(db: Session) -> list[tuple[uuid.UUID, str]]:
    return hr.branch_choices(db)


def _inbox(db: Session, row_id: uuid.UUID) -> ConversationInbox:
    row = db.get(ConversationInbox, row_id)
    if row is None:
        raise NotFound()
    return row


def save_inbox(
    db: Session, actor: Actor, row_id: uuid.UUID, *, shown: bool, branch_ids: list[str]
) -> None:
    """Show an inbox or not, and (unless the chat bot answers it) set its branches."""
    common.require(db, actor, common.SETTINGS)
    row = _inbox(db, row_id)
    if shown and not supported(row.channel):
        raise ValidationFailed(field_errors={"shown": "This channel isn't supported yet."})
    if shown and not row.in_chatwoot:
        raise ValidationFailed(field_errors={"shown": "This inbox is no longer in Chatwoot."})
    answered_by_bot = row.inbox_id in common.bot_inbox_ids(db)
    chosen: list[uuid.UUID] = []
    if not answered_by_bot:
        active = {b for b, _ in hr.branch_choices(db)}
        for value in dict.fromkeys(v.strip() for v in branch_ids if v.strip()):
            try:
                branch_id = uuid.UUID(value)
            except ValueError:
                branch_id = None
            if branch_id is None or branch_id not in active:
                raise ValidationFailed(field_errors={"branches": "Choose active branches only."})
            chosen.append(branch_id)
        if len(chosen) > MAX_BRANCHES:
            raise ValidationFailed(field_errors={"branches": "That's too many branches."})
        db.execute(
            delete(ConversationInboxBranch).where(
                ConversationInboxBranch.conversation_inbox_id == row.id
            )
        )
        for branch_id in chosen:
            db.add(ConversationInboxBranch(conversation_inbox_id=row.id, branch_id=branch_id))
    row.shown = shown
    db.flush()
    common.audit(
        db,
        actor,
        "inbox.save",
        "conversation_inbox",
        row.id,
        inbox_id=row.inbox_id,
        shown=shown,
        branches=None if answered_by_bot else [str(b) for b in chosen],
    )


def templates(db: Session, actor: Actor, row_id: uuid.UUID) -> list[whatsapp.Template]:
    """A WhatsApp inbox's approved templates, on or off, for the settings (19c)."""
    common.require(db, actor, common.SETTINGS)
    return whatsapp.listed(db, _inbox(db, row_id).id)


def save_templates(db: Session, actor: Actor, row_id: uuid.UUID, chosen: list[str]) -> None:
    """Which of a WhatsApp inbox's templates staff may send (19c)."""
    common.require(db, actor, common.SETTINGS)
    row = _inbox(db, row_id)
    if row.channel != "whatsapp":
        raise NotFound()
    picked = set(chosen)
    on: list[str] = []
    off: list[str] = []
    # Only what the page listed can change: approved, and sendable from the ERP.
    for template in db.scalars(
        select(ConversationTemplate).where(
            ConversationTemplate.conversation_inbox_id == row.id,
            ConversationTemplate.approved,
            ConversationTemplate.problem.is_(None),
        )
    ):
        allowed = str(template.id) in picked
        if template.allowed != allowed:
            template.allowed = allowed
            (on if allowed else off).append(f"{template.name} ({template.language})")
    if not on and not off:
        return
    db.flush()
    common.audit(
        db,
        actor,
        "inbox.templates",
        "conversation_inbox",
        row.id,
        inbox_id=row.inbox_id,
        switched_on=on,
        switched_off=off,
    )


@dataclass(frozen=True, slots=True)
class SyncInput:
    copy_days: str
    reader_token: str  # blank keeps the saved one


def _is_admin(profile: Any, account_id: int | None) -> bool:
    """Chatwoot's profile lists the person's role in each account."""
    if not isinstance(profile, dict):
        return False
    for account in profile.get("accounts") or []:
        if isinstance(account, dict) and account.get("id") == account_id:
            return account.get("role") == "administrator"
    return profile.get("role") == "administrator"


def save_sync(db: Session, actor: Actor, data: SyncInput) -> None:
    common.require(db, actor, common.SETTINGS)
    row = common.settings(db)
    errors: dict[str, str] = {}
    days = data.copy_days.strip()
    if not days.isdigit() or not 1 <= int(days) <= 365:
        errors["copy_days"] = "Enter a number of days from 1 to 365."
    token = data.reader_token.strip()
    name: str | None = None
    if token:
        if len(token) < 8 or len(token) > 500 or any(c.isspace() for c in token):
            errors[READER_FIELD] = "Paste the whole access token from Chatwoot."
        elif not common.connected(db):
            errors[READER_FIELD] = "Connect Chatwoot in Chat bot settings first."
        else:
            try:
                with common.client_with(db, token) as client:
                    profile = client.get_profile()
            except bot.ChatwootError:
                errors[READER_FIELD] = "Chatwoot didn't accept that token. Copy it again."
            else:
                account_id = client.account_id
                if not _is_admin(profile, account_id):
                    errors[READER_FIELD] = (
                        "That token belongs to an agent. Use a Chatwoot administrator's "
                        "token, so every inbox can be read."
                    )
                name = str(profile.get("name") or "")[:255] or None
    if errors:
        raise ValidationFailed(field_errors=errors)
    row.copy_days = int(days)
    if token:
        row.reader_token_encrypted, row.reader_token_hint = encrypt(token), token[-4:]
        row.reader_name = name
    db.flush()
    common.audit(
        db,
        actor,
        "settings.sync",
        "conversation_settings",
        1,
        copy_days=row.copy_days,
        reader_changed=bool(token),
    )


def remove_reader(db: Session, actor: Actor) -> None:
    common.require(db, actor, common.SETTINGS)
    row = common.settings(db)
    row.reader_token_encrypted = row.reader_token_hint = row.reader_name = None
    db.flush()
    common.audit(db, actor, "settings.reader_removed", "conversation_settings", 1)


def new_webhook_key(db: Session, actor: Actor) -> None:
    """A new secret address. The old one stops working at once."""
    common.require(db, actor, common.SETTINGS)
    row = common.settings(db)
    row.webhook_key_encrypted = encrypt(secrets.token_urlsafe(24))
    db.flush()
    common.audit(db, actor, "settings.webhook_address", "conversation_settings", 1)


def webhook_url(db: Session, actor: Actor, base_url: str) -> str | None:
    common.require(db, actor, common.SETTINGS)
    key = _webhook_key(db)
    return f"{base_url.rstrip('/')}{WEBHOOK_PATH}{key}" if key else None


def _webhook_key(db: Session) -> str | None:
    row = common.settings(db)
    if not row.webhook_key_encrypted:
        return None
    try:
        return decrypt(row.webhook_key_encrypted)
    except DecryptionFailed:
        return None


def webhook_key_matches(db: Session, sent: str) -> bool:
    key = _webhook_key(db)
    return key is not None and hmac.compare_digest(key.encode(), sent.encode())


def check_now(db: Session, actor: Actor) -> None:
    """Read the inbox list at once (the rest of the check runs in the background)."""
    common.require(db, actor, common.SETTINGS)
    with common.reader(db) as client:
        try:
            sync.refresh_inboxes(db, client)
        except bot.ChatwootError as exc:
            raise ValidationFailed(field_errors={"form": exc.message}) from exc
    common.audit(db, actor, "settings.check_now", "conversation_settings", 1)
