"""Refunds (ADR 0037, stage 15c). Money goes back on a completed sale, a whole sale or
chosen lines, by the tenders the customer paid with, approved by a supervisor's PIN.
Stock products go back to the till's warehouse at the cost they went out at unless marked
not returned; recipe items never go back. Loyalty points the sale earned come back too.
A refund posts with the open shift of whoever gives it."""

import uuid
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import clock, numbering
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.identity.schemas import Actor
from app.modules.finance import service as finance
from app.modules.pos import approvals, common, loyalty, selling
from app.modules.pos.models import (
    Payment,
    Product,
    Refund,
    RefundLine,
    RefundPayment,
    Register,
    Sale,
    SaleLine,
    Shift,
    Tender,
)

SEQUENCE = "pos_refund"
ZERO = common.ZERO


def _cents(value: Decimal) -> Decimal:
    return value.quantize(common.CENT, rounding=ROUND_HALF_UP)


# ------------------------------------------------------------------ what can come back


@dataclass(frozen=True, slots=True)
class LineLeft:
    line: SaleLine
    kind: str  # stock, recipe, service
    refunded: Decimal  # quantity already refunded
    amount_left: Decimal
    vat_left: Decimal
    cost_left: Decimal

    @property
    def quantity_left(self) -> Decimal:
        return self.line.quantity - self.refunded


@dataclass(frozen=True, slots=True)
class TenderLeft:
    tender: Tender
    paid: Decimal  # what the customer gave by it (cash less change)
    left: Decimal  # what can still go back by it
    references: list[str]


@dataclass
class Refundable:
    sale: Sale
    lines: list[LineLeft] = field(default_factory=list)
    tenders: list[TenderLeft] = field(default_factory=list)


def refundable(db: Session, sale: Sale) -> Refundable:
    lines = list(
        db.scalars(select(SaleLine).where(SaleLine.sale_id == sale.id).order_by(SaleLine.position))
    )
    done: dict[uuid.UUID, tuple[Decimal, Decimal, Decimal, Decimal]] = {
        line_id: (Decimal(q), Decimal(a), Decimal(v), Decimal(c))
        for line_id, q, a, v, c in db.execute(
            select(
                RefundLine.sale_line_id,
                func.sum(RefundLine.quantity),
                func.sum(RefundLine.amount),
                func.sum(RefundLine.vat),
                func.sum(RefundLine.cost),
            )
            .where(RefundLine.sale_line_id.in_([x.id for x in lines]))
            .group_by(RefundLine.sale_line_id)
        ).all()
    }
    kinds = dict(
        db.execute(
            select(Product.id, Product.kind).where(Product.id.in_([x.product_id for x in lines]))
        ).all()
    )
    left = []
    for x in lines:
        q, a, v, c = done.get(x.id, (ZERO, ZERO, ZERO, ZERO))
        left.append(
            LineLeft(
                x,
                kinds.get(x.product_id, "service"),
                q,
                x.amount - a,
                x.vat - v,
                selling.main_cost(x) - c,
            )
        )
    paid: dict[uuid.UUID, Decimal] = {}
    refs: dict[uuid.UUID, list[str]] = {}
    for p in db.scalars(select(Payment).where(Payment.sale_id == sale.id)):
        paid[p.tender_id] = paid.get(p.tender_id, ZERO) + p.amount
        if p.reference:
            refs.setdefault(p.tender_id, []).append(p.reference)
    back = dict(
        db.execute(
            select(RefundPayment.tender_id, func.sum(RefundPayment.amount))
            .join(Refund, Refund.id == RefundPayment.refund_id)
            .where(Refund.sale_id == sale.id)
            .group_by(RefundPayment.tender_id)
        ).all()
    )
    tenders = []
    for tender in db.scalars(
        select(Tender).where(Tender.id.in_(list(paid))).order_by(Tender.position)
    ):
        given = paid[tender.id] - (sale.change_given if tender.kind == "cash" else ZERO)
        tenders.append(
            TenderLeft(
                tender, given, given - Decimal(back.get(tender.id, 0)), refs.get(tender.id, [])
            )
        )
    return Refundable(sale, left, tenders)


# ------------------------------------------------------------------ giving a refund


@dataclass(frozen=True, slots=True)
class LineBack:
    sale_line_id: str
    quantity: str
    restock: bool = True


@dataclass(frozen=True, slots=True)
class MoneyBack:
    tender_id: str
    amount: str
    reference: str = ""


@dataclass(frozen=True, slots=True)
class RefundInput:
    lines: list[LineBack]
    payments: list[MoneyBack]
    approval_id: str


def _share(whole: Decimal, part: Decimal, of: Decimal, *, last: bool, left: Decimal) -> Decimal:
    """The part of a line's money for part of its quantity; the last units take what's left."""
    return left if last else _cents(whole * part / of)


