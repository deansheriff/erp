"""Checks, stage 20a (ADR 0043): the settings (off, with starting figures to confirm),
the warnings found and the records each is about, the two permissions (Finance Managers
and Organisation Administrators), and Explain as an assistant feature.

Revision ID: 0055
Revises: 0054
Create Date: 2026-12-25 19:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version
from sqlalchemy.dialects import postgresql

revision: str = "0055"
down_revision: str | None = "0054"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERMISSIONS = [("checks.money.review", False), ("checks.settings.manage", True)]
ROLES = {"finance_manager": "organization", "organization_administrator": "organization"}
FEATURE_CHECK = "ck_assistant_requests_feature"


def seed_defaults(conn: sa.Connection) -> None:
    """The settings row, off (figures to confirm). Tests call this after a reset."""
    conn.execute(sa.text("INSERT INTO check_settings (id) VALUES (1) ON CONFLICT DO NOTHING"))


def _switch(name: str, default: str = "true") -> sa.Column[bool]:
    return sa.Column(name, sa.Boolean(), server_default=default, nullable=False)


def _jsonb(name: str) -> sa.Column[list[str]]:
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "check_settings",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        _switch("enabled", "false"),
        sa.Column("since", sa.DateTime(timezone=True), nullable=True),
        _switch("bill_on"),
        sa.Column("bill_days", sa.SmallInteger(), server_default="30", nullable=False),
        _switch("bank_on"),
        sa.Column("bank_days", sa.SmallInteger(), server_default="14", nullable=False),
        _switch("round_on"),
        sa.Column("round_from", sa.Numeric(14, 2), server_default="20000", nullable=False),
        sa.Column("round_step", sa.Numeric(14, 2), server_default="5000", nullable=False),
        _switch("repeat_on"),
        _switch("hours_on"),
        sa.Column("hours_from", sa.Time(), server_default="22:00", nullable=False),
        sa.Column("hours_to", sa.Time(), server_default="06:00", nullable=False),
        sa.Column("message_at", sa.Time(), server_default="08:00", nullable=False),
        sa.Column("message_on", sa.Date(), nullable=True),
        sa.CheckConstraint("id = 1", name=op.f("ck_check_settings_one_row")),
        sa.CheckConstraint("bill_days BETWEEN 1 AND 365", name=op.f("ck_check_settings_bill_days")),
        sa.CheckConstraint("bank_days BETWEEN 1 AND 365", name=op.f("ck_check_settings_bank_days")),
        sa.CheckConstraint(
            "round_from > 0 AND round_step > 0", name=op.f("ck_check_settings_round")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_check_settings")),
    )
    op.create_table(
        "check_warnings",
        sa.Column("key", sa.String(80), nullable=False),
        sa.Column("signature", sa.String(64), nullable=False),
        sa.Column("check", sa.String(10), nullable=False),
        sa.Column("severity", sa.String(6), nullable=False),
        sa.Column("status", sa.String(8), server_default="open", nullable=False),
        sa.Column("subject", sa.String(200), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=True),
        _jsonb("facts"),
        _jsonb("brief"),
        _jsonb("involved"),
        sa.Column("record_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "found_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("told_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("explained_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "severity IN ('high', 'normal')", name=op.f("ck_check_warnings_severity")
        ),
        sa.CheckConstraint(
            "status IN ('open', 'fine', 'problem', 'gone')", name=op.f("ck_check_warnings_status")
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_check_warnings_decided_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_check_warnings")),
        sa.UniqueConstraint("key", name=op.f("uq_check_warnings_key")),
    )
    op.create_index("ix_check_warnings_status_found_at", "check_warnings", ["status", "found_at"])
    op.create_table(
        "check_warning_records",
        sa.Column("warning_id", sa.Uuid(), nullable=False),
        sa.Column("entity_type", sa.String(12), nullable=False),
        sa.Column("entity_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(300), nullable=False),
        sa.Column("position", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["warning_id"],
            ["check_warnings.id"],
            name=op.f("fk_check_warning_records_warning_id_check_warnings"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_check_warning_records")),
    )
    op.create_index(
        op.f("ix_check_warning_records_warning_id"), "check_warning_records", ["warning_id"]
    )
    op.create_index(
        "ix_check_warning_records_entity", "check_warning_records", ["entity_type", "entity_id"]
    )
    op.drop_constraint(op.f(FEATURE_CHECK), "assistant_requests")
    op.create_check_constraint(
        op.f(FEATURE_CHECK),
        "assistant_requests",
        "feature IN ('policy', 'hiring', 'evidence', 'ticket', 'check')",
    )
    add_permissions(PERMISSIONS, grant_to_templates=ROLES)
    seed_defaults(op.get_bind())


def downgrade() -> None:
    op.execute("DELETE FROM assistant_requests WHERE feature = 'check'")
    op.drop_constraint(op.f(FEATURE_CHECK), "assistant_requests")
    op.create_check_constraint(
        op.f(FEATURE_CHECK),
        "assistant_requests",
        "feature IN ('policy', 'hiring', 'evidence', 'ticket')",
    )
    op.drop_table("check_warning_records")
    op.drop_table("check_warnings")
    op.drop_table("check_settings")
    keys = [k for k, _ in PERMISSIONS]
    op.execute(
        sa.text("DELETE FROM delegations WHERE permission_key = ANY(:keys)").bindparams(keys=keys)
    )
    op.execute(sa.text("DELETE FROM permissions WHERE key = ANY(:keys)").bindparams(keys=keys))
    bump_authz_version()
