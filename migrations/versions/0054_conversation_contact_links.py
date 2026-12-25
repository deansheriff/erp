"""Customer conversations, stage 19d (ADR 0042): the ERP customer a person linked a
Chatwoot contact to, or that they removed the link.

Revision ID: 0054
Revises: 0053
Create Date: 2026-12-25 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0054"
down_revision: str | None = "0053"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "conversation_contact_links"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("contact_id", sa.Integer(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("set_by", sa.Uuid(), nullable=True),
        sa.Column(
            "set_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name=op.f(f"fk_{TABLE}_customer_id_customers")
        ),
        sa.ForeignKeyConstraint(
            ["set_by"], ["users.id"], name=op.f(f"fk_{TABLE}_set_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
        sa.UniqueConstraint("contact_id", name=op.f(f"uq_{TABLE}_contact_id")),
    )
    op.create_index(op.f(f"ix_{TABLE}_customer_id"), TABLE, ["customer_id"])


def downgrade() -> None:
    op.drop_table(TABLE)
