"""Supervisors' approvals at the till (ADR 0037, stage 15c). A cashier asks, a supervisor
types their PIN on the cashier's till, and a granted approval is used once by the sale or
refund that names it. Wrong PINs are kept in the same log. Like sign-in, asking returns
rather than raises on a wrong PIN, so the request commits the failed try."""

import csv
import io
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authz import engine
from app.core import clock
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.schemas import Actor
from app.modules.pos import common, pins, selling
from app.modules.pos.models import (
    Approval,
    DiningTable,
    DiscountPreset,
    Order,
    Product,
    Register,
    Sale,
    Shift,
)

PIN_KINDS = ("line_discount", "sale_discount", "price_override", "refund")
KIND_LABELS = {
    "line_discount": "Discount",
    "sale_discount": "Discount on the sale",
    "price_override": "Price override",
    "refund": "Refund",
    "loyalty": "Loyalty redemption",
    "wrong_pin": "Wrong PIN",
    "void_line": "Void of a line sent to the kitchen",
    "void_order": "Voided order",
}


@dataclass(frozen=True, slots=True)
class Ask:
    kind: str
    supervisor_id: str
    pin: str
    product_id: str = ""
    basis: str = ""  # percent or amount for discounts; price for an override
    value: str = ""
    preset_id: str = ""
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Answer:
    approval_id: uuid.UUID | None
    message: str | None  # why it wasn't approved

    @property
    def ok(self) -> bool:
        return self.approval_id is not None


def _spec(db: Session, ask: Ask) -> tuple[str | None, Decimal | None, DiscountPreset | None]:
    """The checked basis, value and preset of what is asked."""
    if ask.kind == "refund":
        return None, None, None
    errors: dict[str, str] = {}
    preset = None
    basis, text = ask.basis, ask.value
    if ask.preset_id:
        preset = db.get(DiscountPreset, common.uuid_or_none(ask.preset_id) or uuid.uuid4())
        if preset is None or not preset.is_active:
            raise ValidationFailed(field_errors={"preset_id": "Choose an active discount."})
        wanted = "line" if ask.kind == "line_discount" else "sale"
        if ask.kind == "price_override" or preset.scope != wanted:
            raise ValidationFailed(
                field_errors={"preset_id": f"That discount is for {preset.scope}s, not this."}
            )
        basis, text = preset.basis, str(preset.value)
    if ask.kind == "price_override":
        value = common.parse_money(text, "value", errors)
        basis = "price"
    elif basis == "percent":
        value = common.parse_percent(text, "value", errors)
    elif basis == "amount":
        value = common.parse_money(text, "value", errors)
    else:
        raise ValidationFailed(field_errors={"basis": "Choose a percentage or an amount."})
    if value is not None and ask.kind != "price_override" and value <= 0:
        errors["value"] = "Enter more than 0."
    if errors:
        raise ValidationFailed(field_errors=errors)
    return basis, value, preset


def request(db: Session, actor: Actor, register_id: uuid.UUID, ask: Ask) -> Answer:
    """A supervisor's PIN approval for the actor's open shift on this till."""
    common.require(db, actor, selling.SELL)
    if ask.kind not in PIN_KINDS:
        raise ValidationFailed(field_errors={"kind": "That doesn't need approval."})
    register = db.get(Register, register_id)
    if register is None:
        raise NotFound()
    shift = selling.live_shift(db, register_id)
    if shift is None or shift.status != "open" or shift.cashier_id != actor.user_id:
        raise Conflict("Open a shift on this till first.")
    product = None
    if ask.kind in ("line_discount", "price_override"):
        product = db.get(Product, common.uuid_or_none(ask.product_id) or uuid.uuid4())
        if product is None:
            raise ValidationFailed(field_errors={"product_id": "Choose the line."})
    basis, value, preset = _spec(db, ask)
    reason = " ".join(ask.reason.split())[:300] or None
    if ask.kind == "refund" and (reason is None or len(reason) < 5):
        raise ValidationFailed(field_errors={"reason": "Say why the money is going back."})
    supervisor = common.uuid_or_none(ask.supervisor_id)
    if supervisor is None:
        raise ValidationFailed(field_errors={"supervisor_id": "Choose the supervisor."})
    refused = pins.verify(db, supervisor, ask.pin, asked_by=actor)
    if refused is None and not selling.user_works_at(db, supervisor, register.branch_id):
        refused = "That supervisor approves at another branch."
    if refused is not None:
        if refused.startswith("Wrong PIN"):
            db.add(
                Approval(
                    kind="wrong_pin",
                    register_id=register.id,
                    branch_id=register.branch_id,
                    shift_id=shift.id,
                    requested_by=actor.user_id,
                    approved_by=supervisor,
                )
            )
            db.flush()
        return Answer(None, refused)
    row = Approval(
        kind=ask.kind,
        register_id=register.id,
        branch_id=register.branch_id,
        shift_id=shift.id,
        product_id=product.id if product else None,
        basis=basis,
        value=value,
        preset_id=preset.id if preset else None,
        requested_by=actor.user_id,
        approved_by=supervisor,
        reason=reason,
    )
    db.add(row)
    db.flush()
    common.audit(
        db,
        actor,
        f"approval.{ask.kind}",
        "pos_approval",
        row.id,
        supervisor=str(supervisor),
        basis=basis,
        value=str(value) if value is not None else None,
    )
    return Answer(row.id, None)


