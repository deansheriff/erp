"""Customer conversations (ADR 0042): the ERP's copy of Chatwoot's chats, so staff read
them by branch inside the ERP. Chatwoot stays the source of truth; the copy is refreshed
by its webhook and a regular check for missed changes. The settings (which inboxes
show and their branches, the reading token, the webhook address), WhatsApp's templates,
the chats and their messages, and the ERP customer a chat's contact is linked to."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin

CHANNELS = ("whatsapp", "instagram", "facebook", "website", "email", "sms", "telegram", "other")
SUPPORTED_CHANNELS = ("whatsapp", "instagram", "facebook", "website")
STATUSES = ("open", "pending", "snoozed", "resolved")
MESSAGE_KINDS = ("incoming", "outgoing", "activity", "template")
SENDER_KINDS = ("contact", "user", "bot", "system")


class ConversationSettings(Base):
    """One row (id 1). The Chatwoot address and account come from the chat bot's
    connection; this keeps what only Conversations needs. Secrets are encrypted (ADR 0011)
    and never shown again."""

    __tablename__ = "conversation_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="one_row"),
        CheckConstraint("copy_days BETWEEN 1 AND 365", name="copy_days"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    copy_days: Mapped[int] = mapped_column(SmallInteger, server_default="30")  # to confirm
    # A Chatwoot administrator's access token: it reads every inbox and chat.
    reader_token_encrypted: Mapped[str | None] = mapped_column(Text)
    reader_token_hint: Mapped[str | None] = mapped_column(String(8))
    reader_name: Mapped[str | None] = mapped_column(String(255))
    # The secret part of the webhook address Chatwoot posts to.
    webhook_key_encrypted: Mapped[str | None] = mapped_column(Text)
    last_sync_at: Mapped[datetime | None]
    last_sync_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_sync_message: Mapped[str | None] = mapped_column(String(300))
    last_webhook_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class ConversationInbox(IdMixin, Base):
    """A Chatwoot inbox, as last read from Chatwoot, and whether staff see it here. Its
    branches are in ConversationInboxBranch, except for the chat bot's inboxes, which
    keep theirs in Chat bot settings."""

    __tablename__ = "conversation_inboxes"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('whatsapp', 'instagram', 'facebook', 'website', 'email', 'sms', "
            "'telegram', 'other')",
            name="channel",
        ),
    )

    inbox_id: Mapped[int] = mapped_column(Integer, unique=True)
    name: Mapped[str] = mapped_column(String(255))
    channel: Mapped[str] = mapped_column(String(10))
    shown: Mapped[bool] = mapped_column(Boolean, server_default=false())
    in_chatwoot: Mapped[bool] = mapped_column(Boolean, server_default="true")
    # Changes up to here are copied; the next check starts from it.
    synced_to: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class ConversationInboxBranch(IdMixin, Base):
    """A branch an inbox belongs to: staff working there see its chats."""

    __tablename__ = "conversation_inbox_branches"
    __table_args__ = (
        UniqueConstraint("conversation_inbox_id", "branch_id"),
        Index("ix_conversation_inbox_branches_branch_id", "branch_id"),
    )

    conversation_inbox_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversation_inboxes.id", ondelete="CASCADE")
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id", ondelete="CASCADE"))


class ConversationTemplate(IdMixin, Base):
    """A WhatsApp template of an inbox, as last read from Chatwoot, and whether staff may
    send it (19c). whatsapp.py reads and fills them."""

    __tablename__ = "conversation_templates"
    __table_args__ = (
        UniqueConstraint("conversation_inbox_id", "name", "language"),
        CheckConstraint("source IN ('meta', 'twilio')", name="source"),
    )

    conversation_inbox_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversation_inboxes.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(512))
    language: Mapped[str] = mapped_column(String(20))
    category: Mapped[str] = mapped_column(String(30))
    source: Mapped[str] = mapped_column(String(10))
    header: Mapped[str] = mapped_column(Text, server_default="")
    body: Mapped[str] = mapped_column(Text, server_default="")
    footer: Mapped[str] = mapped_column(Text, server_default="")
    buttons: Mapped[list[dict[str, str]]] = mapped_column(JSONB, server_default="[]")
    blanks: Mapped[list[dict[str, str]]] = mapped_column(JSONB, server_default="[]")
    problem: Mapped[str | None] = mapped_column(String(200))  # why the ERP can't send it
    approved: Mapped[bool] = mapped_column(Boolean, server_default=false())
    allowed: Mapped[bool] = mapped_column(Boolean, server_default=false())
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class ConversationChat(IdMixin, Base):
    """A copied Chatwoot conversation. `chatwoot_id` is the number Chatwoot shows (its
    display id). `branch_id` is set when the chat has one branch: its inbox has one, or
    the customer chose one in a shared inbox (ADR 0039)."""

    __tablename__ = "conversation_chats"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'pending', 'snoozed', 'resolved')", name="status"),
        Index("ix_conversation_chats_inbox_status", "inbox_id", "status"),
        Index("ix_conversation_chats_last_message_at", "last_message_at"),
        Index("ix_conversation_chats_contact_id", "contact_id"),
        Index("ix_conversation_chats_branch_id", "branch_id"),
    )

    chatwoot_id: Mapped[int] = mapped_column(Integer, unique=True)
    inbox_id: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(8))
    contact_id: Mapped[int | None] = mapped_column(Integer)
    contact_name: Mapped[str] = mapped_column(String(255), server_default="")
    contact_phone: Mapped[str | None] = mapped_column(String(40))
    contact_email: Mapped[str | None] = mapped_column(String(255))
    assignee_id: Mapped[int | None] = mapped_column(Integer)
    assignee_name: Mapped[str | None] = mapped_column(String(255))
    team_id: Mapped[int | None] = mapped_column(Integer)
    team_name: Mapped[str | None] = mapped_column(String(255))
    branch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("branches.id", ondelete="SET NULL")
    )
    unread: Mapped[int] = mapped_column(Integer, server_default="0")
    preview: Mapped[str] = mapped_column(String(200), server_default="")
    last_message_at: Mapped[datetime | None]
    # The customer's last message: WhatsApp's 24-hour window counts from it (19c).
    last_incoming_at: Mapped[datetime | None]
    started_at: Mapped[datetime | None]
    # Staff were told this unassigned customer is waiting. Cleared once someone answers or
    # takes the chat, so each wait is told once (19b).
    waiting_told_at: Mapped[datetime | None]
    copied_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class ConversationContactLink(IdMixin, Base):
    """The ERP customer a person linked a Chatwoot contact to (19d), for all the contact's
    chats. No customer means a person removed the link, so it isn't made again by itself.
    A WhatsApp number that links by itself has no row (customer.py)."""

    __tablename__ = "conversation_contact_links"

    contact_id: Mapped[int] = mapped_column(Integer, unique=True)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.id"), index=True)
    set_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    set_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ConversationMessage(IdMixin, Base):
    """A copied message. Files stay in Chatwoot: `files` keeps their links, and the ERP
    passes them through after checking who is asking."""

    __tablename__ = "conversation_messages"
    __table_args__ = (
        CheckConstraint("kind IN ('incoming', 'outgoing', 'activity', 'template')", name="kind"),
        CheckConstraint("sender_kind IN ('contact', 'user', 'bot', 'system')", name="sender_kind"),
        Index("ix_conversation_messages_chat_sent", "chat_id", "sent_at"),
    )

    chat_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversation_chats.id", ondelete="CASCADE")
    )
    chatwoot_id: Mapped[int] = mapped_column(Integer, unique=True)
    kind: Mapped[str] = mapped_column(String(8))
    private: Mapped[bool] = mapped_column(Boolean, server_default=false())
    content: Mapped[str] = mapped_column(Text, server_default="")
    sender_kind: Mapped[str] = mapped_column(String(7))
    sender_name: Mapped[str] = mapped_column(String(255), server_default="")
    # [{"type": "image" | "audio" | "video" | "file", "url": ..., "name": ..., "size": ...}]
    files: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    sent_at: Mapped[datetime]
    # Chatwoot couldn't deliver it (WhatsApp refused it, for example).
    failed: Mapped[bool] = mapped_column(Boolean, server_default=false())
