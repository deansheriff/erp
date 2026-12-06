"""The restaurant chat bot (ADR 0038). Stage 16a: its settings (the switch, the Chatwoot
connection with encrypted secrets, the handoff rules, limits and messages), the Chatwoot
inboxes linked to branches, and the knowledge files with their versions and searchable
passages."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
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
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin

SWITCH = ("on", "paused", "off")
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
    """A Chatwoot inbox, answering for one branch, with the bank account given to
    customers who pay by transfer (none: pay on collection only)."""

    __tablename__ = "chatbot_inboxes"
    __table_args__ = (Index("ix_chatbot_inboxes_branch_id", "branch_id"),)

    inbox_id: Mapped[int] = mapped_column(Integer, unique=True)
    name: Mapped[str] = mapped_column(String(120))
    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"))
    transfer_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("bank_accounts.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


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
