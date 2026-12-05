"""Point of sale (ADR 0037). Stage 15a: settings and accounts, branch POS settings with
opening hours and closed dates, tills, tenders, sections, products with barcodes and
branch prices, discount presets, and supervisors' PINs. Stage 15b: shifts, sales, their
lines and payments. 15c approvals, refunds and loyalty; 15d the restaurant; 15e offline
sales."""

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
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
        CheckConstraint("offline_limit_hours BETWEEN 1 AND 72", name="offline_limit"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    service_charge_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance_accounts.id"))
    consumption_tax_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance_accounts.id"))
    delivery_fee_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance_accounts.id"))
    over_short_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance_accounts.id"))
    receipt_footer: Mapped[str | None] = mapped_column(Text)
    pin_max_tries: Mapped[int] = mapped_column(SmallInteger, server_default="5")
    pin_lock_minutes: Mapped[int] = mapped_column(SmallInteger, server_default="15")
    # Loyalty (15c): points per spend, what a point is worth, when it expires (confirm).
    loyalty_on: Mapped[bool] = mapped_column(Boolean, server_default="true")
    loyalty_spend_per_point: Mapped[Decimal] = mapped_column(Money, server_default="100")
    loyalty_point_value: Mapped[Decimal] = mapped_column(Money, server_default="1")
    loyalty_expiry_months: Mapped[int] = mapped_column(SmallInteger, server_default="12")
    # Offline selling (15e): a sale older than this when it arrives waits for a POS Manager.
    offline_limit_hours: Mapped[int] = mapped_column(SmallInteger, server_default="24")
    # The bot (15f): its service account, set up by a POS Manager.
    bot_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))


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
    station_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_stations.id"))  # 15d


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


# ------------------------------------------------------------------ selling (15b)

SHIFT_STATUSES = ("open", "counted", "recount", "posted")
SALE_STATUSES = ("completed", "part_refunded", "refunded")
DENOMINATIONS = (1000, 500, 200, 100, 50, 20, 10, 5)  # naira notes; coins are a total


class Shift(IdMixin, Base):
    """One cashier's shift on one till: the float, the blind count, and the journal that
    posts when the count is accepted."""

    __tablename__ = "pos_shifts"
    __table_args__ = (
        CheckConstraint(_in("status", SHIFT_STATUSES), name="status"),
        CheckConstraint("opening_float >= 0", name="float"),
        CheckConstraint("recounts BETWEEN 0 AND 1", name="recounts"),
    )

    register_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_registers.id"), index=True)
    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"))
    cashier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(8), server_default="open")
    business_day: Mapped[date]  # the day it opened; its journal is dated this day
    opened_at: Mapped[datetime] = mapped_column(server_default=func.now())
    opening_float: Mapped[Decimal] = mapped_column(Money)
    counted_at: Mapped[datetime | None]
    count: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB
    )  # {"1000": 18, ..., "coins": "0.00"}
    counted_cash: Mapped[Decimal | None] = mapped_column(Money)
    expected_cash: Mapped[Decimal | None] = mapped_column(Money)
    recounts: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    note: Mapped[str | None] = mapped_column(Text)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None]
    journal_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("journals.id"))


# One live shift per till, and per cashier.
Index(
    "uq_pos_shifts_live_register",
    Shift.register_id,
    unique=True,
    postgresql_where=Shift.status != "posted",
)
Index(
    "uq_pos_shifts_live_cashier",
    Shift.cashier_id,
    unique=True,
    postgresql_where=Shift.status != "posted",
)