def request_void(
    db: Session,
    actor: Actor,
    *,
    order: Order,
    product_id: uuid.UUID | None,
    whole_order: bool,
    reason: str,
    supervisor_id: str,
    pin: str,
) -> tuple[Answer, Approval | None]:
    """A supervisor's PIN for voiding what went to the kitchen (15d), asked by whoever
    holds the tab, at the order's branch. Wrong PINs are logged like the till's."""
    supervisor = common.uuid_or_none(supervisor_id)
    if supervisor is None:
        raise ValidationFailed(field_errors={"supervisor_id": "Choose the supervisor."})
    refused = pins.verify(db, supervisor, pin, asked_by=actor)
    if refused is None and not selling.user_works_at(db, supervisor, order.branch_id):
        refused = "That supervisor approves at another branch."
    if refused is not None:
        if refused.startswith("Wrong PIN"):
            db.add(
                Approval(
                    kind="wrong_pin",
                    order_id=order.id,
                    branch_id=order.branch_id,
                    requested_by=actor.user_id,
                    approved_by=supervisor,
                )
            )
            db.flush()
        return Answer(None, refused), None
    kind = "void_order" if whole_order else "void_line"
    row = Approval(
        kind=kind,
        order_id=order.id,
        branch_id=order.branch_id,
        product_id=product_id,
        requested_by=actor.user_id,
        approved_by=supervisor,
        reason=reason,
    )
    db.add(row)
    db.flush()
    common.audit(db, actor, f"approval.{kind}", "pos_approval", row.id, supervisor=str(supervisor))
    return Answer(row.id, None), row


def take(
    db: Session, approval_id: str, *, kind: str, shift: Shift, product_id: uuid.UUID | None = None
) -> Approval:
    """A granted, unused approval for this shift, locked for use."""
    wanted = common.uuid_or_none(approval_id)
    row = (
        db.scalars(select(Approval).where(Approval.id == wanted).with_for_update()).first()
        if wanted
        else None
    )
    if (
        row is None
        or row.kind != kind
        or row.shift_id != shift.id
        or row.used_at is not None
        or (product_id is not None and row.product_id != product_id)
    ):
        raise PermissionDenied("That approval isn't for this. Ask the supervisor again.")
    return row


def use(
    row: Approval,
    *,
    amount: Decimal,
    sale_id: uuid.UUID | None = None,
    refund_id: uuid.UUID | None = None,
) -> None:
    row.amount, row.used_at = amount, clock.now()
    row.sale_id, row.refund_id = sale_id, refund_id


def supervisors(
    db: Session, branch_id: uuid.UUID, *, not_user: uuid.UUID
) -> list[tuple[uuid.UUID, str]]:
    """Who can approve at this branch: supervisors with a PIN, other than the asker."""
    from app.modules.pos.models import SupervisorPin  # noqa: PLC0415  (one table, no cycle)

    with_pin = [u for u in db.scalars(select(SupervisorPin.user_id)) if u != not_user]
    names = selling.names(db, set(with_pin))
    return sorted(
        (
            (u, names.get(u, ""))
            for u in with_pin
            if selling.user_works_at(db, u, branch_id) and engine.check(db, u, common.SUPERVISE)
        ),
        key=lambda x: x[1],
    )


# ------------------------------------------------------------------ the log


@dataclass(frozen=True, slots=True)
class LogFilters:
    q: str = ""
    branch_id: uuid.UUID | None = None
    kind: str = ""
    supervisor_id: uuid.UUID | None = None
    start: date | None = None
    end: date | None = None


@dataclass(frozen=True, slots=True)
class LogRow:
    approval: Approval
    till: str
    sale: str | None
    what: str
    asked_by: str
    approved_by: str | None


@dataclass(frozen=True, slots=True)
class LogSummary:
    discounts: Decimal
    discount_count: int
    refunds: Decimal
    refund_count: int
    voids: Decimal
    wrong_pins: int