def _lines_back(
    db: Session, can: Refundable, wanted: list[LineBack]
) -> list[tuple[LineLeft, RefundLine]]:
    by_id = {str(x.line.id): x for x in can.lines}
    out: list[tuple[LineLeft, RefundLine]] = []
    errors: dict[str, str] = {}
    for w in wanted:
        x = by_id.get(w.sale_line_id)
        if x is None:
            continue
        text = w.quantity.strip() or "0"
        try:
            quantity = Decimal(text)
        except ArithmeticError:
            quantity = Decimal(-1)
        if quantity == 0:
            continue
        key = f"line_{x.line.id}"
        if not quantity.is_finite() or quantity < 0 or quantity > x.quantity_left:
            errors[key] = (
                f"Up to {x.quantity_left.normalize():f} of {x.line.description} can come back."
            )
            continue
        last = quantity == x.quantity_left
        amount = _share(x.line.amount, quantity, x.line.quantity, last=last, left=x.amount_left)
        vat = _share(x.line.vat, quantity, x.line.quantity, last=last, left=x.vat_left)
        restock = bool(w.restock and x.kind == "stock" and x.line.item_id)
        cost = (
            _share(
                selling.main_cost(x.line), quantity, x.line.quantity, last=last, left=x.cost_left
            )
            if restock
            else ZERO
        )
        out.append(
            (
                x,
                RefundLine(
                    sale_line_id=x.line.id,
                    quantity=quantity,
                    amount=amount,
                    vat=vat,
                    net=amount - vat,
                    restock=restock,
                    cost=cost,
                ),
            )
        )
    if errors:
        raise ValidationFailed(field_errors=errors)
    if not out:
        raise ValidationFailed(field_errors={"lines": "Choose what's coming back."})
    return out


def _money_back(
    db: Session, can: Refundable, wanted: list[MoneyBack], total: Decimal
) -> list[tuple[Tender, Decimal, str | None]]:
    by_id = {str(t.tender.id): t for t in can.tenders}
    out = []
    errors: dict[str, str] = {}
    for w in wanted:
        t = by_id.get(w.tender_id)
        key = f"payment_{w.tender_id}"
        amount = common.parse_money(w.amount, key, errors, blank=True)
        if t is None or amount is None or amount == 0:
            continue
        if amount > t.left:
            errors[key] = f"At most {t.left:,.2f} can go back by {t.tender.name.lower()}."
            continue
        reference = " ".join(w.reference.split())[:60] or None
        if t.tender.kind in selling.REFERENCED and reference is None:
            errors[key] = f"Enter the {t.tender.name.lower()} refund reference."
            continue
        out.append((t.tender, amount, reference))
    if errors:
        raise ValidationFailed(field_errors=errors)
    given = sum((a for _, a, _ in out), ZERO)
    if given != total:
        raise ValidationFailed(
            field_errors={
                "payments": f"The money going back ({given:,.2f}) must come to the refund "
                f"({total:,.2f})."
            }
        )
    return out


@dataclass(frozen=True, slots=True)
class ChargesBack:
    service_charge: Decimal = ZERO
    service_charge_vat: Decimal = ZERO
    consumption_tax: Decimal = ZERO
    delivery_fee: Decimal = ZERO  # 15f
    delivery_fee_vat: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return self.service_charge + self.consumption_tax + self.delivery_fee

    @property
    def vat(self) -> Decimal:
        return self.service_charge_vat + self.delivery_fee_vat


def _every(can: Refundable, lines: list[tuple[LineLeft, RefundLine]]) -> bool:
    """Whether these lines bring back everything left on the sale."""
    return all(
        x.quantity_left == sum((r.quantity for y, r in lines if y is x), ZERO)
        for x in can.lines
        if x.quantity_left > 0
    )


def _charges_back(
    db: Session, sale: Sale, can: Refundable, lines: list[tuple[LineLeft, RefundLine]]
) -> ChargesBack:
    """The service charge, consumption tax and delivery fee come back in proportion to the
    goods; the last refund takes what's left of them (15d, 15f)."""
    whole = (
        sale.service_charge,
        sale.service_charge_vat,
        sale.consumption_tax,
        sale.delivery_fee,
        sale.delivery_fee_vat,
    )
    if not any(whole):
        return ChargesBack()
    before = db.execute(
        select(
            func.coalesce(func.sum(Refund.service_charge), 0),
            func.coalesce(func.sum(Refund.service_charge_vat), 0),
            func.coalesce(func.sum(Refund.consumption_tax), 0),
            func.coalesce(func.sum(Refund.delivery_fee), 0),
            func.coalesce(func.sum(Refund.delivery_fee_vat), 0),
        ).where(Refund.sale_id == sale.id)
    ).one()
    left = tuple(w - Decimal(b) for w, b in zip(whole, before, strict=True))
    if _every(can, lines):
        return ChargesBack(*left)
    goods = sum((x.line.amount for x in can.lines), ZERO)
    back = sum((r.amount for _, r in lines), ZERO)
    if goods <= 0:
        return ChargesBack()
    shares = [
        min(_cents(amount * back / goods), rest) for amount, rest in zip(whole, left, strict=True)
    ]
    return ChargesBack(*shares)