class Sale(IdMixin, Base):
    """A completed sale. The till sends it whole once it is paid; `client_ref` makes a
    resend return the same sale."""

    __tablename__ = "pos_sales"
    __table_args__ = (
        CheckConstraint(_in("status", SALE_STATUSES), name="status"),
        CheckConstraint(_in("order_type", ORDER_TYPES), name="order_type"),
        CheckConstraint("total >= 0 AND paid >= total AND change_given >= 0", name="amounts"),
    )

    number: Mapped[str] = mapped_column(String(20), unique=True)
    client_ref: Mapped[uuid.UUID] = mapped_column(unique=True)
    status: Mapped[str] = mapped_column(String(14), server_default="completed")
    order_type: Mapped[str] = mapped_column(String(10), server_default="counter")
    shift_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_shifts.id"), index=True)
    register_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_registers.id"))
    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"), index=True)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.id"))
    cashier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    sold_at: Mapped[datetime] = mapped_column(server_default=func.now())
    total: Mapped[Decimal] = mapped_column(Money)  # what the customer pays, VAT included
    vat: Mapped[Decimal] = mapped_column(Money)
    net: Mapped[Decimal] = mapped_column(Money)
    paid: Mapped[Decimal] = mapped_column(Money)
    change_given: Mapped[Decimal] = mapped_column(Money, server_default="0")
    cost: Mapped[Decimal] = mapped_column(Money, server_default="0")  # stock taken out at cost
    discount: Mapped[Decimal] = mapped_column(Money, server_default="0")  # every discount
    points_redeemed: Mapped[int] = mapped_column(Integer, server_default="0")
    points_earned: Mapped[int] = mapped_column(Integer, server_default="0")
    refunded: Mapped[Decimal] = mapped_column(Money, server_default="0")
    # 15d: the restaurant. Charges sit on top of the goods; the service charge has VAT inside.
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_orders.id"))
    service_charge: Mapped[Decimal] = mapped_column(Money, server_default="0")
    service_charge_vat: Mapped[Decimal] = mapped_column(Money, server_default="0")
    consumption_tax: Mapped[Decimal] = mapped_column(Money, server_default="0")
    # 15e: a sale the till kept offline: its own reference and clock, and whether it
    # arrived after its shift had closed and joined a later one.
    offline: Mapped[bool] = mapped_column(Boolean, server_default="false")
    till_ref: Mapped[str | None] = mapped_column(String(30))
    received_at: Mapped[datetime | None]
    late: Mapped[bool] = mapped_column(Boolean, server_default="false")
    # 15f: delivery (the zone's fee, VAT inside) and platform orders.
    delivery_fee: Mapped[Decimal] = mapped_column(Money, server_default="0")
    delivery_fee_vat: Mapped[Decimal] = mapped_column(Money, server_default="0")
    zone_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_delivery_zones.id"))
    delivery_address: Mapped[str | None] = mapped_column(String(300))
    contact_name: Mapped[str | None] = mapped_column(String(120))
    contact_phone: Mapped[str | None] = mapped_column(String(30))
    platform_ref: Mapped[str | None] = mapped_column(String(60))


class SaleLine(IdMixin, Base):
    __tablename__ = "pos_sale_lines"
    __table_args__ = (
        CheckConstraint(_in("vat_code", VAT_CODES), name="vat_code"),
        CheckConstraint("quantity > 0", name="quantity"),
    )

    sale_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pos_sales.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(SmallInteger)
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_products.id"))
    description: Mapped[str] = mapped_column(String(120))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    list_price: Mapped[Decimal] = mapped_column(Money)  # the branch price, before any override
    unit_price: Mapped[Decimal] = mapped_column(Money)  # VAT included
    discount: Mapped[Decimal] = mapped_column(Money, server_default="0")  # its share of all
    amount: Mapped[Decimal] = mapped_column(Money)  # quantity x price, VAT included
    vat_code: Mapped[str] = mapped_column(String(8))
    vat_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2))
    vat: Mapped[Decimal] = mapped_column(Money)
    net: Mapped[Decimal] = mapped_column(Money)
    income_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("finance_accounts.id"))
    item_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("items.id"))
    cost: Mapped[Decimal] = mapped_column(Money, server_default="0")
    modifiers: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")  # [{id, name, price}]
    note: Mapped[str | None] = mapped_column(String(200))
    # Recipe and modifier stock (15d): [{item_id, quantity, taken, cost}]; what wasn't on
    # hand is a shortfall.
    ingredients: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")
    # 15e: today's price when an offline sale arrives charging something else.
    price_now: Mapped[Decimal | None] = mapped_column(Money)


class Payment(IdMixin, Base):
    """What was tendered. Change comes off the sale's cash."""

    __tablename__ = "pos_payments"
    __table_args__ = (CheckConstraint("amount > 0", name="amount"),)

    sale_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pos_sales.id", ondelete="CASCADE"), index=True
    )
    shift_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_shifts.id"), index=True)
    tender_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_tenders.id"))
    kind: Mapped[str] = mapped_column(String(10))
    amount: Mapped[Decimal] = mapped_column(Money)
    reference: Mapped[str | None] = mapped_column(String(60))


# ------------------------------------------------------------ approvals, refunds, loyalty (15c)

APPROVAL_KINDS = (
    "line_discount",
    "sale_discount",
    "price_override",
    "refund",
    "loyalty",
    "wrong_pin",
    "void_line",
    "void_order",
)


