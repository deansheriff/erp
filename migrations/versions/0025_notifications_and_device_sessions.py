"""The inbox and phone notifications (Phase 14a, ADR 0036): notifications, quiet-hour
preferences, and device sessions for the phone app (kind, device name, push token).

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-01 16:12:36.137851
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "notification_preferences",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("quiet_enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("quiet_start", sa.Time(), nullable=True),
        sa.Column("quiet_end", sa.Time(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_notification_preferences_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_notification_preferences")),
    )
    op.create_table(
        "notifications",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("context", sa.String(length=200), nullable=True),
        sa.Column("link", sa.String(length=300), nullable=True),
        sa.Column("entity_type", sa.String(length=40), nullable=True),
        sa.Column("entity_id", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("push_state", sa.String(length=8), server_default="pending", nullable=False),
        sa.Column("pushed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('message', 'approval', 'decision', 'announcement', 'reminder')",
            name=op.f("ck_notifications_kind"),
        ),
        sa.CheckConstraint(
            "push_state IN ('pending', 'sent', 'held', 'none', 'failed')",
            name=op.f("ck_notifications_push_state"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_notifications_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
    )
    op.create_index("ix_notifications_push_pending", "notifications", ["push_state"], unique=False)
    op.create_index(
        "ix_notifications_user_created", "notifications", ["user_id", "created_at"], unique=False
    )
    op.add_column(
        "security_settings",
        sa.Column("device_session_days", sa.SmallInteger(), server_default="365", nullable=False),
    )
    op.add_column(
        "user_sessions",
        sa.Column("kind", sa.String(length=8), server_default="browser", nullable=False),
    )
    op.add_column("user_sessions", sa.Column("device_name", sa.String(length=100), nullable=True))
    op.add_column("user_sessions", sa.Column("push_token", sa.String(length=200), nullable=True))
    op.create_check_constraint(
        op.f("ck_user_sessions_kind"), "user_sessions", "kind IN ('browser', 'device')"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_user_sessions_kind"), "user_sessions", type_="check")
    op.drop_column("user_sessions", "push_token")
    op.drop_column("user_sessions", "device_name")
    op.drop_column("user_sessions", "kind")
    op.drop_column("security_settings", "device_session_days")
    op.drop_index("ix_notifications_user_created", table_name="notifications")
    op.drop_index("ix_notifications_push_pending", table_name="notifications")
    op.drop_table("notifications")
    op.drop_table("notification_preferences")
