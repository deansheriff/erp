"""The restaurant chat bot (ADR 0038). Stage 16a: its settings (the switch, the Chatwoot
connection with encrypted secrets, the handoff rules, limits and messages), the Chatwoot
inboxes linked to branches, and the knowledge files with their versions and searchable
passages. Stage 16b: conversations, the transcript, the bot's turns, webhook events, AI
usage and what the bot remembers about each customer."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin

SWITCH = ("on", "paused", "off")
BOT_STATES = ("active", "handed_off")
CATEGORIES = ("refund", "complaint", "allergy", "food_poisoning", "legal")


class ChatbotSettings(Base):
    """One row (id 1). Off until the connection, an inbox and the AI acceptance are set.
    Every figure is a default to confirm."""

    __tablename__ = "chatbot_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="one_row"),
        CheckConstraint("switch IN ('on', 'paused', 'off')", name="switch"),
        CheckConstraint("max_turns BETWEEN 1 AND 50", name="max_turns"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence"),
        CheckConstraint("daily_cap_usd >= 0 AND daily_cap_usd <= 10000", name="daily_cap"),
        CheckConstraint("keep_days BETWEEN 1 AND 3650", name="keep_days"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    switch: Mapped[str] = mapped_column(String(6), server_default="off")
    # The Chatwoot connection. The token and secret are encrypted (ADR 0011), never shown.
    chatwoot_url: Mapped[str | None] = mapped_column(String(300))
    chatwoot_public_url: Mapped[str | None] = mapped_column(String(300))
    chatwoot_account_id: Mapped[int | None] = mapped_column(Integer)
    bot_token_encrypted: Mapped[str | None] = mapped_column(Text)
    bot_token_hint: Mapped[str | None] = mapped_column(String(8))
    webhook_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    webhook_secret_hint: Mapped[str | None] = mapped_column(String(8))
    # Handoff rules: {category: [keywords]} and the phrases that ask for a person.
    handoff_keywords: Mapped[dict[str, list[str]]] = mapped_column(JSONB, server_default="{}")
    human_phrases: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    max_turns: Mapped[int] = mapped_column(SmallInteger, server_default="6")
    confidence: Mapped[Decimal] = mapped_column(Numeric(3, 2), server_default="0.60")
    daily_cap_usd: Mapped[Decimal] = mapped_column(Numeric(10, 2), server_default="5.00")
    keep_days: Mapped[int] = mapped_column(SmallInteger, server_default="90")
    greeting: Mapped[str] = mapped_column(Text, server_default="")
    holding_message: Mapped[str] = mapped_column(Text, server_default="")
    accepted_message: Mapped[str] = mapped_column(Text, server_default="")
    rejected_message: Mapped[str] = mapped_column(Text, server_default="")


class ChatbotInbox(IdMixin, Base):
    """A Chatwoot inbox. It answers for the branches in its ChatbotInboxBranch rows: with
    one, every chat gets that branch; with several, the bot asks (ADR 0039)."""

    __tablename__ = "chatbot_inboxes"

    inbox_id: Mapped[int] = mapped_column(Integer, unique=True)
    name: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ChatbotInboxBranch(IdMixin, Base):
    """A branch an inbox answers for (ADR 0039), in the order the bot lists them, with
    the bank account given to customers who pay by transfer (none: pay on collection
    only) and the Chatwoot team its handoffs are assigned to (none: unassigned)."""

    __tablename__ = "chatbot_inbox_branches"
    __table_args__ = (
        UniqueConstraint("chatbot_inbox_id", "branch_id"),
        Index("ix_chatbot_inbox_branches_branch_id", "branch_id"),
    )

    chatbot_inbox_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chatbot_inboxes.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer, server_default="0")
    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"))
    transfer_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("bank_accounts.id"))
    team_id: Mapped[int | None] = mapped_column(Integer)


class KnowledgeFile(IdMixin, Base):
    """A Markdown knowledge file. Deleted files keep their versions until deleted
    forever, and the bot doesn't search them."""

    __tablename__ = "chatbot_knowledge_files"

    filename: Mapped[str] = mapped_column(String(80), unique=True)
    version: Mapped[int] = mapped_column(Integer, server_default="0")  # the current one
    deleted_at: Mapped[datetime | None]
    deleted_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class KnowledgeVersion(IdMixin, Base):
    __tablename__ = "chatbot_knowledge_versions"
    __table_args__ = (UniqueConstraint("file_id", "version"),)

    file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chatbot_knowledge_files.id", ondelete="CASCADE")
    )
    version: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(String(200))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class KnowledgePassage(IdMixin, Base):
    """A section of a file's current version, split at headings, for searching. Headings
    weigh more than the text under them."""

    __tablename__ = "chatbot_knowledge_passages"
    __table_args__ = (
        Index("ix_chatbot_knowledge_passages_file_id", "file_id"),
        Index("ix_chatbot_knowledge_passages_search", "search", postgresql_using="gin"),
    )

    file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chatbot_knowledge_files.id", ondelete="CASCADE")
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    heading: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    search: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('english', heading), 'A') || "
            "setweight(to_tsvector('english', body), 'B')",
            persisted=True,
        ),
    )