def check(
    db: Session, actor: Actor, sale_id: uuid.UUID, lines: list[LineBack], money: list[MoneyBack]
) -> Decimal:
    """Check what's coming back and how the money goes, before a supervisor is asked.
    Returns the refund's total."""
    common.require(db, actor, selling.SELL)
    sale = db.get(Sale, sale_id)
    if sale is None:
        raise NotFound()
    if sale.status == "refunded":
        raise Conflict("This sale has been refunded in full.")
    can = refundable(db, sale)
    back = _lines_back(db, can, lines)
    total = sum((r.amount for _, r in back), ZERO) + _charges_back(db, sale, can, back).total
    _money_back(db, can, money, total)
    return total


def refund(db: Session, actor: Actor, sale_id: uuid.UUID, data: RefundInput) -> Refund:
    """Give a refund approved by a supervisor (the approval comes from `approvals.request`
    with kind "refund", asked from the actor's open shift)."""
    common.require(db, actor, selling.SELL)
    sale = db.scalars(select(Sale).where(Sale.id == sale_id).with_for_update()).first()
    if sale is None:
        raise NotFound()
    shift = selling.my_shift(db, actor)
    if shift is None or shift.status != "open":
        raise Conflict("Open a shift first: the refund comes out of your drawer.")
    if not selling.works_at(db, actor, sale.branch_id):
        raise Conflict("Refund a sale at the branch it was made at.")
    if sale.status == "refunded":
        raise Conflict("This sale has been refunded in full.")
    approval = approvals.take(db, data.approval_id, kind="refund", shift=shift)
    can = refundable(db, sale)
    lines = _lines_back(db, can, data.lines)
    goods_back = sum((r.amount for _, r in lines), ZERO)
    charges = _charges_back(db, sale, can, lines)
    total = goods_back + charges.total
    money = _money_back(db, can, data.payments, total)
    register = db.get(Register, sale.register_id)
    assert register is not None  # noqa: S101  (foreign key)
    row = Refund(
        number=numbering.next_number(db, SEQUENCE),
        sale_id=sale.id,
        shift_id=shift.id,
        register_id=shift.register_id,
        branch_id=sale.branch_id,
        total=total,
        vat=sum((r.vat for _, r in lines), ZERO) + charges.vat,
        net=sum((r.net for _, r in lines), ZERO) + charges.total - charges.vat,
        cost_back=sum((r.cost for _, r in lines), ZERO),
        service_charge=charges.service_charge,
        service_charge_vat=charges.service_charge_vat,
        consumption_tax=charges.consumption_tax,
        delivery_fee=charges.delivery_fee,
        delivery_fee_vat=charges.delivery_fee_vat,
        reason=approval.reason or "",
        created_by=actor.user_id,
        approved_by=approval.approved_by or actor.user_id,
        created_at=clock.now(),
    )
    db.add(row)
    db.flush()
    link = finance.link()
    source = finance.StockSource(
        "sale_return", "pos_refund", row.id, row.number, clock.today(), actor.user_id
    )
    for i, (x, r) in enumerate(lines):
        r.refund_id = row.id
        db.add(r)
        if r.restock and x.line.item_id:
            link.move_in(
                db,
                source,
                finance.StockLine(f"line_{i}", x.line.item_id, register.warehouse_id, r.quantity),
                r.cost,
            )
    for tender, amount, reference in money:
        db.add(
            RefundPayment(
                refund_id=row.id,
                shift_id=shift.id,
                tender_id=tender.id,
                kind=tender.kind,
                amount=amount,
                reference=reference,
            )
        )
    goods = sum((x.line.amount for x in can.lines), ZERO)
    if sale.customer_id and sale.points_earned and goods:
        wanted = int(sale.points_earned * goods_back / goods)
        row.points_back = loyalty.take_back(db, sale.customer_id, row.id, wanted)
    sale.refunded += total
    sale.status = "refunded" if _every(can, lines) else "part_refunded"
    approvals.use(approval, amount=total, refund_id=row.id, sale_id=sale.id)
    db.flush()
    common.audit(
        db,
        actor,
        "refund.give",
        "pos_refund",
        row.id,
        number=row.number,
        sale=sale.number,
        total=str(total),
    )
    return row


def refunds_of(db: Session, sale_id: uuid.UUID) -> list[Refund]:
    return list(
        db.scalars(select(Refund).where(Refund.sale_id == sale_id).order_by(Refund.created_at))
    )


def shift_refunds(db: Session, shift: Shift) -> list[Refund]:
    return list(db.scalars(select(Refund).where(Refund.shift_id == shift.id)))
