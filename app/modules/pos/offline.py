"""Offline selling (ADR 0037, stage 15e). A till without the server keeps selling counter
and takeaway sales to walk-in customers with the tenders allowed offline, queues them in
the browser, and sends each here when it's back. A sale takes the prices the till
charged; its VAT is worked out at the rate on the day it was sold, and a price that
differs from today's is flagged. Stock it took that wasn't on hand is listed short.

A sale older than the limit when it arrives (24 hours, to confirm), or one that doesn't
add up, is held for a POS Manager, who accepts it (it joins the till's open shift,
marked late) or rejects it. A sale whose own shift has closed joins the till's open
shift, marked late, too."""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import clock, numbering
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.schemas import Actor
from app.modules.finance import service as finance
from app.modules.pos import common, restaurant, selling
from app.modules.pos.models import (
    BranchPrice,
    Modifier,
    OfflineSale,
    Payment,
    Product,
    Register,
    Sale,
    SaleLine,
    Shift,
    Tender,
)

ZERO = common.ZERO
STATUS_LABELS = {"waiting": "Waiting", "accepted": "Accepted", "rejected": "Rejected"}
STATUS_TONES = {"waiting": "warning", "accepted": "success", "rejected": "neutral"}
ORDER_TYPES = ("counter", "takeaway")


@dataclass(frozen=True, slots=True)
class Received:
    """What became of a queued sale: recorded (with its number) or held."""

    sale_id: uuid.UUID | None
    number: str | None
    held: str | None = None  # why it's waiting for a POS Manager
    late: bool = False


def _local_day(at: datetime) -> Any:
    return at.astimezone(ZoneInfo(get_settings().timezone)).date()


def _when(text: object) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if at.tzinfo is None:
        return None
    return min(at, clock.now())  # a till's clock running fast is taken as now


def _total(payload: dict[str, Any]) -> Decimal:
    """What the till charged, as near as the payload says (for the held list)."""
    total = ZERO
    for line in payload.get("lines") or []:
        try:
            total += (
                Decimal(str(line.get("quantity"))) * Decimal(str(line.get("price")))
            ).quantize(common.CENT)
        except (ArithmeticError, ValueError, TypeError):
            continue
    for key in ("service_charge", "consumption_tax"):
        try:
            total += Decimal(str(payload.get(key) or "0"))
        except (ArithmeticError, ValueError):
            continue
    return total


