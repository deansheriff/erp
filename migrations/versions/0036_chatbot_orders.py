"""The restaurant chat bot, stage 16c (ADR 0038): what was attached to each message (the
customer's transfer receipt), a count of the orders placed in each conversation (for the
order's own id), and the messages that tell customers when a cashier accepts or rejects
their order.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-09 08:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chatbot_notices",
        sa.Column("conversation_id", sa.Integer(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=8), server_default="pending", nullable=False),
        sa.Column("attempts", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'sent', 'failed')", name=op.f("ck_chatbot_notices_status")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chatbot_notices")),
    )
    op.create_index("ix_chatbot_notices_status", "chatbot_notices", ["status"], unique=False)
    op.add_column(
        "chatbot_conversations",
        sa.Column("orders_placed", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "chatbot_messages",
        sa.Column(
            "attachments",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("chatbot_messages", "attachments")
    op.drop_column("chatbot_conversations", "orders_placed")
    op.drop_index("ix_chatbot_notices_status", table_name="chatbot_notices")
    op.drop_table("chatbot_notices")
