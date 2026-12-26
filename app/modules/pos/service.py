"""What other modules may use from the point of sale (ADR 0037). The restaurant chat bot
(ADR 0038) reads restaurant branches, and, as the Restaurant bot service account set up
in POS Setup (15f), a branch's hours, menu and delivery zones and the orders it sent. It
sends orders to a branch's Incoming queue with their transfer receipt (16c), and hears
when a cashier accepts or rejects one."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.files import service as files
from app.identity import service as identity
from app.identity.schemas import Actor
from app.modules.pos import bot, common, delivery
from app.modules.pos import forecast_link as forecasts
from app.modules.pos.files import TRANSFER_RECEIPT
from app.modules.pos.models import BotOrder, BranchSettings, Sale
from app.org.models import Branch

__all__ = [
    "BotOrderDecision",
    "CustomerSale",
    "PlacedOrder",
    "RestaurantBranch",
    "attach_receipt",
    "bot_actor",
    "bot_orders_between",
    "branch_hours",
    "customer_sales",
    "forecasts",
    "menu",
    "on_bot_order_decided",
    "orders_for_phone",
    "phone_digits",
    "restaurant_branch",
    "restaurant_branches",
    "send_order",
    "zones",
]


@dataclass(frozen=True, slots=True)
class RestaurantBranch:
    id: uuid.UUID
    name: str


def restaurant_branches(db: Session) -> list[RestaurantBranch]:
    """Active branches whose POS settings mark them as restaurants."""
    rows = db.execute(
        select(Branch.id, Branch.name)
        .join(BranchSettings, BranchSettings.branch_id == Branch.id)
        .where(Branch.is_active, BranchSettings.is_restaurant)
        .order_by(Branch.name)
    ).all()
    return [RestaurantBranch(i, n) for i, n in rows]


def restaurant_branch(db: Session, branch_id: uuid.UUID) -> RestaurantBranch | None:
    return next((b for b in restaurant_branches(db) if b.id == branch_id), None)


def bot_actor(db: Session) -> Actor | None:
    """The Restaurant bot service account, once a POS Manager has set it up and while
    it's active; None otherwise."""
    user_id = common.settings(db).bot_user_id
    return identity.actor_for_user(db, user_id) if user_id else None


def branch_hours(db: Session, actor: Actor, branch_id: uuid.UUID) -> dict[str, Any] | None:
    """A branch's weekly hours, closed dates ahead and whether it's open now."""
    return next((b for b in bot.branches(db, actor) if b["id"] == str(branch_id)), None)


def menu(db: Session, actor: Actor, branch_id: uuid.UUID) -> dict[str, Any]:
    """Sections, products at the branch price (VAT included) with availability, and
    option groups."""
    return bot.menu(db, actor, branch_id)


def zones(db: Session, actor: Actor, branch_id: uuid.UUID) -> list[dict[str, Any]]:
    return bot.zones(db, actor, branch_id)


def phone_digits(phone: str) -> str:
    """The last ten digits, so 0803…, +234803… and 234803… match."""
    return delivery.digits(phone)


def orders_for_phone(db: Session, actor: Actor, phone: str, limit: int = 3) -> list[dict[str, Any]]:
    """The latest orders this bot sent for a phone, newest first, with their status."""
    wanted = delivery.digits(phone)
    if len(wanted) < 7:
        return []
    rows = db.scalars(
        select(BotOrder)
        .where(BotOrder.sent_by == actor.user_id)
        .order_by(BotOrder.received_at.desc())
        .limit(200)
    )
    found = [r for r in rows if delivery.digits(r.phone) == wanted][:limit]
    return [{**bot.describe(db, r), "received": r.received_at.isoformat()} for r in found]


@dataclass(frozen=True, slots=True)
class CustomerSale:
    number: str
    sold_at: datetime
    branch: str
    total: Decimal
    status: str  # completed, part_refunded or refunded


