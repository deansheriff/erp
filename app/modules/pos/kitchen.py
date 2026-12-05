"""The kitchen screen (ADR 0037, stage 15d): a branch's tickets for a station, moved from
new to preparing to ready to done. Waiters and the cashier see ready orders on the floor,
and a waiter can mark a ready ticket served."""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied
from app.identity.schemas import Actor
from app.modules.pos import common, orders, selling
from app.modules.pos.models import (
    DiningTable,
    KitchenTicket,
    Modifier,
    Order,
    OrderLine,
    Product,
    Station,
)
from app.org.models import Branch

USE = "pos.kitchen.use"
NEXT = {"new": "preparing", "preparing": "ready", "ready": "done"}
STATUS_LABELS = {"new": "New", "preparing": "Preparing", "ready": "Ready", "done": "Done"}
ACTION_LABELS = {"new": "Start", "preparing": "Ready", "ready": "Done"}


def require_at(db: Session, actor: Actor, branch_id: uuid.UUID) -> None:
    common.require(db, actor, USE)
    if not selling.works_at(db, actor, branch_id):
        raise PermissionDenied("You work the kitchen of your own branch.")


def branch_for(db: Session, actor: Actor, wanted: uuid.UUID | None) -> uuid.UUID | None:
    common.require(db, actor, USE)
    if wanted and selling.works_at(db, actor, wanted):
        return wanted
    home = selling.home_branch(db, actor)
    if home is not None:
        return home
    if selling.any_branch(db, actor):
        return next(iter(orders.restaurant_branches(db)), None)
    return None


@dataclass(frozen=True, slots=True)
class TicketLine:
    name: str
    quantity: str
    modifiers: list[str]
    note: str | None
    voided: bool


@dataclass(frozen=True, slots=True)
class Ticket:
    ticket: KitchenTicket
    order: Order
    station: str
    where: str  # "Table T4" or "Takeaway"
    lines: list[TicketLine]

    @property
    def label(self) -> str:
        return f"#{self.order.display_no}"

    def minutes(self, now: datetime) -> int:
        return max(0, int((now - self.ticket.created_at).total_seconds() // 60))


@dataclass
class Board:
    branch_id: uuid.UUID
    branch: str
    stations: list[Station]
    station_id: uuid.UUID | None
    columns: dict[str, list[Ticket]] = field(default_factory=dict)
    now: datetime = field(default_factory=clock.now)

    @property
    def ticket_ids(self) -> list[str]:
        return [str(t.ticket.id) for c in self.columns.values() for t in c]


def _where(order: Order, tables: dict[uuid.UUID, str]) -> str:
    if order.table_id and order.table_id in tables:
        return f"Table {tables[order.table_id]}"
    return common.ORDER_TYPE_LABELS.get(order.order_type, order.order_type)


def tickets(db: Session, rows: list[KitchenTicket]) -> list[Ticket]:
    """Tickets with their order, station and lines, oldest first."""
    if not rows:
        return []
    order_rows = {
        o.id: o for o in db.scalars(select(Order).where(Order.id.in_({r.order_id for r in rows})))
    }
    stations = {s.id: s.name for s in db.scalars(select(Station))}
    tables = {
        t.id: t.name
        for t in db.scalars(
            select(DiningTable).where(
                DiningTable.id.in_({o.table_id for o in order_rows.values() if o.table_id})
            )
        )
    }
    by_ticket: dict[uuid.UUID, list[OrderLine]] = defaultdict(list)
    for line in db.scalars(
        select(OrderLine)
        .where(OrderLine.ticket_id.in_([r.id for r in rows]))
        .order_by(OrderLine.added_at)
    ):
        assert line.ticket_id is not None  # noqa: S101  (filtered above)
        by_ticket[line.ticket_id].append(line)
    products = {
        p.id: p.name
        for p in db.scalars(
            select(Product).where(
                Product.id.in_({x.product_id for ls in by_ticket.values() for x in ls})
            )
        )
    }
    modifier_ids = {
        common.uuid_or_none(m) for ls in by_ticket.values() for x in ls for m in x.modifiers
    }
    modifiers = {
        str(m.id): m.name
        for m in db.scalars(select(Modifier).where(Modifier.id.in_(modifier_ids - {None})))
    }
    out = []
    for r in sorted(rows, key=lambda t: t.created_at):
        order = order_rows[r.order_id]
        out.append(
            Ticket(
                r,
                order,
                stations.get(r.station_id, ""),
                _where(order, tables),
                [
                    TicketLine(
                        products.get(x.product_id, ""),
                        f"{x.quantity.normalize():f}",
                        [modifiers.get(m, "") for m in x.modifiers],
                        x.note,
                        x.status == "voided",
                    )
                    for x in by_ticket[r.id]
                ],
            )
        )
    return out


def board(db: Session, actor: Actor, branch_id: uuid.UUID, station_id: uuid.UUID | None) -> Board:
    require_at(db, actor, branch_id)
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise NotFound()
    stations = list(
        db.scalars(
            select(Station).where(Station.is_active).order_by(Station.position, Station.name)
        )
    )
    if station_id is not None and station_id not in {s.id for s in stations}:
        station_id = None
    query = select(KitchenTicket).where(
        KitchenTicket.branch_id == branch_id, KitchenTicket.status != "done"
    )
    if station_id is not None:
        query = query.where(KitchenTicket.station_id == station_id)
    view = Board(branch_id, branch.name, stations, station_id)
    view.columns = {"new": [], "preparing": [], "ready": []}
    for t in tickets(db, list(db.scalars(query))):
        view.columns[t.ticket.status].append(t)
    return view


def advance(db: Session, actor: Actor, ticket_id: uuid.UUID, *, current: str) -> str:
    """Move a ticket on one step. `current` is the status the screen showed, so a second
    tap on a stale screen does nothing rather than skipping a step."""
    row = db.scalars(
        select(KitchenTicket).where(KitchenTicket.id == ticket_id).with_for_update()
    ).first()
    if row is None:
        raise NotFound()
    require_at(db, actor, row.branch_id)
    return _move(db, actor, row, current)


def serve(db: Session, actor: Actor, ticket_id: uuid.UUID) -> None:
    """A waiter takes a ready ticket to the table."""
    row = db.scalars(
        select(KitchenTicket).where(KitchenTicket.id == ticket_id).with_for_update()
    ).first()
    if row is None:
        raise NotFound()
    orders.require_at(db, actor, row.branch_id)
    _move(db, actor, row, "ready")


def _move(db: Session, actor: Actor, row: KitchenTicket, current: str) -> str:
    if row.status != current:
        return row.status  # someone else moved it already
    if current not in NEXT:
        raise Conflict("This ticket is done.")
    now = clock.now()
    row.status = NEXT[current]
    if row.status == "preparing":
        row.started_at = now
    elif row.status == "ready":
        row.ready_at = now
    else:
        row.done_at = now
    db.flush()
    common.audit(db, actor, f"ticket.{row.status}", "pos_kitchen_ticket", row.id)
    return row.status
