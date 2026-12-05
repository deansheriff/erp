"""Point of sale (ADR 0037). Stage 15a: settings and accounts, branch POS settings with
opening hours and closed dates, tills, tenders, sections, products with barcodes and
branch prices, discount presets, and supervisors' PINs."""

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin

TENDER_KINDS = ("cash", "card", "transfer", "platform", "online")
PRODUCT_KINDS = ("stock", "recipe", "service")
VAT_CODES = ("standard", "zero", "exempt")  # finance's codes (ADR 0024)
RECEIPT_WIDTHS = (80, 58)
DISCOUNT_BASES = ("percent", "amount")
DISCOUNT_SCOPES = ("line", "sale")
ORDER_TYPES = ("counter", "dine_in", "takeaway", "delivery", "platform")

Money = Numeric(16, 2)
Percent = Numeric(5, 2)


def _in(column: str, values: tuple[Any, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class PosSettings(Base):
    """One row (id 1): where charges and the cash difference post, the receipt footer and
    the PIN lock. Every figure is a default to confirm."""

    __tablename__ = "pos_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="one_row"),
        CheckConstraint("pin_max_tries BETWEEN 3 AND 10", name="pin_tries"),
        CheckConstraint("pin_lock_minutes BETWEEN 1 AND 1440", name="pin_lock"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    service_charge_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance_accounts.id"))
    consumption_tax_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance_accounts.id"))
    delivery_fee_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance_accounts.id"))
    over_short_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance_accounts.id"))
    receipt_footer: Mapped[str | None] = mapped_column(Text)
    pin_max_tries: Mapped[int] = mapped_column(SmallInteger, server_default="5")
    pin_lock_minutes: Mapped[int] = mapped_column(SmallInteger, server_default="15")


class BranchSettings(Base):
    """A branch's POS settings (the branch itself is Organisation's)."""

    __tablename__ = "pos_branch_settings"
    __table_args__ = (
        CheckConstraint("service_charge_pct BETWEEN 0 AND 100", name="service_charge"),
        CheckConstraint("consumption_tax_pct BETWEEN 0 AND 100", name="consumption_tax"),
    )

    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"), primary_key=True)
    is_restaurant: Mapped[bool] = mapped_column(Boolean, server_default="false")
    cash_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance_accounts.id"))
    service_charge_on: Mapped[bool] = mapped_column(Boolean, server_default="false")
    service_charge_pct: Mapped[Decimal] = mapped_column(Percent, server_default="10")
    service_charge_types: Mapped[list[str]] = mapped_column(JSONB, server_default='["dine_in"]')
    consumption_tax_on: Mapped[bool] = mapped_column(Boolean, server_default="false")
    consumption_tax_pct: Mapped[Decimal] = mapped_column(Percent, server_default="5")
    consumption_tax_types: Mapped[list[str]] = mapped_column(
        JSONB, server_default='["dine_in", "takeaway", "delivery"]'
    )


class OpeningHours(IdMixin, Base):
    """A day the branch opens. A day without a row is closed."""

    __tablename__ = "pos_opening_hours"
    __table_args__ = (
        UniqueConstraint("branch_id", "weekday"),
        CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday"),  # Monday is 0
    )

    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"), index=True)
    weekday: Mapped[int] = mapped_column(SmallInteger)
    opens: Mapped[time]
    closes: Mapped[time]  # earlier than `opens` means past midnight


class ClosedDate(IdMixin, Base):
    __tablename__ = "pos_closed_dates"
    __table_args__ = (UniqueConstraint("branch_id", "day"),)

    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"), index=True)
    day: Mapped[date]
    reason: Mapped[str] = mapped_column(String(120))


class Register(IdMixin, Base):
    """A till: it belongs to a branch and sells from one warehouse."""

    __tablename__ = "pos_registers"
    __table_args__ = (CheckConstraint(_in("receipt_width", RECEIPT_WIDTHS), name="width"),)

    code: Mapped[str] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"), index=True)
    warehouse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("warehouses.id"))
    cost_centre_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("cost_centres.id"))
    receipt_width: Mapped[int] = mapped_column(SmallInteger, server_default="80")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Tender(IdMixin, Base):
    """A way to pay. Cash posts to the branch's cash-at-till account, so it names none."""

    __tablename__ = "pos_tenders"
    __table_args__ = (
        CheckConstraint(_in("kind", TENDER_KINDS), name="kind"),
        CheckConstraint("kind = 'cash' OR account_id IS NOT NULL", name="account"),
    )

    name: Mapped[str] = mapped_column(String(60), unique=True)
    kind: Mapped[str] = mapped_column(String(10))
    account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("finance_accounts.id"))
    allowed_offline: Mapped[bool] = mapped_column(Boolean, server_default="false")
    position: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class Section(IdMixin, Base):
    """A till grid section or menu section (Drinks, Rice dishes)."""

    __tablename__ = "pos_sections"

    name: Mapped[str] = mapped_column(String(60), unique=True)
    position: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class Product(IdMixin, Base):
    """What a till sells. Prices include VAT."""

    __tablename__ = "pos_products"
    __table_args__ = (
        CheckConstraint(_in("kind", PRODUCT_KINDS), name="kind"),
        CheckConstraint(_in("vat_code", VAT_CODES), name="vat_code"),
        CheckConstraint("price >= 0", name="price"),
        CheckConstraint("(kind = 'stock') = (item_id IS NOT NULL)", name="item"),
    )

    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(8))
    item_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("items.id"), index=True)
    section_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_sections.id"))
    income_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance_accounts.id"))
    vat_code: Mapped[str] = mapped_column(String(8))
    price: Mapped[Decimal] = mapped_column(Money)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Barcode(IdMixin, Base):
    __tablename__ = "pos_barcodes"

    code: Mapped[str] = mapped_column(String(64), unique=True)
    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pos_products.id", ondelete="CASCADE"), index=True
    )


class BranchPrice(IdMixin, Base):
    """A branch's own price (blank keeps the product's) and whether it sells it now."""

    __tablename__ = "pos_branch_prices"
    __table_args__ = (
        UniqueConstraint("product_id", "branch_id"),
        CheckConstraint("price IS NULL OR price >= 0", name="price"),
    )

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pos_products.id", ondelete="CASCADE"), index=True
    )
    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"))
    price: Mapped[Decimal | None] = mapped_column(Money)
    is_available: Mapped[bool] = mapped_column(Boolean, server_default="true")


class DiscountPreset(IdMixin, Base):
    """A ready-made discount. Using one still needs a supervisor's PIN."""

    __tablename__ = "pos_discounts"
    __table_args__ = (
        CheckConstraint(_in("basis", DISCOUNT_BASES), name="basis"),
        CheckConstraint(_in("scope", DISCOUNT_SCOPES), name="scope"),
        CheckConstraint("value > 0 AND (basis = 'amount' OR value <= 100)", name="value"),
    )

    name: Mapped[str] = mapped_column(String(60), unique=True)
    basis: Mapped[str] = mapped_column(String(8))
    value: Mapped[Decimal] = mapped_column(Money)
    scope: Mapped[str] = mapped_column(String(5))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class SupervisorPin(Base):
    """A supervisor's POS PIN, hashed with argon2 like passwords."""

    __tablename__ = "pos_pins"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    pin_hash: Mapped[str] = mapped_column(String(255))
    set_at: Mapped[datetime] = mapped_column(server_default=func.now())
    failed_tries: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    locked_until: Mapped[datetime | None]
    last_used_at: Mapped[datetime | None]
