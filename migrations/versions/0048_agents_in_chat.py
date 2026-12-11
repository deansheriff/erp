"""Agents in Chat (ADR 0041, 18d): a card under a chat message (an agent's drafts or
result, with a link to the task), and the messages a person sent in chat while the agent
was still working, kept for when it next replies.

Revision ID: 0048
Revises: 0047
Create Date: 2026-12-11 21:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0048"
down_revision: str | None = "0047"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "chat_messages",
        sa.Column("card", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "agent_tasks",
        sa.Column(
            "pending_messages",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("agent_tasks", "pending_messages")
    op.drop_column("chat_messages", "card")