class Approval(IdMixin, Base):
    """A supervisor's PIN approval at a till, a refused try, or a loyalty redemption (which
    needs no PIN). Granted approvals are used once, by the sale or refund that names them."""

    __tablename__ = "pos_approvals"
    __table_args__ = (
        CheckConstraint(_in("kind", APPROVAL_KINDS), name="kind"),
        CheckConstraint(
            "basis IS NULL OR " + _in("basis", (*DISCOUNT_BASES, "price", "points")), name="basis"
        ),
    )

    kind: Mapped[str] = mapped_column(String(16))
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_orders.id"))  # 15d voids
    register_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_registers.id"))
    branch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("branches.id"), index=True)
    shift_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_shifts.id"))
    product_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_products.id"))
    basis: Mapped[str | None] = mapped_column(String(8))  # percent, amount, price, points
    value: Mapped[Decimal | None] = mapped_column(Money)
    preset_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_discounts.id"))
    amount: Mapped[Decimal | None] = mapped_column(Money)  # the money it took off, once used
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str | None] = mapped_column(Text)
    sale_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_sales.id"), index=True)
    refund_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_refunds.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    used_at: Mapped[datetime | None]


class Refund(IdMixin, Base):
    """Money back on a sale (`RF-00001`), approved by a supervisor's PIN, posted with the
    open shift of whoever gives it. Charges come back in proportion to the goods (15d)."""

    __tablename__ = "pos_refunds"
    __table_args__ = (CheckConstraint("total > 0", name="total"),)

    number: Mapped[str] = mapped_column(String(20), unique=True)
    sale_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_sales.id"), index=True)
    shift_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_shifts.id"), index=True)
    register_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_registers.id"))
    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"))
    total: Mapped[Decimal] = mapped_column(Money)
    vat: Mapped[Decimal] = mapped_column(Money)
    net: Mapped[Decimal] = mapped_column(Money)
    cost_back: Mapped[Decimal] = mapped_column(Money, server_default="0")
    points_back: Mapped[int] = mapped_column(Integer, server_default="0")
    service_charge: Mapped[Decimal] = mapped_column(Money, server_default="0")
    service_charge_vat: Mapped[Decimal] = mapped_column(Money, server_default="0")
    consumption_tax: Mapped[Decimal] = mapped_column(Money, server_default="0")
    delivery_fee: Mapped[Decimal] = mapped_column(Money, server_default="0")
    delivery_fee_vat: Mapped[Decimal] = mapped_column(Money, server_default="0")
    reason: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    approved_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RefundLine(IdMixin, Base):
    __tablename__ = "pos_refund_lines"
    __table_args__ = (CheckConstraint("quantity > 0", name="quantity"),)

    refund_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pos_refunds.id", ondelete="CASCADE"), index=True
    )
    sale_line_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_sale_lines.id"), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    amount: Mapped[Decimal] = mapped_column(Money)
    vat: Mapped[Decimal] = mapped_column(Money)
    net: Mapped[Decimal] = mapped_column(Money)
    restock: Mapped[bool] = mapped_column(Boolean, server_default="false")
    cost: Mapped[Decimal] = mapped_column(Money, server_default="0")  # back to stock at


class RefundPayment(IdMixin, Base):
    __tablename__ = "pos_refund_payments"
    __table_args__ = (CheckConstraint("amount > 0", name="amount"),)

    refund_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pos_refunds.id", ondelete="CASCADE"), index=True
    )
    shift_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_shifts.id"), index=True)
    tender_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_tenders.id"))
    kind: Mapped[str] = mapped_column(String(10))
    amount: Mapped[Decimal] = mapped_column(Money)
    reference: Mapped[str | None] = mapped_column(String(60))


LOYALTY_KINDS = ("earn", "redeem", "reverse", "expire")


class LoyaltyEntry(IdMixin, Base):
    """A customer's points ledger. Earnings keep what's left of them, so redemptions and
    expiry use the oldest first."""

    __tablename__ = "pos_loyalty_entries"
    __table_args__ = (
        CheckConstraint(_in("kind", LOYALTY_KINDS), name="kind"),
        CheckConstraint("remaining >= 0", name="remaining"),
    )

    customer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("customers.id"), index=True)
    kind: Mapped[str] = mapped_column(String(8))
    points: Mapped[int] = mapped_column(Integer)  # signed: earnings add, the rest take away
    remaining: Mapped[int] = mapped_column(Integer, server_default="0")  # earnings only
    expires_on: Mapped[date | None]
    sale_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_sales.id"))
    refund_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_refunds.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


# ------------------------------------------------------------ the restaurant (15d)

ORDER_STATUSES = ("open", "bill_printed", "paid", "voided")
LINE_STATUSES = ("pending", "sent", "voided")
TICKET_STATUSES = ("new", "preparing", "ready", "done")
SHORTFALL_STATUSES = ("open", "taken", "dismissed")


