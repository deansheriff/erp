"""The restaurant bot (ADR 0037, stage 15f). Through `/api/v1/pos` the bot reads
branches with their hours, menus and delivery zones, sends takeaway and delivery orders,
and reads their status. Orders wait in the branch's incoming queue until a cashier on an
open shift accepts them (they go to the kitchen) or rejects them with a reason the bot
reads.

Payment (decided before 15f): pay on collection is for takeaway only, and becomes an
open order the till pays when the customer collects; a transfer is confirmed with its
reference when accepted; paid online records the Online tender. A delivery below its
zone's minimum is refused. The bot never creates customers: an order links to one who
already has the phone.

A POS Manager sets up the bot's service account and API key under Setup."""

import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authz import service as authz
from app.core import clock, numbering
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.identity import service as identity
from app.identity.schemas import Actor
from app.modules.pos import catalogue, common, delivery, orders, restaurant, selling, setup
from app.modules.pos.models import (
    BotOrder,
    BranchPrice,
    BranchSettings,
    ClosedDate,
    KitchenTicket,
    OpeningHours,
    Order,
    OrderLine,
    PosSettings,
    Product,
    Register,
    Sale,
    Section,
    Tender,
)
from app.org.models import Branch

READ = "pos.api.read"
ORDER = "pos.api.order"
SEQUENCE = "pos_bot_order"
ZERO = common.ZERO
PAYMENT_LABELS = {
    "collection": "Pay on collection",
    "transfer": "Transfer pending",
    "online": "Paid online",
}
TYPE_LABELS = {"takeaway": "Takeaway", "delivery": "Delivery"}
BOT_ROLE = "restaurant_bot"

# Told, in the same transaction, when a cashier accepts or rejects a bot order (the chat
# bot tells the customer, ADR 0038). Registered by app/wiring.py.
DecisionListener = Callable[[Session, BotOrder], None]
_listeners: list[DecisionListener] = []


def on_decision(listener: DecisionListener) -> None:
    if listener not in _listeners:
        _listeners.append(listener)


def _decided(db: Session, row: BotOrder) -> None:
    for listener in _listeners:
        listener(db, row)


BOT_PERMISSIONS = [READ, ORDER]


def _branch(db: Session, branch_id: uuid.UUID) -> Branch:
    branch = db.get(Branch, branch_id)
    if branch is None or not branch.is_active or db.get(BranchSettings, branch_id) is None:
        raise NotFound()
    return branch


# ------------------------------------------------------------------ reading


def branches(db: Session, actor: Actor) -> list[dict[str, Any]]:
    """Branches with POS settings, their weekly hours, closed dates ahead and whether
    they're open now."""
    common.require(db, actor, READ)
    out = []
    today = clock.today()
    for b in setup.branches(db):
        row = db.get(BranchSettings, b.id)
        if row is None:
            continue
        hours = {
            h.weekday: h
            for h in db.scalars(select(OpeningHours).where(OpeningHours.branch_id == b.id))
        }
        out.append(
            {
                "id": str(b.id),
                "name": b.name,
                "restaurant": row.is_restaurant,
                "open_now": delivery.is_open(db, b.id),
                "hours": [
                    {
                        "day": common.WEEKDAYS[d],
                        "opens": hours[d].opens.strftime("%H:%M") if d in hours else None,
                        "closes": hours[d].closes.strftime("%H:%M") if d in hours else None,
                    }
                    for d in range(7)
                ],
                "closed_dates": [
                    {"date": c.day.isoformat(), "reason": c.reason}
                    for c in db.scalars(
                        select(ClosedDate)
                        .where(ClosedDate.branch_id == b.id, ClosedDate.day >= today)
                        .order_by(ClosedDate.day)
                    )
                ],
            }
        )
    return out


