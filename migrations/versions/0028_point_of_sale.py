"""Point of sale, stage 15a (ADR 0037): settings and the new accounts, branch POS
settings with opening hours and closed dates, tills, tenders, sections, products with
barcodes and branch prices, discount presets and supervisors' PINs.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-05 07:26:54.874655
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from migrations.helpers import add_permissions, bump_authz_version
from sqlalchemy.dialects import postgresql

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORG = "organization"
# Frozen copy of the stage 15a catalogue additions: (key, sensitive).
PERMISSIONS = [
    ("pos.catalogue.manage", False),
    ("pos.settings.manage", False),
    ("pos.till.supervise", False),
]
ROLES = [
    ("pos_manager", "POS Manager", "Point of sale: tills, tenders, products, prices and branches."),
    ("pos_supervisor", "POS Supervisor", "Approves at the till with a PIN."),
]
TEMPLATE_GRANTS = {
    "organization_administrator": {key: ORG for key, _ in PERMISSIONS},
    "pos_manager": {key: ORG for key, _ in PERMISSIONS},
    "pos_supervisor": {"pos.till.supervise": ORG},
}
SEQUENCES = [("pos_product", "PRD-")]
# New accounts, to confirm: (code, name, type, parent code, cash-flow class).
ACCOUNTS = [
    ("1030", "Cash at tills", "asset", "10", "cash"),
    ("1330", "Card settlements receivable", "asset", "11", "operating"),
    ("1340", "Due from delivery platforms", "asset", "11", "operating"),
    ("1350", "Online payments clearing", "asset", "11", "operating"),
    ("2230", "Consumption tax payable", "liability", "22", "operating"),
    ("4300", "Service charge income", "income", "4", None),
    ("4310", "Delivery fee income", "income", "4", None),
    ("6920", "Cash over and short", "expense", "62", None),
]
# Default tenders: (name, kind, account code or None for the branch's cash account).
TENDERS = [("Cash", "cash", None), ("Card", "card", "1330"), ("Bank transfer", "transfer", "1010")]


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
    for key, prefix in SEQUENCES:
        conn.execute(
            sa.text(
                "INSERT INTO number_sequences (key, prefix, padding, next_value) "
                "VALUES (:k, :p, 5, 1)"
            ),
            {"k": key, "p": prefix},
        )
    seed_defaults(conn)


def seed_defaults(conn: sa.Connection) -> None:
    """The new accounts, 1030 as a bank account (so till cash is banked with a transfer),
    the default tenders and the settings row. Tests call this to restore them after a
    reset."""
    for code, name, kind, parent, cash_flow in ACCOUNTS:
        conn.execute(
            sa.text(
                "INSERT INTO finance_accounts (id, code, name, type, parent_id, cash_flow) "
                "VALUES (gen_random_uuid(), :c, :n, :t, "
                "(SELECT id FROM finance_accounts WHERE code = :p), :f) "
                "ON CONFLICT (code) DO NOTHING"
            ),
            {"c": code, "n": name, "t": kind, "p": parent, "f": cash_flow},
        )
    conn.execute(
        sa.text(
            "INSERT INTO bank_accounts (id, account_id) "
            "SELECT gen_random_uuid(), id FROM finance_accounts WHERE code = '1030' "
            "ON CONFLICT DO NOTHING"
        )
    )
    for position, (name, kind, code) in enumerate(TENDERS):
        conn.execute(
            sa.text(
                "INSERT INTO pos_tenders (id, name, kind, account_id, allowed_offline, position) "
                "VALUES (gen_random_uuid(), :n, :k, "
                "(SELECT id FROM finance_accounts WHERE code = :c), true, :p) "
                "ON CONFLICT (name) DO NOTHING"
            ),
            {"n": name, "k": kind, "c": code, "p": position},
        )
    conn.execute(
        sa.text(
            "INSERT INTO pos_settings (id, service_charge_account_id, consumption_tax_account_id, "
            "delivery_fee_account_id, over_short_account_id) SELECT 1, "
            "(SELECT id FROM finance_accounts WHERE code = '4300'), "
            "(SELECT id FROM finance_accounts WHERE code = '2230'), "
            "(SELECT id FROM finance_accounts WHERE code = '4310'), "
            "(SELECT id FROM finance_accounts WHERE code = '6920') "
            "ON CONFLICT DO NOTHING"
        )
    )


def _unseed() -> None:
    keys = [k for k, _ in PERMISSIONS]
    op.execute(
        sa.text("DELETE FROM delegations WHERE permission_key = ANY(:keys)").bindparams(keys=keys)
    )
    op.execute(sa.text("DELETE FROM permissions WHERE key = ANY(:keys)").bindparams(keys=keys))
    roles = [k for k, _, _ in ROLES]
    op.execute(
        sa.text(
            "DELETE FROM role_assignments WHERE role_id IN "
            "(SELECT id FROM roles WHERE template_key = ANY(:keys))"
        ).bindparams(keys=roles)
    )
    op.execute(sa.text("DELETE FROM roles WHERE template_key = ANY(:keys)").bindparams(keys=roles))
    op.execute(
        sa.text("DELETE FROM number_sequences WHERE key = ANY(:keys)").bindparams(
            keys=[k for k, _ in SEQUENCES]
        )
    )
    op.execute(
        "DELETE FROM bank_accounts WHERE account_id = "
        "(SELECT id FROM finance_accounts WHERE code = '1030')"
    )
    op.execute(
        sa.text(
            "DELETE FROM finance_accounts WHERE code = ANY(:codes) AND NOT EXISTS "
            "(SELECT 1 FROM journal_lines WHERE journal_lines.account_id = finance_accounts.id)"
        ).bindparams(codes=[c for c, *_ in ACCOUNTS])
    )
    bump_authz_version()


def upgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table(
        "pos_discounts",
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("basis", sa.String(length=8), nullable=False),
        sa.Column("value", sa.Numeric(precision=16, scale=2), nullable=False),
        sa.Column("scope", sa.String(length=5), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("basis IN ('percent', 'amount')", name=op.f("ck_pos_discounts_basis")),
        sa.CheckConstraint("scope IN ('line', 'sale')", name=op.f("ck_pos_discounts_scope")),
        sa.CheckConstraint(
            "value > 0 AND (basis = 'amount' OR value <= 100)", name=op.f("ck_pos_discounts_value")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pos_discounts")),
        sa.UniqueConstraint("name", name=op.f("uq_pos_discounts_name")),
    )
    op.create_table(
        "pos_sections",
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("position", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pos_sections")),
        sa.UniqueConstraint("name", name=op.f("uq_pos_sections_name")),
    )
    op.create_table(
        "pos_branch_settings",
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("is_restaurant", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("cash_account_id", sa.Uuid(), nullable=False),
        sa.Column("service_charge_on", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "service_charge_pct",
            sa.Numeric(precision=5, scale=2),
            server_default="10",
            nullable=False,
        ),
        sa.Column(
            "service_charge_types",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default='["dine_in"]',
            nullable=False,
        ),
        sa.Column("consumption_tax_on", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "consumption_tax_pct",
            sa.Numeric(precision=5, scale=2),
            server_default="5",
            nullable=False,
        ),
        sa.Column(
            "consumption_tax_types",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default='["dine_in", "takeaway", "delivery"]',
            nullable=False,
        ),
        sa.CheckConstraint(
            "consumption_tax_pct BETWEEN 0 AND 100",
            name=op.f("ck_pos_branch_settings_consumption_tax"),
        ),
        sa.CheckConstraint(
            "service_charge_pct BETWEEN 0 AND 100",
            name=op.f("ck_pos_branch_settings_service_charge"),
        ),
        sa.ForeignKeyConstraint(
            ["branch_id"], ["branches.id"], name=op.f("fk_pos_branch_settings_branch_id_branches")
        ),
        sa.ForeignKeyConstraint(
            ["cash_account_id"],
            ["finance_accounts.id"],
            name=op.f("fk_pos_branch_settings_cash_account_id_finance_accounts"),
        ),
        sa.PrimaryKeyConstraint("branch_id", name=op.f("pk_pos_branch_settings")),
    )
    op.create_table(
        "pos_closed_dates",
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("reason", sa.String(length=120), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["branch_id"], ["branches.id"], name=op.f("fk_pos_closed_dates_branch_id_branches")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pos_closed_dates")),
        sa.UniqueConstraint("branch_id", "day", name=op.f("uq_pos_closed_dates_branch_id_day")),
    )
    op.create_index(
        op.f("ix_pos_closed_dates_branch_id"), "pos_closed_dates", ["branch_id"], unique=False
    )
    op.create_table(
        "pos_opening_hours",
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("weekday", sa.SmallInteger(), nullable=False),
        sa.Column("opens", sa.Time(), nullable=False),
        sa.Column("closes", sa.Time(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("weekday BETWEEN 0 AND 6", name=op.f("ck_pos_opening_hours_weekday")),
        sa.ForeignKeyConstraint(
            ["branch_id"], ["branches.id"], name=op.f("fk_pos_opening_hours_branch_id_branches")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pos_opening_hours")),
        sa.UniqueConstraint(
            "branch_id", "weekday", name=op.f("uq_pos_opening_hours_branch_id_weekday")
        ),
    )
    op.create_index(
        op.f("ix_pos_opening_hours_branch_id"), "pos_opening_hours", ["branch_id"], unique=False
    )
    op.create_table(
        "pos_pins",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("pin_hash", sa.String(length=255), nullable=False),
        sa.Column(
            "set_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("failed_tries", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_pos_pins_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_pos_pins")),
    )
    op.create_table(
        "pos_registers",
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("cost_centre_id", sa.Uuid(), nullable=True),
        sa.Column("receipt_width", sa.SmallInteger(), server_default="80", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("receipt_width IN (80, 58)", name=op.f("ck_pos_registers_width")),
        sa.ForeignKeyConstraint(
            ["branch_id"], ["branches.id"], name=op.f("fk_pos_registers_branch_id_branches")
        ),
        sa.ForeignKeyConstraint(
            ["cost_centre_id"],
            ["cost_centres.id"],
            name=op.f("fk_pos_registers_cost_centre_id_cost_centres"),
        ),
        sa.ForeignKeyConstraint(
            ["warehouse_id"],
            ["warehouses.id"],
            name=op.f("fk_pos_registers_warehouse_id_warehouses"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pos_registers")),
        sa.UniqueConstraint("code", name=op.f("uq_pos_registers_code")),
    )
    op.create_index(
        op.f("ix_pos_registers_branch_id"), "pos_registers", ["branch_id"], unique=False
    )
    op.create_table(
        "pos_settings",
        sa.Column("id", sa.SmallInteger(), nullable=False),
        sa.Column("service_charge_account_id", sa.Uuid(), nullable=False),
        sa.Column("consumption_tax_account_id", sa.Uuid(), nullable=False),
        sa.Column("delivery_fee_account_id", sa.Uuid(), nullable=False),
        sa.Column("over_short_account_id", sa.Uuid(), nullable=False),
        sa.Column("receipt_footer", sa.Text(), nullable=True),
        sa.Column("pin_max_tries", sa.SmallInteger(), server_default="5", nullable=False),
        sa.Column("pin_lock_minutes", sa.SmallInteger(), server_default="15", nullable=False),
        sa.CheckConstraint("id = 1", name=op.f("ck_pos_settings_one_row")),
        sa.CheckConstraint(
            "pin_lock_minutes BETWEEN 1 AND 1440", name=op.f("ck_pos_settings_pin_lock")
        ),
        sa.CheckConstraint(
            "pin_max_tries BETWEEN 3 AND 10", name=op.f("ck_pos_settings_pin_tries")
        ),
        sa.ForeignKeyConstraint(
            ["consumption_tax_account_id"],
            ["finance_accounts.id"],
            name=op.f("fk_pos_settings_consumption_tax_account_id_finance_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["delivery_fee_account_id"],
            ["finance_accounts.id"],
            name=op.f("fk_pos_settings_delivery_fee_account_id_finance_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["over_short_account_id"],
            ["finance_accounts.id"],
            name=op.f("fk_pos_settings_over_short_account_id_finance_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["service_charge_account_id"],
            ["finance_accounts.id"],
            name=op.f("fk_pos_settings_service_charge_account_id_finance_accounts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pos_settings")),
    )
    op.create_table(
        "pos_tenders",
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=True),
        sa.Column("allowed_offline", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("position", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "kind = 'cash' OR account_id IS NOT NULL", name=op.f("ck_pos_tenders_account")
        ),
        sa.CheckConstraint(
            "kind IN ('cash', 'card', 'transfer', 'platform', 'online')",
            name=op.f("ck_pos_tenders_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["finance_accounts.id"],
            name=op.f("fk_pos_tenders_account_id_finance_accounts"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pos_tenders")),
        sa.UniqueConstraint("name", name=op.f("uq_pos_tenders_name")),
    )
    op.create_table(
        "pos_products",
        sa.Column("code", sa.String(length=30), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=True),
        sa.Column("section_id", sa.Uuid(), nullable=True),
        sa.Column("income_account_id", sa.Uuid(), nullable=False),
        sa.Column("vat_code", sa.String(length=8), nullable=False),
        sa.Column("price", sa.Numeric(precision=16, scale=2), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(kind = 'stock') = (item_id IS NOT NULL)", name=op.f("ck_pos_products_item")
        ),
        sa.CheckConstraint(
            "kind IN ('stock', 'recipe', 'service')", name=op.f("ck_pos_products_kind")
        ),
        sa.CheckConstraint(
            "vat_code IN ('standard', 'zero', 'exempt')", name=op.f("ck_pos_products_vat_code")
        ),
        sa.CheckConstraint("price >= 0", name=op.f("ck_pos_products_price")),
        sa.ForeignKeyConstraint(
            ["income_account_id"],
            ["finance_accounts.id"],
            name=op.f("fk_pos_products_income_account_id_finance_accounts"),
        ),
        sa.ForeignKeyConstraint(
            ["item_id"], ["items.id"], name=op.f("fk_pos_products_item_id_items")
        ),
        sa.ForeignKeyConstraint(
            ["section_id"],
            ["pos_sections.id"],
            name=op.f("fk_pos_products_section_id_pos_sections"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pos_products")),
        sa.UniqueConstraint("code", name=op.f("uq_pos_products_code")),
    )
    op.create_index(op.f("ix_pos_products_item_id"), "pos_products", ["item_id"], unique=False)
    op.create_table(
        "pos_barcodes",
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["pos_products.id"],
            name=op.f("fk_pos_barcodes_product_id_pos_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pos_barcodes")),
        sa.UniqueConstraint("code", name=op.f("uq_pos_barcodes_code")),
    )
    op.create_index(
        op.f("ix_pos_barcodes_product_id"), "pos_barcodes", ["product_id"], unique=False
    )
    op.create_table(
        "pos_branch_prices",
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("branch_id", sa.Uuid(), nullable=False),
        sa.Column("price", sa.Numeric(precision=16, scale=2), nullable=True),
        sa.Column("is_available", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("price IS NULL OR price >= 0", name=op.f("ck_pos_branch_prices_price")),
        sa.ForeignKeyConstraint(
            ["branch_id"], ["branches.id"], name=op.f("fk_pos_branch_prices_branch_id_branches")
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["pos_products.id"],
            name=op.f("fk_pos_branch_prices_product_id_pos_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pos_branch_prices")),
        sa.UniqueConstraint(
            "product_id", "branch_id", name=op.f("uq_pos_branch_prices_product_id_branch_id")
        ),
    )
    op.create_index(
        op.f("ix_pos_branch_prices_product_id"), "pos_branch_prices", ["product_id"], unique=False
    )
    # ### end Alembic commands ###
    _seed()


def downgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index(op.f("ix_pos_branch_prices_product_id"), table_name="pos_branch_prices")
    op.drop_table("pos_branch_prices")
    op.drop_index(op.f("ix_pos_barcodes_product_id"), table_name="pos_barcodes")
    op.drop_table("pos_barcodes")
    op.drop_index(op.f("ix_pos_products_item_id"), table_name="pos_products")
    op.drop_table("pos_products")
    op.drop_table("pos_tenders")
    op.drop_table("pos_settings")
    op.drop_index(op.f("ix_pos_registers_branch_id"), table_name="pos_registers")
    op.drop_table("pos_registers")
    op.drop_table("pos_pins")
    op.drop_index(op.f("ix_pos_opening_hours_branch_id"), table_name="pos_opening_hours")
    op.drop_table("pos_opening_hours")
    op.drop_index(op.f("ix_pos_closed_dates_branch_id"), table_name="pos_closed_dates")
    op.drop_table("pos_closed_dates")
    op.drop_table("pos_branch_settings")
    op.drop_table("pos_sections")
    op.drop_table("pos_discounts")
    # ### end Alembic commands ###
    _unseed()