class Station(IdMixin, Base):
    """Where tickets go (Kitchen, Bar). Shared by every branch, as products are; each
    branch's kitchen screen shows its own tickets for a station."""

    __tablename__ = "pos_stations"

    name: Mapped[str] = mapped_column(String(40), unique=True)
    position: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class DiningTable(IdMixin, Base):
    __tablename__ = "pos_tables"
    __table_args__ = (
        UniqueConstraint("branch_id", "name"),
        CheckConstraint("seats BETWEEN 1 AND 99", name="seats"),
    )

    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"), index=True)
    name: Mapped[str] = mapped_column(String(20))
    area: Mapped[str] = mapped_column(String(40), server_default="Main hall")
    seats: Mapped[int] = mapped_column(SmallInteger, server_default="4")
    position: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class RecipeLine(IdMixin, Base):
    """What one portion of a recipe product uses."""

    __tablename__ = "pos_recipe_lines"
    __table_args__ = (CheckConstraint("quantity > 0", name="quantity"),)

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pos_products.id", ondelete="CASCADE"), index=True
    )
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("items.id"))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    position: Mapped[int] = mapped_column(SmallInteger, server_default="0")


class ModifierGroup(IdMixin, Base):
    __tablename__ = "pos_modifier_groups"
    __table_args__ = (
        CheckConstraint(
            "min_choices >= 0 AND max_choices >= 1 AND min_choices <= max_choices", name="choices"
        ),
    )

    name: Mapped[str] = mapped_column(String(60), unique=True)
    min_choices: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    max_choices: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class Modifier(IdMixin, Base):
    """An option in a group: a VAT-inclusive price change and, optionally, an ingredient it
    adds (extra cheese). Removals such as "no onions" are notes."""

    __tablename__ = "pos_modifiers"
    __table_args__ = (
        CheckConstraint("price >= 0", name="price"),
        CheckConstraint("(item_id IS NULL) = (item_quantity IS NULL)", name="item"),
    )

    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pos_modifier_groups.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(60))
    price: Mapped[Decimal] = mapped_column(Money, server_default="0")
    item_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("items.id"))
    item_quantity: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    position: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class ProductModifierGroup(Base):
    __tablename__ = "pos_product_modifier_groups"

    product_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pos_products.id", ondelete="CASCADE"), primary_key=True
    )
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pos_modifier_groups.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(SmallInteger, server_default="0")


class Order(IdMixin, Base):
    """A tab or a kitchen order: open while it's being served, paid when its sale
    completes. Quick sales with kitchen items get one too, already paid."""

    __tablename__ = "pos_orders"
    __table_args__ = (
        CheckConstraint(_in("status", ORDER_STATUSES), name="status"),
        CheckConstraint(_in("order_type", ORDER_TYPES), name="order_type"),
        CheckConstraint("covers BETWEEN 0 AND 99", name="covers"),
    )

    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"), index=True)
    table_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_tables.id"))
    order_type: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(12), server_default="open")
    display_no: Mapped[int] = mapped_column(SmallInteger)  # #1, #2… per branch per day
    business_day: Mapped[date]
    covers: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    name: Mapped[str | None] = mapped_column(String(80))  # who a takeaway is for
    phone: Mapped[str | None] = mapped_column(String(30))  # 15f: a bot order's customer
    opened_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    opened_at: Mapped[datetime] = mapped_column(server_default=func.now())
    bill_printed_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]
    void_reason: Mapped[str | None] = mapped_column(Text)


class OrderLine(IdMixin, Base):
    __tablename__ = "pos_order_lines"
    __table_args__ = (
        CheckConstraint(_in("status", LINE_STATUSES), name="status"),
        CheckConstraint("quantity > 0", name="quantity"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pos_orders.id", ondelete="CASCADE"), index=True
    )
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_products.id"))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    modifiers: Mapped[list[Any]] = mapped_column(JSONB, server_default="[]")  # modifier ids
    note: Mapped[str | None] = mapped_column(String(200))
    round: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    status: Mapped[str] = mapped_column(String(8), server_default="pending")
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_kitchen_tickets.id"))
    added_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    added_at: Mapped[datetime] = mapped_column(server_default=func.now())
    void_reason: Mapped[str | None] = mapped_column(Text)


class KitchenTicket(IdMixin, Base):
    __tablename__ = "pos_kitchen_tickets"
    __table_args__ = (CheckConstraint(_in("status", TICKET_STATUSES), name="status"),)

    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_orders.id"), index=True)
    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"))
    station_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_stations.id"))
    round: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(10), server_default="new")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    started_at: Mapped[datetime | None]
    ready_at: Mapped[datetime | None]
    done_at: Mapped[datetime | None]