def customer_sales(db: Session, customer_id: uuid.UUID, *, limit: int = 5) -> list[CustomerSale]:
    """A finance customer's latest sales at every branch, newest first (ADR 0042: the
    customer panel). Callers check their own permission."""
    return [
        CustomerSale(s.number, s.sold_at, name, s.total, s.status)
        for s, name in db.execute(
            select(Sale, Branch.name)
            .join(Branch, Branch.id == Sale.branch_id)
            .where(Sale.customer_id == customer_id)
            .order_by(Sale.sold_at.desc(), Sale.number.desc())
            .limit(limit)
        ).all()
    ]


# ------------------------------------------------------------------ orders (ADR 0038, 16c)


@dataclass(frozen=True, slots=True)
class PlacedOrder:
    """An order sent to a branch's Incoming queue (or, for a dry run, priced only)."""

    number: str | None  # None on a dry run
    client_ref: str
    order_type: str
    payment: str
    lines: list[dict[str, Any]]  # name, options, quantity, unit, amount
    goods: Decimal
    service_charge: Decimal
    consumption_tax: Decimal
    delivery_fee: Decimal
    total: Decimal
    repeated: bool = False


def send_order(
    db: Session, actor: Actor, body: dict[str, Any], *, dry_run: bool = False
) -> PlacedOrder:
    """Send an order as the bot (the API's rules: branch open, products available, a
    delivery over its zone's minimum and paid first). A dry run checks and prices it the
    same way, then undoes it. Raises ValidationFailed or Conflict with what to fix."""
    savepoint = db.begin_nested()
    try:
        sent = bot.send(db, actor, body)
        q = sent.quote
        lines = [
            {
                "name": x["name"],
                "options": x.get("options") or "",
                "quantity": x["quantity"],
                "unit": x["unit"],
                "amount": f"{Decimal(x['unit']) * Decimal(x['quantity']):.2f}",
            }
            for x in (q.lines if not sent.repeated else sent.order.lines)
            if x.get("unit")
        ]
        placed = PlacedOrder(
            None if dry_run else sent.order.number,
            sent.order.client_ref,
            sent.order.order_type,
            sent.order.payment,
            lines,
            q.goods,
            q.charges.service_charge,
            q.charges.consumption_tax,
            q.fee.fee,
            q.total if not sent.repeated else sent.order.total,
            sent.repeated,
        )
    except Exception:
        savepoint.rollback()
        raise
    if dry_run:
        savepoint.rollback()
    else:
        savepoint.commit()
    return placed


def attach_receipt(
    db: Session, actor: Actor, client_ref: str, *, filename: str, mime: str | None, data: bytes
) -> uuid.UUID:
    """Keep the customer's transfer receipt with the bot's order, for the cashier. The
    files service checks its type and size and scans it."""
    row = db.scalars(
        select(BotOrder).where(BotOrder.client_ref == client_ref, BotOrder.sent_by == actor.user_id)
    ).first()
    if row is None:
        raise NotFound()
    return files.upload(
        db,
        actor,
        purpose_key=TRANSFER_RECEIPT.key,
        entity_id=str(row.id),
        filename=filename,
        declared_mime=mime,
        data=data,
    )


@dataclass(frozen=True, slots=True)
class BotOrderDecision:
    client_ref: str
    number: str
    status: str  # accepted or rejected
    reason: str | None


def on_bot_order_decided(listener: Callable[[Session, BotOrderDecision], None]) -> None:
    """Call `listener` in the same transaction when a cashier accepts or rejects a bot
    order."""

    if listener in _relays:
        return

    def relay(db: Session, row: BotOrder) -> None:
        listener(db, BotOrderDecision(row.client_ref, row.number, row.status, row.reject_reason))

    _relays[listener] = relay
    bot.on_decision(relay)


_relays: dict[Callable[[Session, BotOrderDecision], None], bot.DecisionListener] = {}


def bot_orders_between(
    db: Session, actor: Actor, start: Any, end: Any
) -> list[tuple[uuid.UUID, str]]:
    """(branch, incoming / accepted / rejected) for each order this bot sent in a period."""
    return [
        (branch_id, status)
        for branch_id, status in db.execute(
            select(BotOrder.branch_id, BotOrder.status).where(
                BotOrder.sent_by == actor.user_id,
                BotOrder.received_at >= start,
                BotOrder.received_at < end,
            )
        ).all()
    ]
