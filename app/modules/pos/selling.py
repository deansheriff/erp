"""Selling at the till (ADR 0037, stage 15b): who works where, shifts, the till's
catalogue, completing a paid sale (stock out at cost), the blind count, and the one
journal a shift posts when its count is accepted."""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.authz import catalogue as authz_catalogue
from app.authz import engine, sod
from app.core import clock, numbering
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.models import User
from app.identity.schemas import Actor
from app.modules.finance import service as finance
from app.modules.hr import service as hr
from app.modules.pos import approvals, common, delivery, loyalty, orders, restaurant, setup
from app.modules.pos.models import (
    DENOMINATIONS,
    Approval,
    Barcode,
    BranchPrice,
    BranchSettings,
    DiningTable,
    Modifier,
    Order,
    OrderLine,
    Payment,
    Product,
    RecipeLine,
    Refund,
    RefundLine,
    RefundPayment,
    Register,
    Sale,
    SaleLine,
    Shift,
    Shortfall,
    Tender,
)
from app.org.models import Branch

SELL = "pos.sale.create"
REPORTS = "pos.report.read"
SEQUENCE = "pos_sale"
QTY = Decimal("0.001")
REFERENCED = frozenset({"card", "transfer", "platform", "online"})
QUICK_ORDER_TYPES = ("counter", "takeaway", "delivery", "platform")  # a tab is dine-in
STATUS_LABELS = {
    "open": "Open",
    "counted": "Count to approve",
    "recount": "Recount asked",
    "posted": "Posted",
}
STATUS_TONES = {"open": "info", "counted": "warning", "recount": "warning", "posted": "success"}
ZERO = common.ZERO
CENT = common.CENT


def _cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


# ------------------------------------------------------------------ who works where


def home_branch(db: Session, actor: Actor) -> uuid.UUID | None:
    """The branch on the actor's HR record."""
    employee = hr.employee_of_user(db, actor.user_id)
    return hr.branches_of(db, [employee]).get(employee) if employee else None


def any_branch(db: Session, actor: Actor) -> bool:
    return common.can(db, actor, common.SETTINGS)


def works_at(db: Session, actor: Actor, branch_id: uuid.UUID) -> bool:
    """Staff work their HR branch's tills; POS Managers (settings) work anywhere."""
    return any_branch(db, actor) or home_branch(db, actor) == branch_id


def user_works_at(db: Session, user_id: uuid.UUID, branch_id: uuid.UUID) -> bool:
    """The same for someone who isn't the actor, such as a supervisor typing a PIN."""
    if engine.check(db, user_id, common.SETTINGS):
        return True
    employee = hr.employee_of_user(db, user_id)
    return employee is not None and hr.branches_of(db, [employee]).get(employee) == branch_id


