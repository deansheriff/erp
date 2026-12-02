"""Offline clock-in and the clock-in reminder (Phase 14c, ADR 0036): attendance settings
(one row), the "offline" record source, offline clock-outs, the offline events received
and the reminders sent.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-02 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "attendance_settings",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("offline_clock_in", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("offline_limit_hours", sa.SmallInteger(), server_default="24", nullable=False),
        sa.Column("reminder_minutes", sa.SmallInteger(), nullable=True),
        sa.CheckConstraint("id = 1", name=op.f("ck_attendance_settings_one_row")),
        sa.CheckConstraint(
            "offline_limit_hours BETWEEN 1 AND 72",
            name=op.f("ck_attendance_settings_offline_limit"),
        ),
        sa.CheckConstraint(
            "reminder_minutes IS NULL OR reminder_minutes BETWEEN 1 AND 120",
            name=op.f("ck_attendance_settings_reminder"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attendance_settings")),
    )
    # Offline clock-in off with a 24-hour limit; reminders 15 minutes ahead (confirm).
    op.execute(
        "INSERT INTO attendance_settings (id, offline_clock_in, offline_limit_hours, "
        "reminder_minutes) VALUES (1, false, 24, 15)"
    )
    op.create_table(
        "attendance_reminders",
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column(
            "sent_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_attendance_reminders_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("employee_id", "work_date", name=op.f("pk_attendance_reminders")),
    )
    op.create_table(
        "attendance_offline_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(length=3), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "action IN ('in', 'out')", name=op.f("ck_attendance_offline_events_action")
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_attendance_offline_events_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["attendance_records.id"],
            name=op.f("fk_attendance_offline_events_record_id_attendance_records"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attendance_offline_events")),
    )
    op.add_column(
        "attendance_records",
        sa.Column("out_offline", sa.Boolean(), server_default="false", nullable=False),
    )
    op.drop_constraint(op.f("ck_attendance_records_source"), "attendance_records", type_="check")
    op.create_check_constraint(
        op.f("ck_attendance_records_source"),
        "attendance_records",
        "source IN ('clock', 'correction', 'offline')",
    )


def downgrade() -> None:
    op.execute("UPDATE attendance_records SET source = 'clock' WHERE source = 'offline'")
    op.drop_constraint(op.f("ck_attendance_records_source"), "attendance_records", type_="check")
    op.create_check_constraint(
        op.f("ck_attendance_records_source"),
        "attendance_records",
        "source IN ('clock', 'correction')",
    )
    op.drop_column("attendance_records", "out_offline")
    op.drop_table("attendance_offline_events")
    op.drop_table("attendance_reminders")
    op.drop_table("attendance_settings")
