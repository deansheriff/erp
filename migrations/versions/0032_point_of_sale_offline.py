"""Point of sale, stage 15e (ADR 0037): offline selling. Sales the till kept offline carry
its reference and clock; late ones wait in pos_offline_sales for a POS Manager; today's
price is kept on a line the till charged differently; the late limit is a setting.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-05 18:40:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(precision=16, scale=2)


def upgrade() -> None:
    op.add_column(
        "pos_settings",
        sa.Column("offline_limit_hours", sa.SmallInteger(), server_default="24", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_pos_settings_offline_limit"),
        "pos_settings",
        "offline_limit_hours BETWEEN 1 AND 72",
    )
    op.add_column(
        "pos_sales", sa.Column("offline", sa.Boolean(), server_default="false", nullable=False)
    )
    op.add_column("pos_sales", sa.Column("till_ref", sa.String(length=30), nullable=True))
    op.add_column("pos_sales", sa.Column("received_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "pos_sales", sa.Column("late", sa.Boolean(), server_default="false", nullable=False)
    )
    op.add_column("pos_sale_lines", sa.Column("price_now", MONEY, nullable=True))
    op.create_table(
        "pos_offline_sales",
        sa.Column("client_ref", sa.Uuid(), nullable=False),
        sa.Column("till_ref", sa.String(length=30), nullable=False),
        sa.Column("register_id", sa.Uuid(), nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("shift_id", sa.Uuid(), nullable=False),
        sa.Column("cashier_id", sa.Uuid(), nullable=False),
        sa.Column("sold_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("total", MONEY, nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("why", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=10), server_default="waiting", nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("sale_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('waiting', 'accepted', 'rejected')",
            name=op.f("ck_pos_offline_sales_status"),
        ),
        sa.ForeignKeyConstraint(
            ["branch_id"], ["branches.id"], name=op.f("fk_pos_offline_sales_branch_id_branches")
        ),
        sa.ForeignKeyConstraint(
            ["cashier_id"], ["users.id"], name=op.f("fk_pos_offline_sales_cashier_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_pos_offline_sales_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["register_id"],
            ["pos_registers.id"],
            name=op.f("fk_pos_offline_sales_register_id_pos_registers"),
        ),
        sa.ForeignKeyConstraint(
            ["sale_id"], ["pos_sales.id"], name=op.f("fk_pos_offline_sales_sale_id_pos_sales")
        ),
        sa.ForeignKeyConstraint(
            ["shift_id"],
            ["pos_shifts.id"],
            name=op.f("fk_pos_offline_sales_shift_id_pos_shifts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pos_offline_sales")),
        sa.UniqueConstraint("client_ref", name=op.f("uq_pos_offline_sales_client_ref")),
    )
    op.create_index(
        op.f("ix_pos_offline_sales_branch_id"), "pos_offline_sales", ["branch_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_pos_offline_sales_branch_id"), table_name="pos_offline_sales")
    op.drop_table("pos_offline_sales")
    op.drop_column("pos_sale_lines", "price_now")
    for column in ("late", "received_at", "till_ref", "offline"):
        op.drop_column("pos_sales", column)
    op.drop_constraint(op.f("ck_pos_settings_offline_limit"), "pos_settings", type_="check")
    op.drop_column("pos_settings", "offline_limit_hours")