def menu(db: Session, actor: Actor, branch_id: uuid.UUID) -> dict[str, Any]:
    """A branch's menu: sections, products at the branch price (VAT included) with their
    availability and option groups."""
    common.require(db, actor, READ)
    _branch(db, branch_id)
    products = list(db.scalars(select(Product).where(Product.is_active).order_by(Product.name)))
    own = {
        p.product_id: p
        for p in db.scalars(select(BranchPrice).where(BranchPrice.branch_id == branch_id))
    }
    groups = restaurant.groups_of(db, [p.id for p in products])
    return {
        "branch_id": str(branch_id),
        "sections": [
            {"id": str(s.id), "name": s.name}
            for s in db.scalars(
                select(Section).where(Section.is_active).order_by(Section.position, Section.name)
            )
        ],
        "products": [
            {
                "id": str(p.id),
                "name": p.name,
                "section_id": str(p.section_id) if p.section_id else None,
                "price": f"{_price(p, own.get(p.id)):.2f}",
                "available": catalogue.availability(db, p, branch_id, own.get(p.id)) == "available",
                "option_groups": [str(g) for g in groups.get(p.id, [])],
            }
            for p in products
        ],
        "option_groups": [
            {
                "id": str(g.group.id),
                "name": g.group.name,
                "min": g.group.min_choices,
                "max": g.group.max_choices,
                "options": [
                    {"id": str(m.id), "name": m.name, "price": f"{m.price:.2f}"}
                    for m in g.modifiers
                ],
            }
            for g in restaurant.groups(db, active_only=True)
        ],
        "prices_include_vat": True,
    }


def _price(product: Product, own: BranchPrice | None) -> Decimal:
    return own.price if own is not None and own.price is not None else product.price


def zones(db: Session, actor: Actor, branch_id: uuid.UUID) -> list[dict[str, Any]]:
    common.require(db, actor, READ)
    _branch(db, branch_id)
    return [
        {
            "id": str(z.id),
            "name": z.name,
            "areas": z.areas,
            "fee": f"{z.fee:.2f}",
            "minimum": f"{z.minimum:.2f}",
        }
        for z in delivery.zones(db, branch_id, active_only=True)
    ]


# ------------------------------------------------------------------ quoting


@dataclass
class Quote:
    lines: list[dict[str, Any]] = field(default_factory=list)  # as stored on the order
    goods: Decimal = ZERO
    charges: restaurant.Charges = field(default_factory=restaurant.Charges)
    fee: delivery.Fee = delivery.NO_FEE

    @property
    def total(self) -> Decimal:
        return self.goods + self.charges.total + self.fee.fee


def quote(
    db: Session,
    branch_id: uuid.UUID,
    order_type: str,
    raw_lines: list[Any],
    zone_id: uuid.UUID | None,
    *,
    strict: bool = True,
) -> Quote:
    """Price an order at the branch's prices with its options, charges and delivery fee;
    `strict` refuses unavailable products (as when the bot sends it)."""
    own = {
        p.product_id: p
        for p in db.scalars(select(BranchPrice).where(BranchPrice.branch_id == branch_id))
    }
    out = Quote()
    for i, x in enumerate(r for r in raw_lines if isinstance(r, dict)):
        key = f"lines.{i}"
        product = db.get(
            Product, common.uuid_or_none(str(x.get("product_id") or "")) or uuid.uuid4()
        )
        if product is None or not product.is_active:
            raise ValidationFailed(field_errors={key: "That product isn't on the menu."})
        if (
            strict
            and catalogue.availability(db, product, branch_id, own.get(product.id)) != "available"
        ):
            raise ValidationFailed(field_errors={key: f"{product.name} isn't available now."})
        quantity = selling.parse_quantity(str(x.get("quantity") or "1"))
        if quantity is None or quantity != quantity.to_integral_value():
            raise ValidationFailed(field_errors={key: "Order whole portions."})
        chosen = restaurant.choose(
            db,
            product,
            [str(m) for m in x.get("modifiers") or []],
            key=key,
            ordered_before=not strict,
        )
        unit = _price(product, own.get(product.id)) + chosen.price
        out.goods += (quantity * unit).quantize(common.CENT)
        out.lines.append(
            {
                "product_id": str(product.id),
                "name": product.name,
                "quantity": f"{quantity.normalize():f}",
                "modifiers": [str(m.id) for m in chosen.modifiers],
                "options": chosen.label,
                "note": restaurant.clean_note(str(x.get("note") or "")) or "",
                "unit": f"{unit:.2f}",
            }
        )
    if not out.lines:
        raise ValidationFailed(field_errors={"lines": "The order has nothing in it."})
    today = clock.today()
    out.charges = restaurant.charges(db, branch_id, order_type, out.goods, today)
    if order_type == "delivery":
        out.fee = delivery.fee_for(db, branch_id, zone_id, out.goods, today)
    return out