Index(
    "ix_pos_kitchen_tickets_live",
    KitchenTicket.branch_id,
    KitchenTicket.station_id,
    postgresql_where=KitchenTicket.status != "done",
)


class Shortfall(IdMixin, Base):
    """Stock sold without enough on hand (recipe ingredients, or offline sales): taken out
    once there is stock, or dismissed with a reason."""

    __tablename__ = "pos_shortfalls"
    __table_args__ = (
        CheckConstraint(_in("status", SHORTFALL_STATUSES), name="status"),
        CheckConstraint("quantity > 0", name="quantity"),
    )

    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"), index=True)
    warehouse_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("warehouses.id"))
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("items.id"))
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    sale_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_sales.id"))
    sale_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_sale_lines.id"))
    status: Mapped[str] = mapped_column(String(10), server_default="open")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None]
    reason: Mapped[str | None] = mapped_column(Text)
    cost: Mapped[Decimal | None] = mapped_column(Money)
    journal_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("journals.id"))


# ------------------------------------------------------------ offline selling (15e)

OFFLINE_STATUSES = ("waiting", "accepted", "rejected")


class OfflineSale(IdMixin, Base):
    """A sale a till kept offline that arrived too late (or didn't add up): held as the till
    sent it until a POS Manager accepts it, which records the sale, or rejects it."""

    __tablename__ = "pos_offline_sales"
    __table_args__ = (CheckConstraint(_in("status", OFFLINE_STATUSES), name="status"),)

    client_ref: Mapped[uuid.UUID] = mapped_column(unique=True)
    till_ref: Mapped[str] = mapped_column(String(30))
    register_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_registers.id"))
    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"), index=True)
    shift_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pos_shifts.id"))
    cashier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    sold_at: Mapped[datetime]  # the till's clock
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    total: Mapped[Decimal] = mapped_column(Money)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)  # as the till sent it
    why: Mapped[str] = mapped_column(String(200))  # why it's held
    status: Mapped[str] = mapped_column(String(10), server_default="waiting")
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None]
    reason: Mapped[str | None] = mapped_column(Text)
    sale_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_sales.id"))


# ------------------------------------------------------------ delivery and the bot (15f)

BOT_PAYMENTS = ("collection", "transfer", "online")
BOT_STATUSES = ("incoming", "accepted", "rejected")


class DeliveryZone(IdMixin, Base):
    """Where a branch delivers, for the bot to quote and the till to charge: a fee (VAT
    inside, confirm) and a minimum order below which delivery is refused."""

    __tablename__ = "pos_delivery_zones"
    __table_args__ = (
        UniqueConstraint("branch_id", "name"),
        CheckConstraint("fee >= 0 AND minimum >= 0", name="amounts"),
    )

    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    areas: Mapped[str] = mapped_column(Text, server_default="")
    fee: Mapped[Decimal] = mapped_column(Money)
    minimum: Mapped[Decimal] = mapped_column(Money, server_default="0")
    position: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class BotOrder(IdMixin, Base):
    """An order the restaurant bot sent (`BOT-00001`), waiting in the branch's incoming
    queue until a cashier accepts or rejects it. `client_ref` is the bot's own id."""

    __tablename__ = "pos_bot_orders"
    __table_args__ = (
        CheckConstraint(_in("status", BOT_STATUSES), name="status"),
        CheckConstraint(_in("payment", BOT_PAYMENTS), name="payment"),
        CheckConstraint(_in("order_type", ("takeaway", "delivery")), name="order_type"),
    )

    number: Mapped[str] = mapped_column(String(20), unique=True)
    client_ref: Mapped[str] = mapped_column(String(80), unique=True)
    branch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("branches.id"), index=True)
    order_type: Mapped[str] = mapped_column(String(10))
    zone_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_delivery_zones.id"))
    address: Mapped[str | None] = mapped_column(String(300))
    customer_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(30))
    customer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("customers.id"))
    lines: Mapped[list[Any]] = mapped_column(JSONB)  # [{product_id, quantity, modifiers, note}]
    payment: Mapped[str] = mapped_column(String(10))
    payment_ref: Mapped[str | None] = mapped_column(String(80))  # the online provider's
    total: Mapped[Decimal] = mapped_column(Money)  # as quoted when it arrived
    status: Mapped[str] = mapped_column(String(10), server_default="incoming")
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    sent_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None]
    reject_reason: Mapped[str | None] = mapped_column(String(300))
    order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_orders.id"))
    sale_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("pos_sales.id"))
