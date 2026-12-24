"""Customer conversations, stage 19c (ADR 0042): each WhatsApp inbox's approved templates,
as Chatwoot lists them, and which ones staff may send.

Revision ID: 0053
Revises: 0052
Create Date: 2026-12-23 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0053"
down_revision: str | None = "0052"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "conversation_templates",
        sa.Column("conversation_inbox_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=512), nullable=False),
        sa.Column("language", sa.String(length=20), nullable=False),
        sa.Column("category", sa.String(length=30), nullable=False),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("header", sa.Text(), server_default="", nullable=False),
        sa.Column("body", sa.Text(), server_default="", nullable=False),
        sa.Column("footer", sa.Text(), server_default="", nullable=False),
        sa.Column("buttons", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column("blanks", postgresql.JSONB(), server_default="[]", nullable=False),
        sa.Column("problem", sa.String(length=200), nullable=True),
        sa.Column("approved", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("allowed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", TZ, server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "source IN ('meta', 'twilio')", name=op.f("ck_conversation_templates_source")
        ),
        sa.ForeignKeyConstraint(
            ["conversation_inbox_id"],
            ["conversation_inboxes.id"],
            name=op.f("fk_conversation_templates_conversation_inbox_id_conversation_inboxes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_conversation_templates")),
        sa.UniqueConstraint(
            "conversation_inbox_id",
            "name",
            "language",
            name=op.f("uq_conversation_templates_conversation_inbox_id_name_language"),
        ),
    )


def downgrade() -> None:
    op.drop_table("conversation_templates")
