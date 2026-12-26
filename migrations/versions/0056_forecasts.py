"""Forecasts, stage 20b (ADR 0043): their figures (to confirm), a switch for each of the six
new checks, customers' credit limits, who a project's warning is for, and the permissions.

Revision ID: 0056
Revises: 0055
Create Date: 2026-12-25 21:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version

revision: str = "0056"
down_revision: str | None = "0055"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG = "organization"
ADMIN = {"organization_administrator": ORG}
PERMISSIONS: list[tuple[str, bool, dict[str, str]]] = [
    ("checks.stock.review", False, {"inventory_manager": ORG}),
    (
        "forecasts.stock.read",
        False,
        {"inventory_manager": ORG, "procurement_officer": ORG, "auditor": ORG},
    ),
    ("forecasts.cash.read", True, {"finance_manager": ORG, "auditor": ORG}),
    ("finance.credit.manage", False, {"finance_manager": ORG}),
]
SWITCHES = ("stock_on", "cash_on", "late_on", "limit_on", "over_on", "finish_on")
NEW_CHECKS = ("stock", "cash", "late", "limit", "over", "finish")


def seed_defaults(conn: sa.Connection) -> None:
    """The figures (to confirm). Tests call this after a reset."""
    conn.execute(sa.text("INSERT INTO forecast_settings (id) VALUES (1) ON CONFLICT DO NOTHING"))


def _days(name: str, default: str) -> sa.Column[int]:
    return sa.Column(name, sa.SmallInteger(), server_default=default, nullable=False)


def upgrade() -> None:
    op.create_table(
        "forecast_settings",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        _days("use_days", "90"),
        _days("lead_days", "14"),
        _days("spare_days", "7"),
        _days("cover_days", "30"),
        sa.Column("floor", sa.Numeric(14, 2), nullable=True),
        _days("till_weeks", "8"),
        _days("skip_days", "90"),
        _days("remit_day", "10"),
        _days("later_by", "7"),
        sa.Column("limit_times", sa.Numeric(5, 2), server_default="1.5", nullable=False),
        _days("halve_after", "14"),
        _days("over_by", "10"),
        _days("finish_by", "7"),
        sa.CheckConstraint("id = 1", name=op.f("ck_forecast_settings_one_row")),
        sa.CheckConstraint(
            "use_days BETWEEN 14 AND 365 AND lead_days BETWEEN 1 AND 365 "
            "AND spare_days BETWEEN 0 AND 365 AND cover_days BETWEEN 1 AND 365",
            name=op.f("ck_forecast_settings_stock"),
        ),
        sa.CheckConstraint(
            "till_weeks BETWEEN 1 AND 52 AND skip_days BETWEEN 1 AND 365 "
            "AND remit_day BETWEEN 1 AND 28 AND (floor IS NULL OR floor >= 0)",
            name=op.f("ck_forecast_settings_cash"),
        ),
        sa.CheckConstraint(
            "later_by BETWEEN 1 AND 365 AND limit_times > 0 AND halve_after BETWEEN 1 AND 365",
            name=op.f("ck_forecast_settings_customers"),
        ),
        sa.CheckConstraint(
            "over_by BETWEEN 1 AND 500 AND finish_by BETWEEN 1 AND 365",
            name=op.f("ck_forecast_settings_projects"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forecast_settings")),
    )
    for name in SWITCHES:
        op.add_column(
            "check_settings",
            sa.Column(name, sa.Boolean(), server_default="true", nullable=False),
        )
    op.add_column("check_warnings", sa.Column("owner_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_check_warnings_owner_id_users"), "check_warnings", "users", ["owner_id"], ["id"]
    )
    op.add_column("customers", sa.Column("credit_limit", sa.Numeric(14, 2), nullable=True))
    op.create_check_constraint(
        op.f("ck_customers_credit_limit"), "customers", "credit_limit IS NULL OR credit_limit >= 0"
    )
    for key, sensitive, roles in PERMISSIONS:
        add_permissions([(key, sensitive)], grant_to_templates={**ADMIN, **roles})
    seed_defaults(op.get_bind())


def downgrade() -> None:
    op.execute(
        sa.text('DELETE FROM check_warnings WHERE "check" = ANY(:checks)').bindparams(
            checks=list(NEW_CHECKS)
        )
    )
    op.drop_constraint(op.f("ck_customers_credit_limit"), "customers")
    op.drop_column("customers", "credit_limit")
    op.drop_constraint(op.f("fk_check_warnings_owner_id_users"), "check_warnings")
    op.drop_column("check_warnings", "owner_id")
    for name in SWITCHES:
        op.drop_column("check_settings", name)
    op.drop_table("forecast_settings")
    keys = [key for key, _, _ in PERMISSIONS]
    op.execute(
        sa.text("DELETE FROM delegations WHERE permission_key = ANY(:keys)").bindparams(keys=keys)
    )
    op.execute(sa.text("DELETE FROM permissions WHERE key = ANY(:keys)").bindparams(keys=keys))
    bump_authz_version()