# ------------------------------------------------------------------ the bot sends an order


@dataclass(frozen=True, slots=True)
class Sent:
    order: BotOrder
    quote: Quote
    repeated: bool = False


def send(db: Session, actor: Actor, body: dict[str, Any]) -> Sent:
    """An order from the bot, into the branch's incoming queue. Sending the same id again
    returns the first."""
    common.require(db, actor, ORDER)
    ref = " ".join(str(body.get("id") or "").split())[:80]
    if not ref:
        raise ValidationFailed(field_errors={"id": "Send the order's own id."})
    existing = db.scalars(select(BotOrder).where(BotOrder.client_ref == ref)).first()
    if existing is not None:
        return Sent(existing, Quote(goods=existing.total), repeated=True)
    branch_id = common.uuid_or_none(str(body.get("branch_id") or ""))
    if branch_id is None:
        raise ValidationFailed(field_errors={"branch_id": "Choose the branch."})
    branch = _branch(db, branch_id)
    if not delivery.is_open(db, branch.id):
        raise Conflict(f"{branch.name} is closed now.")
    order_type = str(body.get("type") or "")
    if order_type not in TYPE_LABELS:
        raise ValidationFailed(field_errors={"type": "Choose takeaway or delivery."})
    errors: dict[str, str] = {}
    name = " ".join(str(body.get("customer_name") or "").split())[:120]
    phone = str(body.get("phone") or "").strip()[:30]
    if not name:
        errors["customer_name"] = "Send the customer's name."
    if len(delivery.digits(phone)) < 7:
        errors["phone"] = "Send the customer's phone number."
    payment = str(body.get("payment") or "")
    payment_ref = " ".join(str(body.get("payment_ref") or "").split())[:80] or None
    if payment not in PAYMENT_LABELS:
        errors["payment"] = "Choose collection, transfer or online."
    elif payment == "collection" and order_type == "delivery":
        errors["payment"] = "Delivery orders are paid by transfer or online first."
    elif payment == "online" and not payment_ref:
        errors["payment_ref"] = "Send the online payment's reference."
    address = " ".join(str(body.get("address") or "").split())[:300] or None
    zone_id = common.uuid_or_none(str(body.get("zone_id") or ""))
    if order_type == "delivery" and (address is None or len(address) < 5):
        errors["address"] = "Send the delivery address."
    if errors:
        raise ValidationFailed(field_errors=errors)
    priced = quote(db, branch.id, order_type, list(body.get("lines") or []), zone_id)
    customer = delivery.customer_by_phone(db, phone)
    row = BotOrder(
        number=numbering.next_number(db, SEQUENCE),
        client_ref=ref,
        branch_id=branch.id,
        order_type=order_type,
        zone_id=zone_id if order_type == "delivery" else None,
        address=address if order_type == "delivery" else None,
        customer_name=name,
        phone=phone,
        customer_id=customer.id if customer else None,
        lines=priced.lines,
        payment=payment,
        payment_ref=payment_ref,
        total=priced.total,
        received_at=clock.now(),
        sent_by=actor.user_id,
    )
    db.add(row)
    db.flush()
    common.audit(
        db, actor, "bot.order", "pos_bot_order", row.id, number=row.number, total=str(row.total)
    )
    return Sent(row, priced)


def status_of(db: Session, row: BotOrder) -> str:
    """incoming, accepted, rejected, preparing, ready, completed or cancelled (ADR 0037)."""
    if row.status != "accepted":
        return row.status
    order = db.get(Order, row.order_id) if row.order_id else None
    if order is not None and order.status == "voided":
        return "cancelled"
    tickets = (
        set(db.scalars(select(KitchenTicket.status).where(KitchenTicket.order_id == order.id)))
        if order
        else set()
    )
    paid = row.sale_id is not None or (order is not None and order.status == "paid")
    if tickets == {"done"} or (not tickets and paid):
        status = "completed" if paid else "ready"
    elif tickets and tickets <= {"ready", "done"}:
        status = "ready"
    elif tickets & {"preparing", "ready", "done"}:
        status = "preparing"
    else:
        status = "accepted"
    return status