def _what(a: Approval, products: dict[uuid.UUID, str]) -> str:
    label = KIND_LABELS[a.kind]
    if a.kind == "price_override" and a.value is not None:
        name = products.get(a.product_id, "") if a.product_id else ""
        return f"{label} to ₦{a.value:,.2f} on {name}" if name else f"{label} to ₦{a.value:,.2f}"
    if a.kind in ("line_discount", "sale_discount") and a.value is not None:
        figure = f"{a.value.normalize():f}%" if a.basis == "percent" else f"₦{a.value:,.2f}"
        where = f" on {products[a.product_id]}" if a.product_id in products else ""
        return f"{label} {figure}{where}"
    if a.kind == "loyalty" and a.value is not None:
        return f"{label}: {int(a.value)} points"
    if a.kind == "void_line" and a.product_id in products:
        return f"{label}: {products[a.product_id]}"
    return label


def log(
    db: Session, actor: Actor, filters: LogFilters, *, limit: int = 300
) -> tuple[list[LogRow], LogSummary]:
    common.require(db, actor, selling.REPORTS)
    query = select(Approval).order_by(Approval.created_at.desc())
    if not selling.any_branch(db, actor) and not selling.wide_reader(db, actor):
        query = query.where(Approval.branch_id == selling.home_branch(db, actor))
    if filters.branch_id:
        query = query.where(Approval.branch_id == filters.branch_id)
    if filters.kind in KIND_LABELS:
        query = query.where(Approval.kind == filters.kind)
    if filters.supervisor_id:
        query = query.where(Approval.approved_by == filters.supervisor_id)
    tz = ZoneInfo(get_settings().timezone)
    if filters.start:
        query = query.where(Approval.created_at >= datetime.combine(filters.start, time.min, tz))
    if filters.end:
        query = query.where(
            Approval.created_at < datetime.combine(filters.end + timedelta(days=1), time.min, tz)
        )
    if filters.q.strip():
        query = query.join(Sale, Sale.id == Approval.sale_id).where(
            Sale.number.ilike(f"%{filters.q.strip()}%")
        )
    rows = list(db.scalars(query.limit(limit)))
    codes = {r.id: r.code for r in db.scalars(select(Register))}
    where_ordered = {
        order_id: (f"Table {table}" if table else f"Order #{number}")
        for order_id, number, table in db.execute(
            select(Order.id, Order.display_no, DiningTable.name)
            .outerjoin(DiningTable, DiningTable.id == Order.table_id)
            .where(Order.id.in_([a.order_id for a in rows if a.order_id]))
        ).all()
    }
    numbers = dict(
        db.execute(
            select(Sale.id, Sale.number).where(Sale.id.in_([a.sale_id for a in rows if a.sale_id]))
        ).all()
    )
    products = dict(
        db.execute(
            select(Product.id, Product.name).where(
                Product.id.in_([a.product_id for a in rows if a.product_id])
            )
        ).all()
    )
    people: set[uuid.UUID | None] = set()
    for a in rows:
        people.update((a.requested_by, a.approved_by))
    who = selling.names(db, people)
    out = [
        LogRow(
            a,
            codes.get(a.register_id, "")
            if a.register_id
            else where_ordered.get(a.order_id, "")
            if a.order_id
            else "",
            numbers.get(a.sale_id) if a.sale_id else None,
            _what(a, products),
            who.get(a.requested_by, ""),
            who.get(a.approved_by) if a.approved_by else None,
        )
        for a in rows
    ]
    used = [a for a in rows if a.used_at is not None]
    summary = LogSummary(
        sum(
            (
                a.amount or common.ZERO
                for a in used
                if a.kind in ("line_discount", "sale_discount", "price_override", "loyalty")
            ),
            common.ZERO,
        ),
        sum(
            1
            for a in used
            if a.kind in ("line_discount", "sale_discount", "price_override", "loyalty")
        ),
        sum((a.amount or common.ZERO for a in used if a.kind == "refund"), common.ZERO),
        sum(1 for a in used if a.kind == "refund"),
        sum((a.amount or common.ZERO for a in used if a.kind.startswith("void")), common.ZERO),
        sum(1 for a in rows if a.kind == "wrong_pin"),
    )
    return out, summary


def csv_bytes(rows: list[LogRow]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Time", "Till", "Sale", "What", "Asked by", "Approved by", "Amount", "Reason"])
    tz = ZoneInfo(get_settings().timezone)
    for r in rows:
        a = r.approval
        writer.writerow(
            [
                a.created_at.astimezone(tz).strftime("%Y-%m-%d %H:%M"),
                r.till,
                r.sale or "",
                r.what,
                r.asked_by,
                r.approved_by or "",
                f"{a.amount:.2f}" if a.amount is not None else "",
                a.reason or "",
            ]
        )
    return out.getvalue().encode("utf-8-sig")
