"""Point of sale, stage 15f (ADR 0037): delivery zones, delivery and platform sales, the
restaurant bot's orders and its API permissions, the Online payment tender, and the
bot's service account on the settings row.

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-05 21:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version
from sqlalchemy.dialects import postgresql

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG = "organization"
MONEY = sa.Numeric(precision=16, scale=2)
PERMISSIONS = [("pos.api.read", False), ("pos.api.order", False)]
ROLES = [
    (
        "restaurant_bot",
        "Restaurant Bot",
        "The restaurant chat bot's service account: reads menus and sends orders.",
    )
]
TEMPLATE_GRANTS = {
    "organization_administrator": {key: ORG for key, _ in PERMISSIONS},
    "restaurant_bot": {key: ORG for key, _ in PERMISSIONS},
}


def seed_defaults(conn: sa.Connection) -> None:
    """The Online payment tender (paid through the bot, to 1350). Tests call this to
    restore it after a reset."""
    conn.execute(
        sa.text(
            "INSERT INTO pos_tenders (id, name, kind, account_id, allowed_offline, position) "
            "VALUES (gen_random_uuid(), 'Online payment', 'online', "
            "(SELECT id FROM finance_accounts WHERE code = '1350'), false, 3) "
            "ON CONFLICT (name) DO NOTHING"
        )
    )


def _seed() -> None:
    conn = op.get_bind()
    for key, name, description in ROLES:
        conn.execute(
            sa.text(
                "INSERT INTO roles (id, name, description, template_key, requires_mfa, protected, "
                "grants_all) VALUES (gen_random_uuid(), :n, :d, :k, false, false, false) "
                "ON CONFLICT DO NOTHING"
            ),
            {"k": key, "n": name, "d": description},
        )
    add_permissions(PERMISSIONS)
    for template_key, grants in TEMPLATE_GRANTS.items():
        for key, scope in grants.items():
            conn.execute(
                sa.text(
                    "INSERT INTO role_grants (role_id, permission_key, scope) "
                    "SELECT id, :k, :s FROM roles WHERE template_key = :t ON CONFLICT DO NOTHING"
                ),
                {"k": key, "s": scope, "t": template_key},
            )
    bump_authz_version()
    conn.execute(
        sa.text(
            "INSERT INTO number_sequences (key, prefix, padding, next_value) "
            "VALUES ('pos_bot_order', 'BOT-', 5, 1)"
        )
    )
    seed_defaults(conn)


def _unseed() -> None:
    keys = [k for k, _ in PERMISSIONS]
    roles = [k for k, _, _ in ROLES]
    op.execute(
        sa.text("DELETE FROM delegations WHERE permission_key = ANY(:keys)").bindparams(keys=keys)
    )
    op.execute(sa.text("DELETE FROM permissions WHERE key = ANY(:keys)").bindparams(keys=keys))
    op.execute(
        sa.text(
            "DELETE FROM role_assignments WHERE role_id IN "
            "(SELECT id FROM roles WHERE template_key = ANY(:keys))"
        ).bindparams(keys=roles)
    )
    op.execute(sa.text("DELETE FROM roles WHERE template_key = ANY(:keys)").bindparams(keys=roles))
    op.execute("DELETE FROM number_sequences WHERE key = 'pos_bot_order'")
    bump_authz_version()


def upgrade() -> None:
    op.create_table(
        "pos_delivery_zones",
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("areas", sa.Text(), server_default="", nullable=False),
        sa.Column("fee", MONEY, nullable=False),
        sa.Column("minimum", MONEY, server_default="0", nullable=False),
        sa.Column("position", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("fee >= 0 AND minimum >= 0", name=op.f("ck_pos_delivery_zones_amounts")),
        sa.ForeignKeyConstraint(
            ["branch_id"], ["branches.id"], name=op.f("fk_pos_delivery_zones_branch_id_branches")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pos_delivery_zones")),
        sa.UniqueConstraint("branch_id", "name", name=op.f("uq_pos_delivery_zones_branch_id_name")),
    )
    op.create_index(
        op.f("ix_pos_delivery_zones_branch_id"),
        "pos_delivery_zones",
        ["branch_id"],
        unique=False,
    )
    for column in (
        sa.Column("delivery_fee", MONEY, server_default="0", nullable=False),
        sa.Column("delivery_fee_vat", MONEY, server_default="0", nullable=False),
        sa.Column("zone_id", sa.Uuid(), nullable=True),
        sa.Column("delivery_address", sa.String(length=300), nullable=True),
        sa.Column("contact_name", sa.String(length=120), nullable=True),
        sa.Column("contact_phone", sa.String(length=30), nullable=True),
        sa.Column("platform_ref", sa.String(length=60), nullable=True),
    ):
        op.add_column("pos_sales", column)
    op.create_foreign_key(
        op.f("fk_pos_sales_zone_id_pos_delivery_zones"),
        "pos_sales",
        "pos_delivery_zones",
        ["zone_id"],
        ["id"],
    )
    op.add_column(
        "pos_refunds", sa.Column("delivery_fee", MONEY, server_default="0", nullable=False)
    )
    op.add_column(
        "pos_refunds", sa.Column("delivery_fee_vat", MONEY, server_default="0", nullable=False)
    )
    op.add_column("pos_orders", sa.Column("phone", sa.String(length=30), nullable=True))
    op.add_column("pos_settings", sa.Column("bot_user_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_pos_settings_bot_user_id_users"), "pos_settings", "users", ["bot_user_id"], ["id"]
    )
    op.create_table(
        "pos_bot_orders",
        sa.Column("number", sa.String(length=20), nullable=False),
        sa.Column("client_ref", sa.String(length=80), nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("order_type", sa.String(length=10), nullable=False),
        sa.Column("zone_id", sa.Uuid(), nullable=True),
        sa.Column("address", sa.String(length=300), nullable=True),
        sa.Column("customer_name", sa.String(length=120), nullable=False),
        sa.Column("phone", sa.String(length=30), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("lines", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payment", sa.String(length=10), nullable=False),
        sa.Column("payment_ref", sa.String(length=80), nullable=True),
        sa.Column("total", MONEY, nullable=False),
        sa.Column("status", sa.String(length=10), server_default="incoming", nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("sent_by", sa.Uuid(), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reject_reason", sa.String(length=300), nullable=True),
        sa.Column("order_id", sa.Uuid(), nullable=True),
        sa.Column("sale_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('incoming', 'accepted', 'rejected')",
            name=op.f("ck_pos_bot_orders_status"),
        ),
        sa.CheckConstraint(
            "payment IN ('collection', 'transfer', 'online')",
            name=op.f("ck_pos_bot_orders_payment"),
        ),
        sa.CheckConstraint(
            "order_type IN ('takeaway', 'delivery')", name=op.f("ck_pos_bot_orders_order_type")
        ),
        sa.ForeignKeyConstraint(
            ["branch_id"], ["branches.id"], name=op.f("fk_pos_bot_orders_branch_id_branches")
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name=op.f("fk_pos_bot_orders_customer_id_customers")
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_pos_bot_orders_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["order_id"], ["pos_orders.id"], name=op.f("fk_pos_bot_orders_order_id_pos_orders")
        ),
        sa.ForeignKeyConstraint(
            ["sale_id"], ["pos_sales.id"], name=op.f("fk_pos_bot_orders_sale_id_pos_sales")
        ),
        sa.ForeignKeyConstraint(
            ["sent_by"], ["users.id"], name=op.f("fk_pos_bot_orders_sent_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["zone_id"],
            ["pos_delivery_zones.id"],
            name=op.f("fk_pos_bot_orders_zone_id_pos_delivery_zones"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pos_bot_orders")),
        sa.UniqueConstraint("client_ref", name=op.f("uq_pos_bot_orders_client_ref")),
        sa.UniqueConstraint("number", name=op.f("uq_pos_bot_orders_number")),
    )
    op.create_index(
        op.f("ix_pos_bot_orders_branch_id"), "pos_bot_orders", ["branch_id"], unique=False
    )
    _seed()


def downgrade() -> None:
    op.drop_index(op.f("ix_pos_bot_orders_branch_id"), table_name="pos_bot_orders")
    op.drop_table("pos_bot_orders")
    op.drop_constraint(
        op.f("fk_pos_settings_bot_user_id_users"), "pos_settings", type_="foreignkey"
    )
    op.drop_column("pos_settings", "bot_user_id")
    op.drop_column("pos_orders", "phone")
    op.drop_column("pos_refunds", "delivery_fee_vat")
    op.drop_column("pos_refunds", "delivery_fee")
    op.drop_constraint(
        op.f("fk_pos_sales_zone_id_pos_delivery_zones"), "pos_sales", type_="foreignkey"
    )
    for column in (
        "platform_ref",
        "contact_phone",
        "contact_name",
        "delivery_address",
        "zone_id",
        "delivery_fee_vat",
        "delivery_fee",
    ):
        op.drop_column("pos_sales", column)
    op.drop_index(op.f("ix_pos_delivery_zones_branch_id"), table_name="pos_delivery_zones")
    op.drop_table("pos_delivery_zones")
    op.execute(
        "DELETE FROM pos_tenders WHERE kind = 'online' AND name = 'Online payment' "
        "AND id NOT IN (SELECT tender_id FROM pos_payments) "
        "AND id NOT IN (SELECT tender_id FROM pos_refund_payments)"
    )
    _unseed()