def receive(db: Session, actor: Actor, register_id: uuid.UUID, payload: dict[str, Any]) -> Received:
    """Record a sale the till kept offline, or hold it. Sending it again returns what
    became of it the first time."""
    common.require(db, actor, selling.SELL)
    ref = common.uuid_or_none(str(payload.get("client_ref") or ""))
    if ref is None:
        raise ValidationFailed(field_errors={"form": "The till sent a sale without its reference."})
    done = db.scalars(select(Sale).where(Sale.client_ref == ref)).first()
    if done is not None:
        if done.cashier_id != actor.user_id:
            raise NotFound()
        return Received(done.id, done.number, late=done.late)
    kept = db.scalars(select(OfflineSale).where(OfflineSale.client_ref == ref)).first()
    if kept is not None:
        if kept.cashier_id != actor.user_id:
            raise NotFound()
        return Received(kept.sale_id, None, held=kept.why)
    register = db.get(Register, register_id)
    shift = db.get(Shift, common.uuid_or_none(str(payload.get("shift_id") or "")) or uuid.uuid4())
    if register is None or shift is None or shift.register_id != register.id:
        raise NotFound()
    if shift.cashier_id != actor.user_id:
        raise PermissionDenied("Only the cashier who made these sales sends them.")
    sold_at = _when(payload.get("sold_at"))
    if sold_at is None:
        raise ValidationFailed(field_errors={"form": "The till sent a sale without its time."})
    limit = common.settings(db).offline_limit_hours
    age = clock.now() - sold_at
    if age > timedelta(hours=limit):
        hours = int(age.total_seconds() // 3600)
        return _hold(
            db,
            actor,
            register,
            shift,
            ref,
            sold_at,
            payload,
            f"Kept offline for {hours} hours, longer than {limit}.",
        )
    target, late = _shift_for(db, register, shift)
    try:
        with db.begin_nested():
            sale = record(
                db,
                actor,
                register,
                target,
                payload,
                cashier_id=shift.cashier_id,
                sold_at=sold_at,
                late=late,
                ref=ref,
            )
    except (ValidationFailed, Conflict) as exc:
        why = next(iter((getattr(exc, "field_errors", None) or {}).values()), exc.message)
        return _hold(
            db, actor, register, shift, ref, sold_at, payload, f"Doesn't add up: {why}"[:200]
        )
    return Received(sale.id, sale.number, late=late)


def _shift_for(db: Session, register: Register, shift: Shift) -> tuple[Shift, bool]:
    """The sale's own shift while it's open; else the till's open shift, marked late."""
    if shift.status == "open":
        return shift, False
    live = selling.live_shift(db, register.id)
    if live is None or live.status != "open":
        raise Conflict(f"Open a shift on {register.code}: the sales still to send join it.")
    return live, True


def _hold(  # noqa: PLR0917  (the held sale, fully described)
    db: Session,
    actor: Actor,
    register: Register,
    shift: Shift,
    ref: uuid.UUID,
    sold_at: datetime,
    payload: dict[str, Any],
    why: str,
) -> Received:
    row = OfflineSale(
        client_ref=ref,
        till_ref=str(payload.get("till_ref") or "")[:30] or "—",
        register_id=register.id,
        branch_id=register.branch_id,
        shift_id=shift.id,
        cashier_id=shift.cashier_id,
        sold_at=sold_at,
        received_at=clock.now(),
        total=_total(payload),
        payload=payload,
        why=why,
    )
    db.add(row)
    db.flush()
    common.audit(
        db, actor, "offline.hold", "pos_offline_sale", row.id, till_ref=row.till_ref, why=why
    )
    return Received(None, None, held=why)


# ------------------------------------------------------------------ recording a sale


class _Prices:
    def __init__(self, db: Session, branch_id: uuid.UUID) -> None:
        self.own = {
            p.product_id: p
            for p in db.scalars(select(BranchPrice).where(BranchPrice.branch_id == branch_id))
        }

    def now(self, product: Product, modifiers: list[Modifier]) -> Decimal:
        mine = self.own.get(product.id)
        base = mine.price if mine is not None and mine.price is not None else product.price
        return base + sum((m.price for m in modifiers), ZERO)


def _lines(
    db: Session, register: Register, payload: dict[str, Any], on: Any
) -> list[selling._Priced]:
    raw = [x for x in payload.get("lines") or [] if isinstance(x, dict)]
    if not raw:
        raise ValidationFailed(field_errors={"lines": "The sale has no lines."})
    prices = _Prices(db, register.branch_id)
    rate = finance.vat_rate_on(db, on)
    out = []
    for position, x in enumerate(raw, start=1):
        key = f"line_{position - 1}"
        product = db.get(
            Product, common.uuid_or_none(str(x.get("product_id") or "")) or uuid.uuid4()
        )
        quantity = selling.parse_quantity(str(x.get("quantity") or ""))
        errors: dict[str, str] = {}
        price = common.parse_money(str(x.get("price") or ""), key, errors)
        if product is None or quantity is None or price is None:
            raise ValidationFailed(field_errors={key: "A line didn't come through whole."})
        chosen = restaurant.choose(
            db, product, [str(m) for m in x.get("modifiers") or []], key=key, ordered_before=True
        )
        now = prices.now(product, chosen.modifiers)
        line = SaleLine(
            position=position,
            product_id=product.id,
            description=product.name,
            quantity=quantity,
            list_price=price,
            unit_price=price,
            amount=(quantity * price).quantize(common.CENT),
            discount=ZERO,
            vat_code=product.vat_code,
            income_account_id=product.income_account_id,
            item_id=product.item_id if product.kind == "stock" else None,
            cost=ZERO,
            modifiers=chosen.record(),
            note=restaurant.clean_note(str(x.get("note") or "")),
            ingredients=[],
            price_now=now if now != price else None,
        )
        if line.vat_code == "standard":
            if rate is None:
                raise Conflict("No VAT rate was set on the day of the sale.")
            line.vat, line.vat_rate = common.vat_in(line.amount, rate), rate
        else:
            line.vat, line.vat_rate = ZERO, ZERO
        line.net = line.amount - line.vat
        out.append(selling._Priced(line, [], product, chosen.modifiers))
    return out


def _tenders(db: Session, payload: dict[str, Any], total: Decimal) -> tuple[list[Any], Decimal]:
    wanted = [x for x in payload.get("payments") or [] if isinstance(x, dict)]
    inputs = [
        selling.PaymentInput(
            str(x.get("tender_id") or ""), str(x.get("amount") or ""), str(x.get("reference") or "")
        )
        for x in wanted
    ]
    tendered, change = selling._payments(db, inputs, total)
    for t in tendered:
        if not t.tender.allowed_offline:
            raise ValidationFailed(
                field_errors={"payments": f"{t.tender.name} isn't allowed offline."}
            )
    return tendered, change


def _charge(payload: dict[str, Any], key: str) -> Decimal:
    errors: dict[str, str] = {}
    amount = common.parse_money(str(payload.get(key) or "0"), key, errors)
    if amount is None:
        raise ValidationFailed(field_errors={key: "The charges didn't come through."})
    return amount


def record(
    db: Session,
    actor: Actor,
    register: Register,
    shift: Shift,
    payload: dict[str, Any],
    *,
    cashier_id: uuid.UUID,
    sold_at: datetime,
    late: bool,
    ref: uuid.UUID,
) -> Sale:
    """Record an offline sale as the till charged it, on `shift`."""
    order_type = str(payload.get("order_type") or "counter")
    if order_type not in ORDER_TYPES:
        raise ValidationFailed(
            field_errors={"order_type": "Offline sales are counter or takeaway."}
        )
    on = _local_day(sold_at)
    priced = _lines(db, register, payload, on)
    lines = [p.line for p in priced]
    goods = sum((x.amount for x in lines), ZERO)
    service, consumption = _charge(payload, "service_charge"), _charge(payload, "consumption_tax")
    rate = finance.vat_rate_on(db, on)
    service_vat = common.vat_in(service, rate) if service and rate else ZERO
    total = goods + service + consumption
    tendered, change = _tenders(db, payload, total)
    vat = sum((x.vat for x in lines), ZERO) + service_vat
    sale = Sale(
        number=numbering.next_number(db, selling.SEQUENCE),
        client_ref=ref,
        order_type=order_type,
        shift_id=shift.id,
        register_id=register.id,
        branch_id=register.branch_id,
        cashier_id=cashier_id,
        sold_at=sold_at,
        total=total,
        vat=vat,
        net=total - vat,
        paid=total + change,
        change_given=change,
        service_charge=service,
        service_charge_vat=service_vat,
        consumption_tax=consumption,
        offline=True,
        till_ref=str(payload.get("till_ref") or "")[:30] or None,
        received_at=clock.now(),
        late=late,
    )
    db.add(sale)
    db.flush()
    for line in lines:
        line.sale_id = sale.id
        db.add(line)
    db.flush()
    selling._take_stock(db, actor, sale, priced, register=register, on=clock.today(), short_ok=True)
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
    sale.cost = sum((x.cost for x in lines), ZERO)
    db.flush()
    common.audit(
        db,
        actor,
        "sale.offline",
        "pos_sale",
        sale.id,
        number=sale.number,
        till_ref=sale.till_ref,
        sold_at=sold_at.isoformat(),
        late=late,
        total=str(total),
        prices_changed=sum(1 for x in lines if x.price_now is not None),
    )
    return sale


# ------------------------------------------------------------------ the POS Manager's review


def _held(db: Session, held_id: uuid.UUID) -> OfflineSale:
    row = db.scalars(select(OfflineSale).where(OfflineSale.id == held_id).with_for_update()).first()
    if row is None:
        raise NotFound()
    if row.status != "waiting":
        raise Conflict("This sale has been decided.")
    return row


def _reason(text: str) -> str:
    reason = " ".join(text.split())[:300]
    if len(reason) < 5:
        raise ValidationFailed(field_errors={"reason": "Say why."})
    return reason


def accept(db: Session, actor: Actor, held_id: uuid.UUID, *, reason: str) -> Sale:
    """Record a held sale on the till's open shift, marked late."""
    common.require(db, actor, common.SETTINGS)
    row = _held(db, held_id)
    text = _reason(reason)
    register = db.get(Register, row.register_id)
    assert register is not None  # noqa: S101  (foreign key)
    live = selling.live_shift(db, register.id)
    if live is None or live.status != "open":
        raise Conflict(f"Open a shift on {register.code} first: the sale joins it.")
    sale = record(
        db,
        actor,
        register,
        live,
        row.payload,
        cashier_id=row.cashier_id,
        sold_at=row.sold_at,
        late=True,
        ref=row.client_ref,
    )
    row.status, row.sale_id, row.reason = "accepted", sale.id, text
    row.decided_by, row.decided_at = actor.user_id, clock.now()
    db.flush()
    common.audit(
        db, actor, "offline.accept", "pos_offline_sale", row.id, sale=sale.number, reason=text
    )
    return sale


def reject(db: Session, actor: Actor, held_id: uuid.UUID, *, reason: str) -> None:
    """Record nothing; the money and stock are settled by hand."""
    common.require(db, actor, common.SETTINGS)
    row = _held(db, held_id)
    text = _reason(reason)
    row.status, row.reason = "rejected", text
    row.decided_by, row.decided_at = actor.user_id, clock.now()
    db.flush()
    common.audit(db, actor, "offline.reject", "pos_offline_sale", row.id, reason=text)


@dataclass(frozen=True, slots=True)
class HeldLine:
    name: str
    quantity: Decimal
    till_price: Decimal
    price_now: Decimal | None  # when it differs

    @property
    def changed(self) -> bool:
        return self.price_now is not None


@dataclass
class HeldRow:
    held: OfflineSale
    till: str
    cashier: str
    lines: list[HeldLine] = field(default_factory=list)
    tenders: list[tuple[str, Decimal, str]] = field(default_factory=list)
    joins: str | None = None  # which shift it would join
    decided_by: str | None = None

    @property
    def changed(self) -> int:
        return sum(1 for x in self.lines if x.changed)

    def age_hours(self) -> int:
        return int((self.held.received_at - self.held.sold_at).total_seconds() // 3600)


@dataclass(frozen=True, slots=True)
class HeldSummary:
    waiting: int
    value: Decimal
    changed: int


def _held_lines(db: Session, row: OfflineSale, prices: _Prices) -> list[HeldLine]:
    out = []
    for x in row.payload.get("lines") or []:
        product = db.get(
            Product, common.uuid_or_none(str(x.get("product_id") or "")) or uuid.uuid4()
        )
        try:
            quantity = Decimal(str(x.get("quantity")))
            price = Decimal(str(x.get("price")))
        except (ArithmeticError, ValueError):
            continue
        mods = list(
            db.scalars(
                select(Modifier).where(
                    Modifier.id.in_([common.uuid_or_none(str(m)) for m in x.get("modifiers") or []])
                )
            )
        )
        now = prices.now(product, mods) if product else None
        name = product.name if product else "A product no longer sold"
        if mods:
            name += " (" + ", ".join(m.name for m in mods) + ")"
        out.append(
            HeldLine(name, quantity, price, now if now is not None and now != price else None)
        )
    return out


def held(
    db: Session, actor: Actor, *, status: str = "waiting", branch_id: uuid.UUID | None = None
) -> tuple[list[HeldRow], HeldSummary]:
    common.require(db, actor, common.SETTINGS)
    query = select(OfflineSale).order_by(OfflineSale.sold_at.desc()).limit(300)
    if status in STATUS_LABELS:
        query = query.where(OfflineSale.status == status)
    if branch_id:
        query = query.where(OfflineSale.branch_id == branch_id)
    rows = list(db.scalars(query))
    registers = {r.id: r for r in db.scalars(select(Register))}
    tenders = {t.id: t.name for t in db.scalars(select(Tender))}
    people: set[uuid.UUID | None] = {r.cashier_id for r in rows}
    people.update(r.decided_by for r in rows)
    who = selling.names(db, people)
    out = []
    for r in rows:
        register = registers.get(r.register_id)
        prices = _Prices(db, r.branch_id)
        view = HeldRow(
            r,
            register.code if register else "",
            who.get(r.cashier_id, ""),
            _held_lines(db, r, prices),
            [
                (
                    tenders.get(
                        common.uuid_or_none(str(p.get("tender_id") or "")) or uuid.uuid4(), "?"
                    ),
                    Decimal(str(p.get("amount") or "0")),
                    str(p.get("reference") or ""),
                )
                for p in r.payload.get("payments") or []
                if isinstance(p, dict)
            ],
            decided_by=who.get(r.decided_by) if r.decided_by else None,
        )
        if r.status == "waiting" and register is not None:
            live = selling.live_shift(db, register.id)
            view.joins = (
                f"Joins {register.code}'s shift of {live.business_day:%d %b}, marked late"
                if live is not None and live.status == "open"
                else f"Open a shift on {register.code} to accept it"
            )
        out.append(view)
    waiting = db.execute(
        select(func.count(), func.coalesce(func.sum(OfflineSale.total), 0)).where(
            OfflineSale.status == "waiting"
        )
    ).one()
    changed = sum(1 for v in out if v.held.status == "waiting" and v.changed)
    return out, HeldSummary(waiting[0], Decimal(waiting[1]), changed)


def waiting_count(db: Session) -> int:
    return (
        db.scalar(
            select(func.count()).select_from(OfflineSale).where(OfflineSale.status == "waiting")
        )
        or 0
    )
