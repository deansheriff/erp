"""The AI workforce, stage 18c (ADR 0041): files attached to a task, and how long they're
kept after the task ends (30 days, to confirm).

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-11 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def seed_defaults(conn: sa.Connection) -> None:
    """How long attached files stay (to confirm). Tests call this after a reset."""
    conn.execute(sa.text("UPDATE agent_settings SET file_days = 30 WHERE id = 1"))


def upgrade() -> None:
    op.add_column(
        "agent_settings",
        sa.Column("file_days", sa.Integer(), server_default="30", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_agent_settings_file_days"), "agent_settings", "file_days BETWEEN 1 AND 365"
    )
    op.add_column(
        "agent_tasks",
        sa.Column(
            "attachments",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("agent_tasks", "attachments")
    op.drop_constraint(op.f("ck_agent_settings_file_days"), "agent_settings", type_="check")
    op.drop_column("agent_settings", "file_days")