def names(db: Session, user_ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = {u for u in user_ids if u}
    if not wanted:
        return {}
    return dict(db.execute(select(User.id, User.full_name).where(User.id.in_(wanted))).all())


# ------------------------------------------------------------------ tills and shifts


def live_shift(db: Session, register_id: uuid.UUID) -> Shift | None:
    return db.scalars(
        select(Shift).where(Shift.register_id == register_id, Shift.status != "posted")
    ).first()


def my_shift(db: Session, actor: Actor) -> Shift | None:
    return db.scalars(
        select(Shift).where(Shift.cashier_id == actor.user_id, Shift.status != "posted")
    ).first()


@dataclass(frozen=True, slots=True)
class TillCard:
    register: Register
    branch: str
    shift: Shift | None
    cashier: str | None
    mine: bool


def tills(db: Session, actor: Actor) -> list[TillCard]:
    """Active tills the actor may work: their branch's, or every branch's for a manager."""
    common.require(db, actor, SELL)
    query = select(Register).where(Register.is_active).order_by(Register.code)
    if not any_branch(db, actor):
        home = home_branch(db, actor)
        if home is None:
            return []
        query = query.where(Register.branch_id == home)
    registers = list(db.scalars(query))
    shifts = {
        s.register_id: s
        for s in db.scalars(
            select(Shift).where(
                Shift.register_id.in_([r.id for r in registers]), Shift.status != "posted"
            )
        )
    }
    who = names(db, {s.cashier_id for s in shifts.values()})
    branch_names = {b.id: b.name for b in setup.branches(db, active_only=False)}
    return [
        TillCard(
            r,
            branch_names.get(r.branch_id, ""),
            shifts.get(r.id),
            who.get(shifts[r.id].cashier_id) if r.id in shifts else None,
            r.id in shifts and shifts[r.id].cashier_id == actor.user_id,
        )
        for r in registers
    ]


def _register(db: Session, register_id: uuid.UUID) -> Register:
    row = db.get(Register, register_id)
    if row is None:
        raise NotFound()
    return row


def open_shift(
    db: Session, actor: Actor, register_id: uuid.UUID, *, opening_float: str
) -> uuid.UUID:
    common.require(db, actor, SELL)
    register = _register(db, register_id)
    if not register.is_active:
        raise Conflict("This till is inactive.")
    if not works_at(db, actor, register.branch_id):
        raise PermissionDenied("You work the tills of your own branch.")
    if db.get(BranchSettings, register.branch_id) is None:
        raise Conflict("Set up this branch's POS settings before selling here.")
    errors: dict[str, str] = {}
    amount = common.parse_money(opening_float, "opening_float", errors)
    if errors:
        raise ValidationFailed(field_errors=errors)
    if live_shift(db, register.id):
        raise Conflict("This till already has a shift. Close it first.")
    if my_shift(db, actor):
        raise Conflict("You already have a shift on another till. Close it first.")
    row = Shift(
        register_id=register.id,
        branch_id=register.branch_id,
        cashier_id=actor.user_id,
        business_day=clock.today(),
        opened_at=clock.now(),
        opening_float=amount,
    )
    db.add(row)
    db.flush()
    common.audit(
        db, actor, "shift.open", "pos_shift", row.id, till=register.code, float=str(amount)
    )
    return row.id


def _shift_for_selling(db: Session, actor: Actor, register_id: uuid.UUID) -> tuple[Register, Shift]:
    common.require(db, actor, SELL)
    register = _register(db, register_id)
    shift = live_shift(db, register.id)
    if shift is None or shift.status != "open":
        raise Conflict("Open a shift on this till first.")
    if shift.cashier_id != actor.user_id:
        raise PermissionDenied("Only the shift's cashier takes payments on this till.")
    return register, shift


# ------------------------------------------------------------------ the till's catalogue


@dataclass(frozen=True, slots=True)
class TillProduct:
    id: uuid.UUID
    code: str
    name: str
    section_id: uuid.UUID | None
    price: Decimal
    vat_code: str
    barcodes: list[str]
    available: str  # available, unavailable, out_of_stock
    kind: str = "stock"
    kitchen: bool = False  # has a station: goes to the kitchen
    groups: list[uuid.UUID] = field(default_factory=list)  # modifier groups, in order


def till_catalogue(db: Session, actor: Actor, register_id: uuid.UUID) -> list[TillProduct]:
    """Active products at the till's branch price, with barcodes and availability."""
    register, _ = _shift_for_selling(db, actor, register_id)
    products = list(db.scalars(select(Product).where(Product.is_active).order_by(Product.name)))
    own = {
        p.product_id: p
        for p in db.scalars(select(BranchPrice).where(BranchPrice.branch_id == register.branch_id))
    }
    codes: dict[uuid.UUID, list[str]] = defaultdict(list)
    for product_id, code in db.execute(
        select(Barcode.product_id, Barcode.code).order_by(Barcode.code)
    ).all():
        codes[product_id].append(code)
    link = finance.link()
    groups = restaurant.groups_of(db, [p.id for p in products])
    out = []
    for p in products:
        mine = own.get(p.id)
        if mine is not None and not mine.is_available:
            state = "unavailable"
        elif (
            p.kind == "stock"
            and p.item_id
            and link.on_hand(db, p.item_id, register.warehouse_id) <= 0
        ):
            state = "out_of_stock"
        else:
            state = "available"
        price = mine.price if mine is not None and mine.price is not None else p.price
        out.append(
            TillProduct(
                p.id,
                p.code,
                p.name,
                p.section_id,
                price,
                p.vat_code,
                codes[p.id],
                state,
                p.kind,
                p.station_id is not None,
                groups.get(p.id, []),
            )
        )
    return out


# ------------------------------------------------------------------ completing a sale


@dataclass(frozen=True, slots=True)
class LineInput:
    product_id: str
    quantity: str
    override_approval: str = ""  # a supervisor's price override (15c)
    discount_approval: str = ""  # a supervisor's line discount (15c)
    modifiers: list[str] = field(default_factory=list)  # modifier ids (15d)
    note: str = ""
    order_line_id: str = ""  # the tab's line being paid (15d)


@dataclass(frozen=True, slots=True)
class PaymentInput:
    tender_id: str
    amount: str
    reference: str = ""


@dataclass(frozen=True, slots=True)
class SaleInput:
    client_ref: str
    customer_id: str
    lines: list[LineInput]
    payments: list[PaymentInput]
    sale_discount_approval: str = ""
    redeem_points: str = ""
    order_id: str = ""  # a tab being paid (15d)
    order_type: str = "counter"  # counter, takeaway, delivery or platform for a quick sale
    zone_id: str = ""  # delivery (15f)
    delivery_address: str = ""
    contact_name: str = ""
    contact_phone: str = ""
    platform_ref: str = ""  # the platform's order number (15f)


@dataclass(frozen=True, slots=True)
class Completed:
    sale_id: uuid.UUID
    number: str
    change: Decimal
    repeated: bool = False
    display_no: int | None = None  # the kitchen's order number


def _get[T](db: Session, model: type[T], value: str) -> T | None:
    wanted = common.uuid_or_none(value)
    return db.get(model, wanted) if wanted else None


def _quantity(text: str) -> Decimal | None:
    try:
        value = Decimal(text.strip() or "1")
    except InvalidOperation:
        return None
    if not value.is_finite() or value <= 0 or value != value.quantize(QTY) or value > 100000:
        return None
    return value


parse_quantity = _quantity


def _off(basis: str | None, value: Decimal | None, of: Decimal) -> Decimal:
    """A discount's money on an amount, never more than the amount."""
    if value is None:
        return ZERO
    off = _cents(of * value / common.HUNDRED) if basis == "percent" else value
    return min(off, of)


@dataclass
class _Priced:
    line: SaleLine
    used: list[tuple[Approval, Decimal]]  # approvals and the money each took off
    product: Product
    extras: list[Modifier] = field(default_factory=list)
    shorts: list[tuple[uuid.UUID, Decimal]] = field(default_factory=list)  # item, quantity


def _priced_lines(
    db: Session, register: Register, shift: Shift, lines: list[LineInput]
) -> list[_Priced]:
    """Each line at the branch price, with any approved override and line discount."""
    if not lines:
        raise ValidationFailed(field_errors={"lines": "Add something to the sale."})
    own = {
        p.product_id: p
        for p in db.scalars(select(BranchPrice).where(BranchPrice.branch_id == register.branch_id))
    }
    out: list[_Priced] = []
    for position, line in enumerate(lines, start=1):
        key = f"line_{position - 1}"
        product = _get(db, Product, line.product_id)
        quantity = _quantity(line.quantity)
        if product is None or not product.is_active:
            raise ValidationFailed(field_errors={key: "That product isn't sold any more."})
        mine = own.get(product.id)
        if mine is not None and not mine.is_available:
            raise Conflict(f"{product.name} isn't available at this branch.")
        if quantity is None:
            raise ValidationFailed(field_errors={key: f"Check the quantity of {product.name}."})
        chosen = restaurant.choose(
            db, product, line.modifiers, key=key, ordered_before=bool(line.order_line_id)
        )
        listed = mine.price if mine is not None and mine.price is not None else product.price
        listed += chosen.price
        price, used = listed, []
        if line.override_approval:
            row = approvals.take(
                db,
                line.override_approval,
                kind="price_override",
                shift=shift,
                product_id=product.id,
            )
            price = row.value if row.value is not None else listed
            used.append((row, _cents(quantity * max(listed - price, ZERO))))
        gross = _cents(quantity * price)
        off = ZERO
        if line.discount_approval:
            row = approvals.take(
                db, line.discount_approval, kind="line_discount", shift=shift, product_id=product.id
            )
            off = _off(row.basis, row.value, gross)
            used.append((row, off))
        out.append(
            _Priced(
                SaleLine(
                    position=position,
                    product_id=product.id,
                    description=product.name,
                    quantity=quantity,
                    list_price=listed,
                    unit_price=price,
                    amount=gross - off,
                    vat_code=product.vat_code,
                    income_account_id=product.income_account_id,
                    item_id=product.item_id if product.kind == "stock" else None,
                    cost=ZERO,
                    modifiers=chosen.record(),
                    note=restaurant.clean_note(line.note),
                    ingredients=[],
                ),
                used,
                product,
                chosen.modifiers,
            )
        )
    return out


def _spread(priced: list[_Priced], off: Decimal) -> None:
    """Take a sale-wide discount off the lines in proportion; the largest line takes the
    rounding."""
    total = sum((p.line.amount for p in priced), ZERO)
    if off <= 0 or total <= 0:
        return
    shares = [_cents(off * p.line.amount / total) for p in priced]
    largest = max(range(len(priced)), key=lambda i: priced[i].line.amount)
    shares[largest] += off - sum(shares, ZERO)
    for p, share in zip(priced, shares, strict=True):
        p.line.amount -= share


def _vat(db: Session, priced: list[_Priced], on: date) -> None:
    rate = finance.vat_rate_on(db, on)
    for p in priced:
        line = p.line
        if line.vat_code == "standard":
            if rate is None:
                raise Conflict("No VAT rate is set for today. Ask Finance to add one.")
            line.vat, line.vat_rate = common.vat_in(line.amount, rate), rate
        else:
            line.vat, line.vat_rate = ZERO, ZERO
        line.net = line.amount - line.vat
        line.discount = _cents(line.quantity * line.list_price) - line.amount


def _redeem_points(
    db: Session, text: str, customer: finance.CustomerMatch | None, goods: Decimal
) -> tuple[int, Decimal]:
    """(points, their money) a sale redeems, checked against the balance and the goods."""
    if not text.strip() or text.strip() == "0":
        return 0, ZERO
    settings = common.settings(db)
    if not settings.loyalty_on:
        raise ValidationFailed(field_errors={"points": "Loyalty points are switched off."})
    if customer is None:
        raise ValidationFailed(
            field_errors={"points": "Choose the customer whose points these are."}
        )
    if not text.strip().isdigit():
        raise ValidationFailed(field_errors={"points": "Enter whole points."})
    points = int(text.strip())
    held = loyalty.balance(db, customer.id)
    if points > held:
        raise ValidationFailed(field_errors={"points": f"{customer.name} has {held} points."})
    money = _cents(points * settings.loyalty_point_value)
    if money > goods:
        raise ValidationFailed(field_errors={"points": "That's worth more than the goods."})
    return points, money


@dataclass(frozen=True, slots=True)
class _Tendered:
    tender: Tender
    amount: Decimal
    reference: str | None


def _payments(
    db: Session, payments: list[PaymentInput], total: Decimal, *, order_type: str = "counter"
) -> tuple[list[_Tendered], Decimal]:
    """Check what was tendered against the total. Returns the payments and the change."""
    out: list[_Tendered] = []
    errors: dict[str, str] = {}
    for i, p in enumerate(payments):
        key = f"payment_{i}"
        tender = _get(db, Tender, p.tender_id)
        amount = common.parse_money(p.amount, key, errors)
        if tender is None or not tender.is_active:
            errors[key] = "Choose a way to pay."
            continue
        if amount is None or amount <= 0:
            errors[key] = f"Enter the {tender.name.lower()} amount."
            continue
        reference = " ".join(p.reference.split())[:60]
        if tender.kind in REFERENCED and not reference:
            errors[key] = f"Enter the {tender.name.lower()} reference."
            continue
        out.append(_Tendered(tender, amount, reference or None))
    if errors:
        raise ValidationFailed(field_errors=errors)
    if not out:
        raise ValidationFailed(field_errors={"payments": "Take a payment first."})
    paid = sum((t.amount for t in out), ZERO)
    cash = sum((t.amount for t in out if t.tender.kind == "cash"), ZERO)
    if paid < total:
        raise ValidationFailed(field_errors={"payments": f"{total - paid:,.2f} is still to pay."})
    change = paid - total
    if change > cash:
        raise ValidationFailed(
            field_errors={"payments": "Only cash gives change. Lower the card or transfer amount."}
        )
    _platform_tenders(order_type, out)
    return out, change


def _tab_lines(data: SaleInput, order_lines: list[OrderLine]) -> list[LineInput]:
    """A tab's lines as the till pays them: products, quantities and options from the tab,
    approvals from the till."""
    sent = {x.order_line_id: x for x in data.lines if x.order_line_id}
    if any(not x.order_line_id for x in data.lines):
        raise ValidationFailed(field_errors={"lines": "Add new items to the tab, then pay it."})
    out = []
    for line in order_lines:
        client = sent.get(str(line.id))
        out.append(
            LineInput(
                product_id=str(line.product_id),
                quantity=str(line.quantity),
                override_approval=client.override_approval if client else "",
                discount_approval=client.discount_approval if client else "",
                modifiers=[str(m) for m in line.modifiers],
                note=line.note or "",
                order_line_id=str(line.id),
            )
        )
    return out


def complete_sale(db: Session, actor: Actor, register_id: uuid.UUID, data: SaleInput) -> Completed:
    """Record a paid sale: price it at the branch with its options and any approved
    overrides, discounts and redeemed points, add the branch's charges, take stock out at
    cost (recipes as far as there is stock, the rest listed short), number it, give the
    customer their points, and send kitchen items to the kitchen. Paying a tab closes it.
    A sale sent twice (the same client reference) returns the first."""
    ref = common.uuid_or_none(data.client_ref)
    if ref is None:
        raise ValidationFailed(field_errors={"form": "The till sent a sale without its reference."})
    existing = db.scalars(select(Sale).where(Sale.client_ref == ref)).first()
    if existing is not None:
        if existing.cashier_id != actor.user_id:
            raise NotFound()
        return Completed(existing.id, existing.number, existing.change_given, repeated=True)
    register, shift = _shift_for_selling(db, actor, register_id)
    customer = _customer(db, data.customer_id, phone=data.contact_phone)
    order, order_type, wanted_lines = _what_is_sold(db, register, data)
    today = clock.today()
    priced = _priced_lines(db, register, shift, wanted_lines)
    goods = sum((p.line.amount for p in priced), ZERO)
    sale_used: list[tuple[Approval, Decimal]] = []
    if data.sale_discount_approval:
        row = approvals.take(db, data.sale_discount_approval, kind="sale_discount", shift=shift)
        off = _off(row.basis, row.value, goods)
        _spread(priced, off)
        sale_used.append((row, off))
    points, points_money = _redeem_points(
        db, data.redeem_points, customer, sum((p.line.amount for p in priced), ZERO)
    )
    _spread(priced, points_money)
    _vat(db, priced, today)
    lines = [p.line for p in priced]
    goods = sum((x.amount for x in lines), ZERO)
    extra = restaurant.charges(db, register.branch_id, order_type, goods, today)
    ship = _shipping(db, register, data, order_type=order_type, goods=goods, on=today)
    total = goods + extra.total + ship.fee
    tendered, change = _payments(db, data.payments, total, order_type=order_type)
    settings = common.settings(db)
    now = clock.now()
    sale = Sale(
        number=numbering.next_number(db, SEQUENCE),
        client_ref=ref,
        order_type=order_type,
        shift_id=shift.id,
        register_id=register.id,
        branch_id=register.branch_id,
        customer_id=customer.id if customer else None,
        cashier_id=actor.user_id,
        sold_at=now,
        total=total,
        vat=sum((x.vat for x in lines), ZERO) + extra.service_charge_vat + ship.vat,
        net=total - sum((x.vat for x in lines), ZERO) - extra.service_charge_vat - ship.vat,
        paid=total + change,
        change_given=change,
        discount=sum((x.discount for x in lines), ZERO),
        points_redeemed=points,
        points_earned=loyalty.points_for(settings, goods) if customer else 0,
        service_charge=extra.service_charge,
        service_charge_vat=extra.service_charge_vat,
        consumption_tax=extra.consumption_tax,
        delivery_fee=ship.fee,
        delivery_fee_vat=ship.vat,
        zone_id=ship.zone.id if ship.zone else None,
        delivery_address=" ".join(data.delivery_address.split())[:300] or None,
        contact_name=" ".join(data.contact_name.split())[:120] or None,
        contact_phone=data.contact_phone.strip()[:30] or None,
        platform_ref=" ".join(data.platform_ref.split())[:60] or None,
    )
    db.add(sale)
    db.flush()
    for line in lines:
        line.sale_id = sale.id
        db.add(line)
    db.flush()
    _take_stock(db, actor, sale, priced, register=register, on=today)
    for t in tendered:
        db.add(
            Payment(
                sale_id=sale.id,
                shift_id=shift.id,
                tender_id=t.tender.id,
                kind=t.tender.kind,
                amount=t.amount,
                reference=t.reference,
            )
        )
    for row, amount in [u for p in priced for u in p.used] + sale_used:
        approvals.use(row, amount=amount, sale_id=sale.id)
    if customer is not None:
        _points(db, actor, sale, customer.id, redeemed=(points, points_money), today=today)
    sale.cost = sum((x.cost for x in lines), ZERO)
    if order is not None:
        orders.mark_paid(order, now)
    else:
        order = _kitchen_order(db, actor, sale, priced, today)
    sale.order_id = order.id if order else None
    db.flush()
    common.audit(
        db,
        actor,
        "sale.complete",
        "pos_sale",
        sale.id,
        number=sale.number,
        total=str(total),
        discount=str(sale.discount),
        charges=str(extra.total),
        order_type=order_type,
        tenders=[t.tender.kind for t in tendered],
    )
    return Completed(sale.id, sale.number, change, display_no=order.display_no if order else None)


def _shipping(
    db: Session, register: Register, data: SaleInput, *, order_type: str, goods: Decimal, on: date
) -> delivery.Fee:
    """A delivery's zone fee (refused below the zone's minimum and without an address);
    a platform order needs the platform's order number."""
    if order_type == "platform" and not data.platform_ref.strip():
        raise ValidationFailed(field_errors={"platform_ref": "Enter the platform's order number."})
    if order_type != "delivery":
        return delivery.NO_FEE
    if len(" ".join(data.delivery_address.split())) < 5:
        raise ValidationFailed(field_errors={"delivery_address": "Enter the delivery address."})
    return delivery.fee_for(db, register.branch_id, common.uuid_or_none(data.zone_id), goods, on)


def _platform_tenders(order_type: str, tendered: list[_Tendered]) -> None:
    """A platform order is paid by the platform's tender, and only a platform order is."""
    platform = [t for t in tendered if t.tender.kind == "platform"]
    if order_type == "platform" and len(platform) != len(tendered):
        raise ValidationFailed(
            field_errors={"payments": "A platform order is paid by the platform's tender."}
        )
    if order_type != "platform" and platform:
        raise ValidationFailed(
            field_errors={"payments": "Platform tenders are for platform orders."}
        )


def _customer(db: Session, customer_id: str, *, phone: str = "") -> finance.CustomerMatch | None:
    """The customer picked at the till; or, for a delivery or bot order with a phone, a
    customer who already has that phone (nobody is created)."""
    if not customer_id:
        return delivery.customer_by_phone(db, phone) if phone.strip() else None
    customer = finance.find_customer(db, common.uuid_or_none(customer_id) or uuid.uuid4())
    if customer is None:
        raise ValidationFailed(field_errors={"customer_id": "Choose an active customer."})
    return customer


def _what_is_sold(
    db: Session, register: Register, data: SaleInput
) -> tuple[Order | None, str, list[LineInput]]:
    """A tab being paid (its order, dine-in, its lines), or a quick sale's type and lines."""
    if not data.order_id:
        order_type = data.order_type or "counter"
        if order_type not in QUICK_ORDER_TYPES:
            raise ValidationFailed(field_errors={"order_type": "Choose counter or takeaway."})
        return None, order_type, data.lines
    order_id = common.uuid_or_none(data.order_id)
    if order_id is None:
        raise NotFound()
    order, order_lines = orders.for_payment(db, order_id, register.branch_id)
    return order, order.order_type, _tab_lines(data, order_lines)


def _points(
    db: Session,
    actor: Actor,
    sale: Sale,
    customer_id: uuid.UUID,
    *,
    redeemed: tuple[int, Decimal],
    today: date,
) -> None:
    """Redeem the points used (logged with the approvals) and earn the sale's."""
    points, money = redeemed
    if points:
        loyalty.redeem(db, customer_id, sale.id, points)
        db.add(
            Approval(
                kind="loyalty",
                register_id=sale.register_id,
                branch_id=sale.branch_id,
                shift_id=sale.shift_id,
                basis="points",
                value=Decimal(points),
                amount=money,
                requested_by=actor.user_id,
                sale_id=sale.id,
                used_at=sale.sold_at,
            )
        )
    loyalty.earn(db, customer_id, sale.id, sale.points_earned, today)


def _kitchen_order(
    db: Session, actor: Actor, sale: Sale, priced: list[_Priced], on: date
) -> Order | None:
    """A quick sale with kitchen items gets an order, already paid, whose lines go to the
    kitchen as tickets."""
    if not any(p.product.station_id for p in priced):
        return None
    order = Order(
        branch_id=sale.branch_id,
        order_type=sale.order_type,
        status="paid",
        display_no=orders.next_display_no(db, sale.branch_id, on),
        business_day=on,
        opened_by=actor.user_id,
        opened_at=sale.sold_at,
        closed_at=sale.sold_at,
    )
    db.add(order)
    db.flush()
    for p in priced:
        db.add(
            OrderLine(
                order_id=order.id,
                product_id=p.product.id,
                quantity=p.line.quantity,
                modifiers=[str(m.id) for m in p.extras],
                note=p.line.note,
                added_by=actor.user_id,
                added_at=sale.sold_at,
            )
        )
    db.flush()
    orders.send_pending(db, order)
    return order


def _needs(db: Session, p: _Priced) -> list[tuple[uuid.UUID, Decimal]]:
    """The ingredients a line uses: a recipe's, and any its options add."""
    per: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    if p.product.kind == "recipe":
        for r in db.scalars(select(RecipeLine).where(RecipeLine.product_id == p.product.id)):
            per[r.item_id] += r.quantity
    for m in p.extras:
        if m.item_id and m.item_quantity:
            per[m.item_id] += m.item_quantity
    out = []
    for item_id, each in per.items():
        need = (each * p.line.quantity).quantize(QTY, rounding=ROUND_HALF_UP)
        if need > 0:
            out.append((item_id, need))
    return out


def _take_stock(
    db: Session,
    actor: Actor,
    sale: Sale,
    priced: list[_Priced],
    *,
    register: Register,
    on: date,
    short_ok: bool = False,
) -> None:
    """Stock products leave the till's warehouse at cost, and a short one stops the sale
    (unless `short_ok`: an offline sale already happened, so it's listed short instead).
    Ingredients (recipes and options) are taken as far as there is stock; the rest is a
    shortfall for inventory to resolve (ADR 0037)."""
    link = finance.link()
    source = finance.StockSource("sale", "pos_order", sale.id, sale.number, on, actor.user_id)
    for i, p in enumerate(priced):
        line = p.line
        if line.item_id is not None and short_ok:
            _, line.cost = _take_as_far(
                db, source, f"line_{i}", line.item_id, line.quantity, register, sale, line
            )
        elif line.item_id is not None:
            try:
                line.cost = link.move_out(
                    db,
                    source,
                    finance.StockLine(
                        f"line_{i}", line.item_id, register.warehouse_id, line.quantity
                    ),
                )
            except (ValidationFailed, Conflict) as exc:
                held = link.on_hand(db, line.item_id, register.warehouse_id)
                raise Conflict(
                    f"Not enough {line.description} in stock: {held.normalize():f} on hand."
                ) from exc
        used: list[dict[str, str]] = []
        for j, (item_id, need) in enumerate(_needs(db, p)):
            take, cost = _take_as_far(
                db, source, f"line_{i}_{j}", item_id, need, register, sale, line
            )
            used.append(
                {
                    "item_id": str(item_id),
                    "quantity": f"{need}",
                    "taken": f"{take}",
                    "cost": f"{cost}",
                }
            )
            line.cost += cost
        line.ingredients = used
    db.flush()


def _take_as_far(  # noqa: PLR0917  (one stock movement, fully described)
    db: Session,
    source: finance.StockSource,
    key: str,
    item_id: uuid.UUID,
    need: Decimal,
    register: Register,
    sale: Sale,
    line: SaleLine,
) -> tuple[Decimal, Decimal]:
    """Take what's on hand of `need`, up to all of it, and list the rest as short.
    Returns (taken, its cost)."""
    link = finance.link()
    held = link.on_hand(db, item_id, register.warehouse_id)
    take = min(need, max(held, ZERO)).quantize(QTY, rounding=ROUND_HALF_UP)
    cost = ZERO
    if take > 0:
        try:
            with db.begin_nested():
                cost = link.move_out(
                    db, source, finance.StockLine(key, item_id, register.warehouse_id, take)
                )
        except (ValidationFailed, Conflict):
            take, cost = ZERO, ZERO
    if need > take:
        db.add(
            Shortfall(
                branch_id=sale.branch_id,
                warehouse_id=register.warehouse_id,
                item_id=item_id,
                quantity=need - take,
                sale_id=sale.id,
                sale_line_id=line.id,
            )
        )
    return take, cost


def ingredient_costs(line: SaleLine) -> list[tuple[uuid.UUID, Decimal]]:
    """What a line's ingredients cost, by item."""
    return [
        (uuid.UUID(x["item_id"]), Decimal(x["cost"]))
        for x in (line.ingredients or [])
        if Decimal(x["cost"])
    ]


def main_cost(line: SaleLine) -> Decimal:
    """The cost of a stock product's own item, without any ingredients its options added."""
    return line.cost - sum((c for _, c in ingredient_costs(line)), ZERO)


# ------------------------------------------------------------------ the count


def cash_refunded(db: Session, shift: Shift) -> Decimal:
    """Cash handed back on refunds given on this shift (15c)."""
    return Decimal(
        db.scalar(
            select(func.coalesce(func.sum(RefundPayment.amount), 0)).where(
                RefundPayment.shift_id == shift.id, RefundPayment.kind == "cash"
            )
        )
        or 0
    )


def cash_figures(db: Session, shift: Shift) -> tuple[Decimal, Decimal, Decimal]:
    """(cash taken, change given, expected cash) for a shift: the float, plus cash taken,
    less change given and cash refunded."""
    taken = (
        db.scalar(
            select(func.coalesce(func.sum(Payment.amount), 0)).where(
                Payment.shift_id == shift.id, Payment.kind == "cash"
            )
        )
        or ZERO
    )
    change = (
        db.scalar(
            select(func.coalesce(func.sum(Sale.change_given), 0)).where(Sale.shift_id == shift.id)
        )
        or ZERO
    )
    expected = shift.opening_float + Decimal(taken) - Decimal(change) - cash_refunded(db, shift)
    return Decimal(taken), Decimal(change), expected


def _count(values: dict[str, str]) -> tuple[dict[str, Any], Decimal]:
    errors: dict[str, str] = {}
    count: dict[str, Any] = {}
    total = ZERO
    for note in DENOMINATIONS:
        text = (values.get(str(note)) or "0").strip()
        if not text.isdigit() or int(text) > 100000:
            errors[f"count_{note}"] = "Enter how many, as a whole number."
            continue
        count[str(note)] = int(text)
        total += note * int(text)
    coins = common.parse_money(values.get("coins") or "0", "count_coins", errors)
    if errors:
        raise ValidationFailed(field_errors=errors)
    count["coins"] = str(coins)
    return count, total + (coins or ZERO)


def _locked_shift(db: Session, shift_id: uuid.UUID) -> Shift:
    row = db.scalars(select(Shift).where(Shift.id == shift_id).with_for_update()).first()
    if row is None:
        raise NotFound()
    return row


def submit_count(db: Session, actor: Actor, shift_id: uuid.UUID, values: dict[str, str]) -> str:
    """The cashier's blind count. With no difference the shift posts at once (unless its
    month is closed); any difference waits for a supervisor. Returns the new status."""
    common.require(db, actor, SELL)
    shift = _locked_shift(db, shift_id)
    if shift.cashier_id != actor.user_id:
        raise PermissionDenied("Only the shift's cashier counts its cash.")
    if shift.status not in ("open", "recount"):
        raise Conflict("This shift's count is already in.")
    count, counted = _count(values)
    _, _, expected = cash_figures(db, shift)
    shift.count, shift.counted_cash, shift.expected_cash = count, counted, expected
    shift.counted_at, shift.status = clock.now(), "counted"
    db.flush()
    common.audit(db, actor, "shift.count", "pos_shift", shift.id, counted=str(counted))
    if counted == expected:
        try:
            with db.begin_nested():
                _post(db, actor, shift)
        except Conflict:
            pass  # e.g. a closed month: it waits, and the shift page says why
    return shift.status


def _sod_blocked(db: Session, actor: Actor, shift: Shift) -> bool:
    held = frozenset(engine.load_grants(db, actor.user_id).by_permission)
    return bool(
        sod.violations(
            authz_catalogue.sod_rules(),
            common.SUPERVISE,
            actor.user_id,
            {"created_by": shift.cashier_id},
            held,
        )
    )


def _check_supervisor(db: Session, actor: Actor, shift: Shift) -> None:
    common.require(db, actor, common.SUPERVISE)
    if _sod_blocked(db, actor, shift):
        raise PermissionDenied("Another supervisor accepts the count of your own shift.")
    if not works_at(db, actor, shift.branch_id):
        raise PermissionDenied("Supervisors decide shifts at their own branch.")


def approve(db: Session, actor: Actor, shift_id: uuid.UUID, *, note: str) -> None:
    """Accept a counted shift's difference and post its journal."""
    shift = _locked_shift(db, shift_id)
    _check_supervisor(db, actor, shift)
    if shift.status != "counted":
        raise Conflict("Only a counted shift waiting for approval can be approved.")
    text = " ".join(note.split())
    if shift.counted_cash != shift.expected_cash and len(text) < 5:
        raise ValidationFailed(field_errors={"note": "Say what happened to the difference."})
    shift.note = text or None
    _post(db, actor, shift)


def ask_recount(db: Session, actor: Actor, shift_id: uuid.UUID, *, note: str) -> None:
    """Send a count back to the cashier, once."""
    shift = _locked_shift(db, shift_id)
    _check_supervisor(db, actor, shift)
    if shift.status != "counted":
        raise Conflict("Only a counted shift can go back for a recount.")
    if shift.recounts >= 1:
        raise Conflict("This shift has had its recount. Approve it with a note.")
    shift.status, shift.recounts = "recount", shift.recounts + 1
    shift.note = " ".join(note.split()) or None
    db.flush()
    common.audit(db, actor, "shift.recount", "pos_shift", shift.id, note=shift.note)


# ------------------------------------------------------------------ the shift journal


@dataclass(frozen=True, slots=True)
class JournalLine:
    code: str
    name: str
    centre: uuid.UUID | None
    debit: Decimal
    credit: Decimal


def journal_lines(db: Session, shift: Shift) -> list[JournalLine]:
    """What the shift posts (ADR 0037): each tender's takings, till cash at the count less
    the float, any over or short, income by account and the till's cost centre, VAT, and
    cost of sales against inventory."""
    register = _register(db, shift.register_id)
    settings = common.settings(db)
    branch = db.get(BranchSettings, shift.branch_id)
    accounts = {a.id: a for a in finance.all_accounts(db)}
    net: dict[tuple[uuid.UUID, uuid.UUID | None], Decimal] = defaultdict(lambda: ZERO)  # debit +
    for account_id, amount in db.execute(
        select(Tender.account_id, func.sum(Payment.amount))
        .join(Tender, Tender.id == Payment.tender_id)
        .where(Payment.shift_id == shift.id, Payment.kind != "cash")
        .group_by(Tender.account_id)
    ).all():
        if account_id is not None:  # every tender but cash names one
            net[(account_id, None)] += Decimal(amount)
    counted = shift.counted_cash if shift.counted_cash is not None else ZERO
    expected = shift.expected_cash if shift.expected_cash is not None else ZERO
    if branch is not None:
        net[(branch.cash_account_id, None)] += counted - shift.opening_float
    net[(settings.over_short_account_id, None)] += expected - counted
    sales = select(Sale.id).where(Sale.shift_id == shift.id)
    vat_total = ZERO
    stock = _Stock(db, net)
    for line in db.scalars(select(SaleLine).where(SaleLine.sale_id.in_(sales))):
        net[(line.income_account_id, register.cost_centre_id)] -= line.net
        vat_total += line.vat
        if line.item_id:
            stock.out(line.item_id, main_cost(line))
        for item_id, cost in ingredient_costs(line):
            stock.out(item_id, cost)
    service, service_vat, consumption = (
        Decimal(x)
        for x in db.execute(
            select(
                func.coalesce(func.sum(Sale.service_charge), 0),
                func.coalesce(func.sum(Sale.service_charge_vat), 0),
                func.coalesce(func.sum(Sale.consumption_tax), 0),
            ).where(Sale.shift_id == shift.id)
        ).one()
    )
    net[(settings.service_charge_account_id, register.cost_centre_id)] -= service - service_vat
    vat_total += service_vat
    net[(settings.consumption_tax_account_id, None)] -= consumption
    fees, fees_vat = (
        Decimal(x)
        for x in db.execute(
            select(
                func.coalesce(func.sum(Sale.delivery_fee), 0),
                func.coalesce(func.sum(Sale.delivery_fee_vat), 0),
            ).where(Sale.shift_id == shift.id)
        ).one()
    )
    net[(settings.delivery_fee_account_id, register.cost_centre_id)] -= fees - fees_vat
    vat_total += fees_vat
    vat_total -= _refunds_into(db, shift, net, settings)
    vat_code = finance.vat_output_code(db)
    vat_account = next(a for a in accounts.values() if a.code == vat_code)
    net[(vat_account.id, None)] -= vat_total
    out = [
        JournalLine(
            accounts[account].code,
            accounts[account].name,
            centre,
            amount if amount > 0 else ZERO,
            -amount if amount < 0 else ZERO,
        )
        for (account, centre), amount in net.items()
        if amount
    ]
    return sorted(out, key=lambda x: (x.credit > 0, x.code))


class _Stock:
    """Cost of sales against inventory, by each item's accounts."""

    def __init__(self, db: Session, net: dict[tuple[uuid.UUID, uuid.UUID | None], Decimal]):
        self.db, self.net = db, net
        self.items: dict[uuid.UUID, finance.StockItem] = {}

    def _item(self, item_id: uuid.UUID) -> finance.StockItem:
        if item_id not in self.items:
            item = finance.link().item(self.db, item_id)
            assert item is not None  # noqa: S101  (a stock line names a real item)
            self.items[item_id] = item
        return self.items[item_id]

    def out(self, item_id: uuid.UUID, cost: Decimal) -> None:
        if cost:
            item = self._item(item_id)
            self.net[(item.cogs_account_id, None)] += cost
            self.net[(item.inventory_account_id, None)] -= cost


def _refunds_into(
    db: Session,
    shift: Shift,
    net: dict[tuple[uuid.UUID, uuid.UUID | None], Decimal],
    settings: Any,
) -> Decimal:
    """Refunds given on the shift, the sale's journal the other way round: income and VAT
    back (debit), non-cash tenders paid out (credit; cash is in the count), and restocked
    stock back into inventory at the cost it went out at. Returns the VAT refunded."""
    for account_id, amount in db.execute(
        select(Tender.account_id, func.sum(RefundPayment.amount))
        .join(Tender, Tender.id == RefundPayment.tender_id)
        .where(RefundPayment.shift_id == shift.id, RefundPayment.kind != "cash")
        .group_by(Tender.account_id)
    ).all():
        if account_id is not None:
            net[(account_id, None)] -= Decimal(amount)
    vat = ZERO
    rows = db.execute(
        select(RefundLine, SaleLine, Register.cost_centre_id)
        .join(Refund, Refund.id == RefundLine.refund_id)
        .join(SaleLine, SaleLine.id == RefundLine.sale_line_id)
        .join(Sale, Sale.id == SaleLine.sale_id)
        .join(Register, Register.id == Sale.register_id)
        .where(Refund.shift_id == shift.id)
    ).all()
    stock = _Stock(db, net)
    for back, line, centre in rows:
        net[(line.income_account_id, centre)] += back.net
        vat += back.vat
        if back.restock and line.item_id:
            stock.out(line.item_id, -back.cost)
    for refund, centre in db.execute(
        select(Refund, Register.cost_centre_id)
        .join(Sale, Sale.id == Refund.sale_id)
        .join(Register, Register.id == Sale.register_id)
        .where(Refund.shift_id == shift.id)
    ).all():
        net[(settings.service_charge_account_id, centre)] += (
            refund.service_charge - refund.service_charge_vat
        )
        vat += refund.service_charge_vat
        net[(settings.consumption_tax_account_id, None)] += refund.consumption_tax
        net[(settings.delivery_fee_account_id, centre)] += (
            refund.delivery_fee - refund.delivery_fee_vat
        )
        vat += refund.delivery_fee_vat
    return vat


def _post(db: Session, actor: Actor, shift: Shift) -> None:
    register = _register(db, shift.register_id)
    lines = journal_lines(db, shift)
    if lines:
        journal = finance.post_document_journal(
            db,
            source_id=shift.id,
            journal_date=shift.business_day,
            memo=f"POS shift {register.code}, {shift.business_day:%d %b %Y}",
            lines=[(x.code, x.centre, x.debit, x.credit) for x in lines],
            poster=actor.user_id,
            source="pos",
        )
        shift.journal_id = journal.id
        link = finance.link()
        for sale_id in db.scalars(select(Sale.id).where(Sale.shift_id == shift.id)):
            link.set_journal(db, "pos_order", sale_id, journal.id)
        for refund_id in db.scalars(select(Refund.id).where(Refund.shift_id == shift.id)):
            link.set_journal(db, "pos_refund", refund_id, journal.id)
    shift.status, shift.decided_by, shift.decided_at = "posted", actor.user_id, clock.now()
    db.flush()
    common.audit(
        db,
        actor,
        "shift.post",
        "pos_shift",
        shift.id,
        expected=str(shift.expected_cash),
        counted=str(shift.counted_cash),
        note=shift.note,
    )


# ------------------------------------------------------------------ views


@dataclass(frozen=True, slots=True)
class ShiftRow:
    shift: Shift
    register: str
    cashier: str
    sales: int
    takings: Decimal

    @property
    def difference(self) -> Decimal | None:
        s = self.shift
        if s.counted_cash is None or s.expected_cash is None or s.status in ("open", "recount"):
            return None
        return s.counted_cash - s.expected_cash


def _can_see_branch(db: Session, actor: Actor, branch_id: uuid.UUID) -> bool:
    return any_branch(db, actor) or home_branch(db, actor) == branch_id


def shifts(db: Session, actor: Actor, *, limit: int = 100) -> list[ShiftRow]:
    """Shifts the actor may see: everyone's with reports (a supervisor's own branch), else
    their own."""
    if not common.can(db, actor, REPORTS):
        common.require(db, actor, SELL)
    query = select(Shift).order_by(Shift.opened_at.desc()).limit(limit)
    if common.can(db, actor, REPORTS):
        if not any_branch(db, actor) and not wide_reader(db, actor):
            query = query.where(Shift.branch_id == home_branch(db, actor))
    else:
        query = query.where(Shift.cashier_id == actor.user_id)
    rows = list(db.scalars(query))
    totals = dict(
        db.execute(
            select(Sale.shift_id, func.count())
            .where(Sale.shift_id.in_([s.id for s in rows]))
            .group_by(Sale.shift_id)
        ).all()
    )
    money = dict(
        db.execute(
            select(Sale.shift_id, func.coalesce(func.sum(Sale.total), 0))
            .where(Sale.shift_id.in_([s.id for s in rows]))
            .group_by(Sale.shift_id)
        ).all()
    )
    codes = {r.id: r.code for r in db.scalars(select(Register))}
    who = names(db, {s.cashier_id for s in rows})
    return [
        ShiftRow(
            s,
            codes.get(s.register_id, ""),
            who.get(s.cashier_id, ""),
            totals.get(s.id, 0),
            Decimal(money.get(s.id, 0)),
        )
        for s in rows
    ]


def wide_reader(db: Session, actor: Actor) -> bool:
    """Finance Managers, Directors and Auditors read every branch: anyone with reports who
    doesn't supervise a till."""
    return not common.can(db, actor, common.SUPERVISE)


@dataclass(frozen=True, slots=True)
class TenderTotal:
    name: str
    amount: Decimal


@dataclass
class ShiftView:
    shift: Shift
    register: Register
    branch: str
    cashier: str
    decided_by: str | None
    sales: int
    takings: Decimal
    cash_taken: Decimal
    change_given: Decimal
    expected: Decimal
    tenders: list[TenderTotal] = field(default_factory=list)
    cash_refunded: Decimal = ZERO
    journal: list[JournalLine] = field(default_factory=list)
    journal_number: str | None = None
    can_decide: bool = False
    decide_blocked: str | None = None
    can_count: bool = False
    show_expected: bool = True

    @property
    def difference(self) -> Decimal | None:
        if self.shift.counted_cash is None:
            return None
        return self.shift.counted_cash - self.expected


def _visible_shift(db: Session, actor: Actor, shift_id: uuid.UUID) -> Shift:
    shift = db.get(Shift, shift_id)
    if shift is None:
        raise NotFound()
    if shift.cashier_id == actor.user_id and common.can(db, actor, SELL):
        return shift
    common.require(db, actor, REPORTS)
    if not wide_reader(db, actor) and not _can_see_branch(db, actor, shift.branch_id):
        raise NotFound()
    return shift


def shift_view(db: Session, actor: Actor, shift_id: uuid.UUID) -> ShiftView:
    shift = _visible_shift(db, actor, shift_id)
    register = _register(db, shift.register_id)
    branch = db.get(Branch, shift.branch_id)
    taken, change, expected = cash_figures(db, shift)
    if shift.expected_cash is not None and shift.status == "posted":
        expected = shift.expected_cash
    count, takings = db.execute(
        select(func.count(), func.coalesce(func.sum(Sale.total), 0)).where(
            Sale.shift_id == shift.id
        )
    ).one()
    tenders = [
        TenderTotal(name, Decimal(amount))
        for name, amount in db.execute(
            select(Tender.name, func.sum(Payment.amount))
            .join(Tender, Tender.id == Payment.tender_id)
            .where(Payment.shift_id == shift.id)
            .group_by(Tender.name, Tender.position)
            .order_by(Tender.position)
        ).all()
    ]
    who = names(db, {shift.cashier_id, shift.decided_by})
    view = ShiftView(
        shift=shift,
        register=register,
        branch=branch.name if branch else "",
        cashier=who.get(shift.cashier_id, ""),
        decided_by=who.get(shift.decided_by) if shift.decided_by else None,
        sales=count,
        takings=Decimal(takings),
        cash_taken=taken,
        change_given=change,
        expected=expected,
        tenders=tenders,
        journal=journal_lines(db, shift) if shift.status in ("counted", "posted") else [],
        cash_refunded=cash_refunded(db, shift),
    )
    if shift.journal_id:
        view.journal_number = finance.statuses(db, "pos", [shift.id]).get(shift.id, ("", None))[1]
    mine = shift.cashier_id == actor.user_id
    view.can_count = mine and shift.status in ("open", "recount")
    view.show_expected = not (mine and shift.status in ("open", "recount"))
    if shift.status == "counted" and common.can(db, actor, common.SUPERVISE):
        if _sod_blocked(db, actor, shift):
            view.decide_blocked = "You can't approve your own shift."
        elif not works_at(db, actor, shift.branch_id):
            view.decide_blocked = "Supervisors decide shifts at their own branch."
        else:
            view.can_decide = True
    return view


@dataclass(frozen=True, slots=True)
class SaleRow:
    sale: Sale
    register: str
    cashier: str
    customer: str | None
    items: Decimal
    tenders: str


@dataclass(frozen=True, slots=True)
class SaleFilters:
    q: str = ""
    branch_id: uuid.UUID | None = None
    register_id: uuid.UUID | None = None
    day: date | None = None


def sales(db: Session, actor: Actor, filters: SaleFilters, *, limit: int = 200) -> list[SaleRow]:
    """Sales the actor may see: reports by branch, or a cashier's own."""
    query = select(Sale).order_by(Sale.sold_at.desc()).limit(limit)
    if common.can(db, actor, REPORTS):
        if not wide_reader(db, actor) and not any_branch(db, actor):
            query = query.where(Sale.branch_id == home_branch(db, actor))
    else:
        common.require(db, actor, SELL)
        query = query.where(Sale.cashier_id == actor.user_id)
    if filters.q.strip():
        query = query.where(Sale.number.ilike(f"%{filters.q.strip()}%"))
    if filters.branch_id:
        query = query.where(Sale.branch_id == filters.branch_id)
    if filters.register_id:
        query = query.where(Sale.register_id == filters.register_id)
    if filters.day:
        start = datetime.combine(filters.day, time.min, ZoneInfo(get_settings().timezone))
        query = query.where(Sale.sold_at >= start, Sale.sold_at < start + timedelta(days=1))
    rows = list(db.scalars(query))
    ids = [s.id for s in rows]
    items = dict(
        db.execute(
            select(SaleLine.sale_id, func.sum(SaleLine.quantity))
            .where(SaleLine.sale_id.in_(ids))
            .group_by(SaleLine.sale_id)
        ).all()
    )
    paid: dict[uuid.UUID, list[str]] = defaultdict(list)
    for sale_id, name in db.execute(
        select(Payment.sale_id, Tender.name)
        .join(Tender, Tender.id == Payment.tender_id)
        .where(Payment.sale_id.in_(ids))
        .order_by(Tender.position)
    ).all():
        if name not in paid[sale_id]:
            paid[sale_id].append(name)
    codes = {r.id: r.code for r in db.scalars(select(Register))}
    who = names(db, {s.cashier_id for s in rows})
    customers = finance.customer_names(db, {s.customer_id for s in rows if s.customer_id})
    return [
        SaleRow(
            s,
            codes.get(s.register_id, ""),
            who.get(s.cashier_id, ""),
            customers.get(s.customer_id) if s.customer_id else None,
            Decimal(items.get(s.id, 0)),
            ", ".join(paid[s.id]),
        )
        for s in rows
    ]


@dataclass
class SaleView:
    sale: Sale
    register: Register
    branch: str
    cashier: str
    customer: finance.CustomerMatch | None
    lines: list[SaleLine]
    payments: list[tuple[str, Payment]]
    shift: Shift
    warehouse: str
    order_label: str | None = None  # "Order #12, Table T4" (15d)
    shortfalls: list[Shortfall] = field(default_factory=list)


def _order_label(db: Session, order_id: uuid.UUID | None) -> str | None:
    order = db.get(Order, order_id) if order_id else None
    if order is None:
        return None
    table = db.get(DiningTable, order.table_id) if order.table_id else None
    where = f"Table {table.name}" if table else common.ORDER_TYPE_LABELS[order.order_type]
    return f"Order #{order.display_no}, {where}"


def sale_view(db: Session, actor: Actor, sale_id: uuid.UUID) -> SaleView:
    sale = db.get(Sale, sale_id)
    if sale is None:
        raise NotFound()
    if sale.cashier_id != actor.user_id:
        common.require(db, actor, REPORTS)
        if not wide_reader(db, actor) and not _can_see_branch(db, actor, sale.branch_id):
            raise NotFound()
    else:
        common.require(db, actor, SELL)
    register = _register(db, sale.register_id)
    branch = db.get(Branch, sale.branch_id)
    shift = db.get(Shift, sale.shift_id)
    assert shift is not None  # noqa: S101  (foreign key)
    tender_names = {t.id: t.name for t in db.scalars(select(Tender))}
    return SaleView(
        sale=sale,
        register=register,
        branch=branch.name if branch else "",
        cashier=names(db, {sale.cashier_id}).get(sale.cashier_id, ""),
        customer=finance.find_customer(db, sale.customer_id) if sale.customer_id else None,
        lines=list(
            db.scalars(
                select(SaleLine).where(SaleLine.sale_id == sale.id).order_by(SaleLine.position)
            )
        ),
        payments=[
            (tender_names.get(p.tender_id, ""), p)
            for p in db.scalars(select(Payment).where(Payment.sale_id == sale.id))
        ],
        shift=shift,
        warehouse=dict(finance.link().warehouses(db)).get(register.warehouse_id, ""),
        order_label=_order_label(db, sale.order_id),
        shortfalls=list(db.scalars(select(Shortfall).where(Shortfall.sale_id == sale.id))),
    )
