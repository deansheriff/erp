"""The restaurant chat bot, stage 16d (ADR 0038): each person's own Chatwoot token
(encrypted), the one-time codes that link the panel inside Chatwoot to a person, and the
panel's sessions (bearer tokens, kept as hashes).

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-09 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chatbot_agent_tokens",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_encrypted", sa.Text(), nullable=False),
        sa.Column("token_hint", sa.String(length=8), nullable=False),
        sa.Column("chatwoot_user_id", sa.Integer(), nullable=True),
        sa.Column("chatwoot_name", sa.String(length=255), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_chatbot_agent_tokens_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_agent_tokens")),
        sa.UniqueConstraint("user_id", name=op.f("uq_chatbot_agent_tokens_user_id")),
    )
    op.create_table(
        "chatbot_panel_links",
        sa.Column("nonce_hash", sa.String(length=64), nullable=False),
        sa.Column("code", sa.String(length=9), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_chatbot_panel_links_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_panel_links")),
        sa.UniqueConstraint("code", name=op.f("uq_chatbot_panel_links_code")),
        sa.UniqueConstraint("nonce_hash", name=op.f("uq_chatbot_panel_links_nonce_hash")),
    )
    op.create_table(
        "chatbot_panel_sessions",
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("csrf_token", sa.String(length=64), nullable=False),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_chatbot_panel_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_panel_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_chatbot_panel_sessions_token_hash")),
    )
    op.create_index(
        "ix_chatbot_panel_sessions_user_id", "chatbot_panel_sessions", ["user_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_chatbot_panel_sessions_user_id", table_name="chatbot_panel_sessions")
    op.drop_table("chatbot_panel_sessions")
    op.drop_table("chatbot_panel_links")
    op.drop_table("chatbot_agent_tokens")
