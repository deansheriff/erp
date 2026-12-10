"""The AI workforce, stage 18b (ADR 0041): changes agents draft for the person to confirm,
how long an unconfirmed draft lasts (14 days, to confirm), and tasks waiting on drafts.

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-11 09:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def seed_defaults(conn: sa.Connection) -> None:
    """The draft lifetime (to confirm). Tests call this after a reset."""
    conn.execute(sa.text("UPDATE agent_settings SET draft_days = 14 WHERE id = 1"))


def upgrade() -> None:
    op.add_column(
        "agent_settings",
        sa.Column("draft_days", sa.Integer(), server_default="14", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_agent_settings_draft_days"), "agent_settings", "draft_days BETWEEN 1 AND 90"
    )
    op.drop_constraint(op.f("ck_agent_tasks_waiting_for"), "agent_tasks", type_="check")
    op.create_check_constraint(
        op.f("ck_agent_tasks_waiting_for"),
        "agent_tasks",
        "waiting_for IS NULL OR waiting_for IN ('question', 'steps', 'drafts')",
    )
    op.create_table(
        "agent_drafts",
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("proposed", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("values", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=10), server_default="pending", nullable=False),
        sa.Column("error", sa.String(length=300), nullable=True),
        sa.Column("result_id", sa.String(length=64), nullable=True),
        sa.Column("link", sa.String(length=300), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'discarded', 'expired')",
            name=op.f("ck_agent_drafts_status"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["agent_tasks.id"],
            name=op.f("fk_agent_drafts_task_id_agent_tasks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_drafts")),
    )
    for column in ("task_id", "status"):
        op.create_index(op.f(f"ix_agent_drafts_{column}"), "agent_drafts", [column], unique=False)


def downgrade() -> None:
    for column in ("task_id", "status"):
        op.drop_index(op.f(f"ix_agent_drafts_{column}"), table_name="agent_drafts")
    op.drop_table("agent_drafts")
    op.drop_constraint(op.f("ck_agent_tasks_waiting_for"), "agent_tasks", type_="check")
    op.execute("UPDATE agent_tasks SET waiting_for = NULL WHERE waiting_for = 'drafts'")
    op.create_check_constraint(
        op.f("ck_agent_tasks_waiting_for"),
        "agent_tasks",
        "waiting_for IS NULL OR waiting_for IN ('question', 'steps')",
    )
    op.drop_constraint(op.f("ck_agent_settings_draft_days"), "agent_settings", type_="check")
    op.drop_column("agent_settings", "draft_days")
