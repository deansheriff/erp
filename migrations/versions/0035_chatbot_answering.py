"""The restaurant chat bot, stage 16b (ADR 0038): conversations and the bot's state in
each, the transcript, the bot's turns, webhook events, AI usage with its cost, and what
the bot remembers about each customer.

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-06 05:19:30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chatbot_contacts",
        sa.Column("contact_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), server_default="", nullable=False),
        sa.Column("phone", sa.String(length=32), server_default="", nullable=False),
        sa.Column("preferred_language", sa.String(length=8), server_default="", nullable=False),
        sa.Column("preferences", sa.Text(), server_default="", nullable=False),
        sa.Column("notes", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "summaries",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_contacts")),
        sa.UniqueConstraint("contact_id", name=op.f("uq_chatbot_contacts_contact_id")),
    )
    op.create_table(
        "chatbot_messages",
        sa.Column("conversation_id", sa.Integer(), nullable=False),
        sa.Column("chatwoot_message_id", sa.Integer(), nullable=True),
        sa.Column("direction", sa.String(length=10), nullable=False),
        sa.Column("sender_type", sa.String(length=12), server_default="", nullable=False),
        sa.Column("private", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("content", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_messages")),
        sa.UniqueConstraint(
            "chatwoot_message_id", name=op.f("uq_chatbot_messages_chatwoot_message_id")
        ),
    )
    op.create_index(
        "ix_chatbot_messages_conversation_id_created_at",
        "chatbot_messages",
        ["conversation_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "chatbot_usage",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("provider", sa.String(length=10), nullable=False),
        sa.Column("model", sa.String(length=80), nullable=False),
        sa.Column("purpose", sa.String(length=20), nullable=False),
        sa.Column("input_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "cost_usd", sa.Numeric(precision=12, scale=6), server_default="0", nullable=False
        ),
        sa.Column("conversation_id", sa.Integer(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_usage")),
    )
    op.create_index("ix_chatbot_usage_created_at", "chatbot_usage", ["created_at"], unique=False)
    op.create_table(
        "chatbot_webhook_events",
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("event", sa.String(length=64), server_default="", nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=True),
        sa.Column("outcome", sa.String(length=12), nullable=False),
        sa.Column("reason", sa.String(length=64), server_default="", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_webhook_events")),
    )
    op.create_index(
        "ix_chatbot_webhook_events_received_at",
        "chatbot_webhook_events",
        ["received_at"],
        unique=False,
    )
    op.create_table(
        "chatbot_conversations",
        sa.Column("conversation_id", sa.Integer(), nullable=False),
        sa.Column("contact_id", sa.Integer(), nullable=True),
        sa.Column("inbox_id", sa.Integer(), nullable=True),
        sa.Column("branch_id", sa.Uuid(), nullable=True),
        sa.Column("bot_state", sa.String(length=10), server_default="active", nullable=False),
        sa.Column("bot_turns", sa.Integer(), server_default="0", nullable=False),
        sa.Column("handoff_reason", sa.String(length=300), nullable=True),
        sa.Column("handoff_category", sa.String(length=20), nullable=True),
        sa.Column("handoff_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=10), nullable=True),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("summarized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "bot_state IN ('active', 'handed_off')", name=op.f("ck_chatbot_conversations_bot_state")
        ),
        sa.ForeignKeyConstraint(
            ["branch_id"], ["branches.id"], name=op.f("fk_chatbot_conversations_branch_id_branches")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_conversations")),
        sa.UniqueConstraint(
            "conversation_id", name=op.f("uq_chatbot_conversations_conversation_id")
        ),
    )
    op.create_index(
        "ix_chatbot_conversations_contact_id", "chatbot_conversations", ["contact_id"], unique=False
    )
    op.create_table(
        "chatbot_turns",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("conversation_id", sa.Integer(), nullable=True),
        sa.Column("branch_id", sa.Uuid(), nullable=True),
        sa.Column("message_id", sa.Integer(), nullable=True),
        sa.Column("question", sa.Text(), server_default="", nullable=False),
        sa.Column("reply", sa.Text(), server_default="", nullable=False),
        sa.Column("confidence", sa.Numeric(precision=3, scale=2), nullable=True),
        sa.Column(
            "passages", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column(
            "tool_calls",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("handoff", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("handoff_reason", sa.String(length=300), nullable=True),
        sa.Column("handoff_category", sa.String(length=20), nullable=True),
        sa.Column("unanswered", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column(
            "cost_usd", sa.Numeric(precision=12, scale=6), server_default="0", nullable=False
        ),
        sa.Column("model", sa.String(length=80), server_default="", nullable=False),
        sa.Column("dry_run", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["branch_id"], ["branches.id"], name=op.f("fk_chatbot_turns_branch_id_branches")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_turns")),
    )
    op.create_index(
        "ix_chatbot_turns_conversation_id", "chatbot_turns", ["conversation_id"], unique=False
    )
    op.create_index("ix_chatbot_turns_created_at", "chatbot_turns", ["created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_chatbot_turns_created_at", table_name="chatbot_turns")
    op.drop_index("ix_chatbot_turns_conversation_id", table_name="chatbot_turns")
    op.drop_table("chatbot_turns")
    op.drop_index("ix_chatbot_conversations_contact_id", table_name="chatbot_conversations")
    op.drop_table("chatbot_conversations")
    op.drop_index("ix_chatbot_webhook_events_received_at", table_name="chatbot_webhook_events")
    op.drop_table("chatbot_webhook_events")
    op.drop_index("ix_chatbot_usage_created_at", table_name="chatbot_usage")
    op.drop_table("chatbot_usage")
    op.drop_index("ix_chatbot_messages_conversation_id_created_at", table_name="chatbot_messages")
    op.drop_table("chatbot_messages")
    op.drop_table("chatbot_contacts")