def order_status(db: Session, actor: Actor, ref: str) -> dict[str, Any]:
    common.require(db, actor, ORDER)
    row = db.scalars(select(BotOrder).where(BotOrder.client_ref == ref)).first()
    if row is None or row.sent_by != actor.user_id:
        raise NotFound()
    return describe(db, row)


def describe(db: Session, row: BotOrder) -> dict[str, Any]:
    order = db.get(Order, row.order_id) if row.order_id else None
    return {
        "id": row.client_ref,
        "number": row.number,
        "status": status_of(db, row),
        "reason": row.reject_reason,
        "order_number": order.display_no if order else None,
        "total": f"{row.total:.2f}",
        "payment": row.payment,
    }


# ------------------------------------------------------------------ the incoming queue


@dataclass
class Incoming:
    order: BotOrder
    quote: Quote | None
    problem: str | None  # why it can't be priced now (a product gone, say)
    zone: str | None
    minutes: int

    @property
    def items(self) -> int:
        return sum(int(Decimal(x["quantity"])) for x in self.order.lines)

    @property
    def rows(self) -> list[tuple[dict[str, Any], Decimal | None]]:
        """Each line with its amount at today's prices, when it can be priced."""
        lines = self.quote.lines if self.quote else self.order.lines
        return [
            (x, (Decimal(x["unit"]) * Decimal(x["quantity"])).quantize(common.CENT))
            if x.get("unit")
            else (x, None)
            for x in lines
        ]