# ------------------------------------------------------------------ 16b conversations


class ChatbotConversation(IdMixin, Base):
    """A Chatwoot conversation the bot has seen (by its display id), with the bot's state:
    active, or handed off to people until they set it back to pending."""

    __tablename__ = "chatbot_conversations"
    __table_args__ = (
        CheckConstraint("bot_state IN ('active', 'handed_off')", name="bot_state"),
        Index("ix_chatbot_conversations_contact_id", "contact_id"),
    )

    conversation_id: Mapped[int] = mapped_column(Integer, unique=True)
    contact_id: Mapped[int | None] = mapped_column(Integer)
    inbox_id: Mapped[int | None] = mapped_column(Integer)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("branches.id"))
    bot_state: Mapped[str] = mapped_column(String(10), server_default="active")
    bot_turns: Mapped[int] = mapped_column(Integer, server_default="0")
    handoff_reason: Mapped[str | None] = mapped_column(String(300))
    handoff_category: Mapped[str | None] = mapped_column(String(20))
    handoff_at: Mapped[datetime | None]
    last_status: Mapped[str | None] = mapped_column(String(10))
    last_message_at: Mapped[datetime | None]
    summarized_at: Mapped[datetime | None]
    orders_placed: Mapped[int] = mapped_column(Integer, server_default="0")  # 16c
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ChatbotMessage(IdMixin, Base):
    """The bot's copy of a conversation's messages. Kept for the keeping period."""

    __tablename__ = "chatbot_messages"
    __table_args__ = (
        Index("ix_chatbot_messages_conversation_id_created_at", "conversation_id", "created_at"),
    )

    conversation_id: Mapped[int] = mapped_column(Integer)
    chatwoot_message_id: Mapped[int | None] = mapped_column(Integer, unique=True)
    direction: Mapped[str] = mapped_column(String(10))  # incoming or outgoing
    sender_type: Mapped[str] = mapped_column(String(12), server_default="")
    private: Mapped[bool] = mapped_column(Boolean, server_default=false())
    content: Mapped[str] = mapped_column(Text, server_default="")
    # What Chatwoot said was attached (16c): [{"file_type", "data_url", "file_size"}].
    attachments: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ChatbotTurn(IdMixin, Base):
    """One decision of the bot: the question, the reply or handoff and why, the passages
    and tool calls it used, its confidence and cost. Playground turns are dry runs."""

    __tablename__ = "chatbot_turns"
    __table_args__ = (
        Index("ix_chatbot_turns_created_at", "created_at"),
        Index("ix_chatbot_turns_conversation_id", "conversation_id"),
    )

    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    conversation_id: Mapped[int | None] = mapped_column(Integer)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("branches.id"))
    message_id: Mapped[int | None] = mapped_column(Integer)
    question: Mapped[str] = mapped_column(Text, server_default="")
    reply: Mapped[str] = mapped_column(Text, server_default="")
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    passages: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")
    tool_calls: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")
    handoff: Mapped[bool] = mapped_column(Boolean, server_default=false())
    handoff_reason: Mapped[str | None] = mapped_column(String(300))
    handoff_category: Mapped[str | None] = mapped_column(String(20))
    unanswered: Mapped[bool] = mapped_column(Boolean, server_default=false())
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), server_default="0")
    model: Mapped[str] = mapped_column(String(80), server_default="")
    dry_run: Mapped[bool] = mapped_column(Boolean, server_default=false())