def queue(
    db: Session, actor: Actor, register_id: uuid.UUID
) -> tuple[list[Incoming], list[BotOrder]]:
    """The till's branch's incoming bot orders, and those accepted today."""
    register, _ = _till(db, actor, register_id)
    rows = list(
        db.scalars(
            select(BotOrder)
            .where(BotOrder.branch_id == register.branch_id, BotOrder.status == "incoming")
            .order_by(BotOrder.received_at.desc())
        )
    )
    zone_names = {z.id: z.name for z in delivery.zones(db, register.branch_id)}
    now = clock.now()
    out = []
    for r in rows:
        try:
            with db.begin_nested():
                priced: Quote | None = quote(
                    db, r.branch_id, r.order_type, r.lines, r.zone_id, strict=False
                )
            problem = None
        except (ValidationFailed, Conflict) as exc:
            priced = None
            problem = next(iter((getattr(exc, "field_errors", None) or {}).values()), exc.message)
        out.append(
            Incoming(
                r,
                priced,
                problem,
                zone_names.get(r.zone_id) if r.zone_id else None,
                int((now - r.received_at).total_seconds() // 60),
            )
        )
    # Midnight where the organisation is, not in UTC: from midnight to 1 a.m. in Lagos,
    # UTC midnight was still ahead and today's accepted orders vanished.
    zone = ZoneInfo(get_settings().timezone)
    start = datetime.combine(clock.today(), datetime.min.time(), tzinfo=zone)
    accepted = list(
        db.scalars(
            select(BotOrder)
            .where(
                BotOrder.branch_id == register.branch_id,
                BotOrder.status == "accepted",
                BotOrder.decided_at >= start,
            )
            .order_by(BotOrder.decided_at.desc())
            .limit(20)
        )
    )
    return out, accepted


def incoming_count(db: Session, branch_id: uuid.UUID) -> int:
    return len(
        list(
            db.scalars(
                select(BotOrder.id).where(
                    BotOrder.branch_id == branch_id, BotOrder.status == "incoming"
                )
            )
        )
    )


def _till(db: Session, actor: Actor, register_id: uuid.UUID) -> tuple[Register, Any]:
    """The actor's own open shift on this till (ADR 0037: a cashier on an open shift)."""
    common.require(db, actor, selling.SELL)
    register = db.get(Register, register_id)
    if register is None:
        raise NotFound()
    shift = selling.live_shift(db, register.id)
    if shift is None or shift.status != "open" or shift.cashier_id != actor.user_id:
        raise Conflict("Open a shift on this till first.")
    return register, shift


def _locked(db: Session, bot_order_id: uuid.UUID, branch_id: uuid.UUID) -> BotOrder:
    row = db.scalars(select(BotOrder).where(BotOrder.id == bot_order_id).with_for_update()).first()
    if row is None or row.branch_id != branch_id:
        raise NotFound()
    if row.status != "incoming":
        raise Conflict(f"{row.number} has been decided.")
    return row


def _tender(db: Session, kind: str) -> Tender:
    tender = db.scalars(
        select(Tender).where(Tender.kind == kind, Tender.is_active).order_by(Tender.position)
    ).first()
    if tender is None:
        raise Conflict(f"Set up an active {common.TENDER_LABELS[kind].lower()} tender first.")
    return tender


def accept(
    db: Session,
    actor: Actor,
    register_id: uuid.UUID,
    bot_order_id: uuid.UUID,
    *,
    reference: str = "",
) -> BotOrder:
    """Accept an incoming order onto the actor's shift and send it to the kitchen. A
    transfer needs its reference; paid online records the Online tender; pay on
    collection becomes an open order the till pays when the customer collects."""
    register, _ = _till(db, actor, register_id)
    row = _locked(db, bot_order_id, register.branch_id)
    priced = quote(db, row.branch_id, row.order_type, row.lines, row.zone_id, strict=False)
    now = clock.now()
    if row.payment == "collection":
        row.order_id = _collection_order(db, actor, row, priced)
    else:
        ref = " ".join(reference.split())[:60]
        if row.payment == "transfer" and len(ref) < 4:
            raise ValidationFailed(
                field_errors={"reference": "Enter the transfer's reference once you've seen it."}
            )
        tender = _tender(db, "transfer" if row.payment == "transfer" else "online")
        done = selling.complete_sale(
            db,
            actor,
            register.id,
            selling.SaleInput(
                client_ref=str(row.id),
                customer_id=str(row.customer_id) if row.customer_id else "",
                lines=[
                    selling.LineInput(
                        x["product_id"],
                        x["quantity"],
                        modifiers=list(x.get("modifiers") or []),
                        note=x.get("note") or "",
                    )
                    for x in priced.lines
                ],
                payments=[
                    selling.PaymentInput(
                        str(tender.id),
                        f"{priced.total:.2f}",
                        ref or (row.payment_ref or row.number),
                    )
                ],
                order_type=row.order_type,
                zone_id=str(row.zone_id or ""),
                delivery_address=row.address or "",
                contact_name=row.customer_name,
                contact_phone=row.phone,
            ),
        )
        sale = db.get(Sale, done.sale_id)
        assert sale is not None  # noqa: S101  (just made)
        row.sale_id, row.order_id = sale.id, sale.order_id
        kitchen = db.get(Order, sale.order_id) if sale.order_id else None
        if kitchen is not None:  # the kitchen and collection see who it's for
            kitchen.name, kitchen.phone = row.customer_name[:80], row.phone
    row.status, row.decided_by, row.decided_at = "accepted", actor.user_id, now
    db.flush()
    common.audit(db, actor, "bot.accept", "pos_bot_order", row.id, number=row.number)
    _decided(db, row)
    return row


def _collection_order(db: Session, actor: Actor, row: BotOrder, priced: Quote) -> uuid.UUID:
    """A takeaway paid on collection: an open order for the kitchen, which the till pays
    from its Tabs list when the customer collects."""
    today = clock.today()
    order = Order(
        branch_id=row.branch_id,
        order_type="takeaway",
        display_no=orders.next_display_no(db, row.branch_id, today),
        business_day=today,
        name=row.customer_name[:80],
        phone=row.phone,
        opened_by=actor.user_id,
        opened_at=clock.now(),
    )
    db.add(order)
    db.flush()
    for x in priced.lines:
        db.add(
            OrderLine(
                order_id=order.id,
                product_id=uuid.UUID(x["product_id"]),
                quantity=Decimal(x["quantity"]),
                modifiers=list(x.get("modifiers") or []),
                note=x.get("note") or None,
                added_by=actor.user_id,
                added_at=clock.now(),
            )
        )
    db.flush()
    orders.send_pending(db, order)
    return order.id


def reject(
    db: Session, actor: Actor, register_id: uuid.UUID, bot_order_id: uuid.UUID, *, reason: str
) -> None:
    register, _ = _till(db, actor, register_id)
    row = _locked(db, bot_order_id, register.branch_id)
    text = " ".join(reason.split())[:300]
    if len(text) < 3:
        raise ValidationFailed(field_errors={"reject_reason": "Say why, for the customer."})
    row.status, row.reject_reason = "rejected", text
    row.decided_by, row.decided_at = actor.user_id, clock.now()
    db.flush()
    common.audit(db, actor, "bot.reject", "pos_bot_order", row.id, number=row.number, reason=text)
    _decided(db, row)


def receipts(db: Session, rows: list[BotOrder]) -> dict[uuid.UUID, Any]:
    """The transfer receipt the chat bot sent with each order, when there is one
    (ADR 0038). Pending ones are still being scanned."""
    from app.files import service as files  # noqa: PLC0415  (only the queue needs it)

    out: dict[uuid.UUID, Any] = {}
    for r in rows:
        found = files.current_file(db, purpose_key="pos_transfer_receipt", entity_id=str(r.id))
        if found is not None:
            out[r.id] = found
    return out


def payment_label(row: BotOrder) -> str:
    label = PAYMENT_LABELS[row.payment]
    return (
        f"{label} · ref {row.payment_ref}" if row.payment == "online" and row.payment_ref else label
    )


def accepted_labels(db: Session, rows: list[BotOrder]) -> dict[uuid.UUID, str]:
    labels = {
        "accepted": "Accepted",
        "preparing": "Preparing",
        "ready": "Ready for collection",
        "completed": "Completed",
        "cancelled": "Cancelled",
    }
    out: dict[uuid.UUID, str] = defaultdict(str)
    for r in rows:
        out[r.id] = labels.get(status_of(db, r), "")
    return out


# ------------------------------------------------------------------ the bot's account


@dataclass(frozen=True, slots=True)
class BotAccount:
    user_id: uuid.UUID | None
    name: str | None
    keys: list[Any]
    last_call: datetime | None

    @property
    def connected(self) -> bool:
        return bool(self.keys)


def account(db: Session, actor: Actor) -> BotAccount:
    common.require(db, actor, common.SETTINGS)
    settings = common.settings(db)
    if settings.bot_user_id is None:
        return BotAccount(None, None, [], None)
    keys = identity.service_account_keys(db, settings.bot_user_id)
    last = max((k.last_used_at for k in keys if k.last_used_at), default=None)
    return BotAccount(
        settings.bot_user_id,
        selling.names(db, {settings.bot_user_id}).get(settings.bot_user_id),
        keys,
        last,
    )


def set_up(db: Session, actor: Actor) -> uuid.UUID:
    """Make the Restaurant bot's service account (no password: it can't sign in) and give
    it the Restaurant bot role (decided before 15f)."""
    common.require(db, actor, common.SETTINGS)
    settings: PosSettings = common.settings(db)
    user_id = identity.create_service_account(
        db, actor, name="Restaurant bot", handle="restaurant-bot"
    )
    authz.grant_service_role(
        db, actor, user_id=user_id, template_key=BOT_ROLE, reason="Set up from POS Setup"
    )
    settings.bot_user_id = user_id
    db.flush()
    common.audit(db, actor, "bot.set_up", "user", user_id)
    return user_id


def new_key(db: Session, actor: Actor) -> str:
    """A new API key for the bot, shown once."""
    common.require(db, actor, common.SETTINGS)
    settings = common.settings(db)
    if settings.bot_user_id is None:
        raise Conflict("Set up the bot first.")
    return identity.create_service_account_key(
        db,
        actor,
        settings.bot_user_id,
        name=f"Restaurant bot {clock.today():%d %b %Y}",
        permissions=BOT_PERMISSIONS,
    )


def revoke_key(db: Session, actor: Actor, key_id: uuid.UUID) -> None:
    common.require(db, actor, common.SETTINGS)
    settings = common.settings(db)
    if settings.bot_user_id is None:
        raise NotFound()
    identity.revoke_service_account_key(db, actor, settings.bot_user_id, key_id)