class ChatbotWebhookEvent(IdMixin, Base):
    """What arrived from Chatwoot and what became of it (never the message text)."""

    __tablename__ = "chatbot_webhook_events"
    __table_args__ = (Index("ix_chatbot_webhook_events_received_at", "received_at"),)

    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    event: Mapped[str] = mapped_column(String(64), server_default="")
    conversation_id: Mapped[int | None] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(12))  # accepted ignored rejected duplicate error
    reason: Mapped[str] = mapped_column(String(64), server_default="")


class ChatbotUsage(IdMixin, Base):
    """Each AI call the bot, the Playground and the copilot make, with its cost."""

    __tablename__ = "chatbot_usage"
    __table_args__ = (Index("ix_chatbot_usage_created_at", "created_at"),)

    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    provider: Mapped[str] = mapped_column(String(10))
    model: Mapped[str] = mapped_column(String(80))
    purpose: Mapped[str] = mapped_column(String(20))  # answer summary copilot playground…
    input_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    output_tokens: Mapped[int] = mapped_column(Integer, server_default="0")
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), server_default="0")
    conversation_id: Mapped[int | None] = mapped_column(Integer)


class ChatbotContact(IdMixin, Base):
    """What the bot remembers about a Chatwoot contact, kept until deleted."""

    __tablename__ = "chatbot_contacts"

    contact_id: Mapped[int] = mapped_column(Integer, unique=True)
    name: Mapped[str] = mapped_column(String(255), server_default="")
    phone: Mapped[str] = mapped_column(String(32), server_default="")
    preferred_language: Mapped[str] = mapped_column(String(8), server_default="")
    preferences: Mapped[str] = mapped_column(Text, server_default="")
    notes: Mapped[str] = mapped_column(Text, server_default="")
    summaries: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")
    last_branch_id: Mapped[uuid.UUID | None] = mapped_column(  # ADR 0039: suggested next time
        ForeignKey("branches.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class ChatbotNotice(IdMixin, Base):
    """A message to send a customer in Chatwoot (16c: their order was accepted or
    rejected). Written in the cashier's transaction and sent by the worker."""

    __tablename__ = "chatbot_notices"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'sent', 'failed')", name="status"),
        Index("ix_chatbot_notices_status", "status"),
    )

    conversation_id: Mapped[int] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(8), server_default="pending")
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    sent_at: Mapped[datetime | None]


# ------------------------------------------------------------------ 16d the Chatwoot panel


class ChatbotAgentToken(IdMixin, Base):
    """A person's own Chatwoot access token, encrypted (ADR 0011), so what they send from
    the panel goes out under their name and their access to a conversation is checked."""

    __tablename__ = "chatbot_agent_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    token_encrypted: Mapped[str] = mapped_column(Text)
    token_hint: Mapped[str] = mapped_column(String(8))
    chatwoot_user_id: Mapped[int | None] = mapped_column(Integer)
    chatwoot_name: Mapped[str | None] = mapped_column(String(255))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class ChatbotPanelLink(IdMixin, Base):
    """A one-time code the panel shows, confirmed by its person in a signed-in ERP tab,
    then exchanged once for a panel session. Expires after ten minutes."""

    __tablename__ = "chatbot_panel_links"

    nonce_hash: Mapped[str] = mapped_column(String(64), unique=True)
    code: Mapped[str] = mapped_column(String(9), unique=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    confirmed_at: Mapped[datetime | None]
    claimed_at: Mapped[datetime | None]


class ChatbotPanelSession(IdMixin, Base):
    """A linked panel: a bearer token (only its hash is kept) with its own CSRF token;
    30 minutes idle or 12 hours at most."""

    __tablename__ = "chatbot_panel_sessions"
    __table_args__ = (Index("ix_chatbot_panel_sessions_user_id", "user_id"),)

    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    csrf_token: Mapped[str] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    revoked_at: Mapped[datetime | None]
