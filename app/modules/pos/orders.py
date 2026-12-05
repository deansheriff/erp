"""Restaurant orders (ADR 0037, stage 15d): the floor of tables, tabs, rounds sent to the
kitchen as one ticket per station, the bill, and voids. Waiters (`pos.order.take`) work
the tabs of their branch without a shift; the cashier's till takes the payment, which
completes the sale and closes the tab. Quick sales with kitchen items get an order too,
already paid, so the kitchen sees them."""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.schemas import Actor
from app.modules.pos import common, restaurant, selling
from app.modules.pos.models import (
    Approval,
    BranchPrice,
    BranchSettings,
    DiningTable,
    KitchenTicket,
    Modifier,
    Order,
    OrderLine,
    Product,
    Station,
)
from app.org.models import Branch

TAKE = "pos.order.take"
LIVE = ("open", "bill_printed")
ZERO = common.ZERO
STATUS_LABELS = {
    "open": "Open",
    "bill_printed": "Bill printed",
    "paid": "Paid",
    "voided": "Voided",
}
LINE_LABELS = {"pending": "Not sent", "sent": "Sent", "voided": "Voided"}


# ------------------------------------------------------------------ who and where


def require_at(db: Session, actor: Actor, branch_id: uuid.UUID) -> None:
    common.require(db, actor, TAKE)
    if not selling.works_at(db, actor, branch_id):
        raise PermissionDenied("You take orders at your own branch.")


def branch_for(db: Session, actor: Actor, wanted: uuid.UUID | None) -> uuid.UUID | None:
    """The branch whose floor the actor sees: their own, or any for a POS Manager."""
    common.require(db, actor, TAKE)
    if wanted and selling.works_at(db, actor, wanted):
        return wanted
    home = selling.home_branch(db, actor)
    if home is not None:
        return home
    if selling.any_branch(db, actor):
        return next(iter(restaurant_branches(db)), None)
    return None


def restaurant_branches(db: Session) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(BranchSettings.branch_id)
            .join(Branch, Branch.id == BranchSettings.branch_id)
            .where(BranchSettings.is_restaurant, Branch.is_active)
            .order_by(Branch.name)
        )
    )


def _order(db: Session, order_id: uuid.UUID, *, lock: bool = False) -> Order:
    query = select(Order).where(Order.id == order_id)
    if lock:
        query = query.with_for_update()
    row = db.scalars(query).first()
    if row is None:
        raise NotFound()
    return row


def _live(order: Order) -> None:
    if order.status not in LIVE:
        raise Conflict(f"This order is {STATUS_LABELS[order.status].lower()}.")


def next_display_no(db: Session, branch_id: uuid.UUID, day: date) -> int:
    """#1, #2… per branch per day, for the kitchen and collection. The branch's settings
    row is locked so two orders don't take the same number."""
    db.scalars(
        select(BranchSettings).where(BranchSettings.branch_id == branch_id).with_for_update()
    ).first()
    top = db.scalar(
        select(func.max(Order.display_no)).where(
            Order.branch_id == branch_id, Order.business_day == day
        )
    )
    return (top or 0) + 1


# ------------------------------------------------------------------ the floor


@dataclass(frozen=True, slots=True)
class TableCard:
    table: DiningTable
    order: Order | None
    total: Decimal
    waiter: str | None
    ready: int  # tickets waiting to be served

    @property
    def state(self) -> str:
        if self.order is None:
            return "free"
        return self.order.status


@dataclass(frozen=True, slots=True)
class ReadyOrder:
    order: Order
    table: str | None
    stations: list[str]
    tickets: list[uuid.UUID]


@dataclass
class Floor:
    branch_id: uuid.UUID
    branch: str
    areas: dict[str, list[TableCard]] = field(default_factory=dict)
    ready: list[ReadyOrder] = field(default_factory=list)
    free: int = 0
    open: int = 0
    covers: int = 0


def live_orders(db: Session, branch_id: uuid.UUID) -> list[Order]:
    return list(
        db.scalars(
            select(Order)
            .where(Order.branch_id == branch_id, Order.status.in_(LIVE))
            .order_by(Order.opened_at)
        )
    )


def order_totals(db: Session, order_ids: list[uuid.UUID]) -> dict[uuid.UUID, Decimal]:
    """Each order's goods at today's prices (live lines only)."""
    lines = list(
        db.scalars(
            select(OrderLine).where(OrderLine.order_id.in_(order_ids), OrderLine.status != "voided")
        )
    )
    if not lines:
        return {}
    orders = {o.id: o for o in db.scalars(select(Order).where(Order.id.in_(order_ids)))}
    out: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    prices = _Prices(db)
    for line in lines:
        out[line.order_id] += prices.amount(line, orders[line.order_id].branch_id)
    return dict(out)


def ready_orders(db: Session, branch_id: uuid.UUID) -> list[ReadyOrder]:
    rows = db.execute(
        select(KitchenTicket, Order, Station.name)
        .join(Order, Order.id == KitchenTicket.order_id)
        .join(Station, Station.id == KitchenTicket.station_id)
        .where(KitchenTicket.branch_id == branch_id, KitchenTicket.status == "ready")
        .order_by(KitchenTicket.ready_at)
    ).all()
    tables = {
        t.id: t.name
        for t in db.scalars(select(DiningTable).where(DiningTable.branch_id == branch_id))
    }
    grouped: dict[uuid.UUID, ReadyOrder] = {}
    for ticket, order, station in rows:
        if order.id not in grouped:
            grouped[order.id] = ReadyOrder(
                order, tables.get(order.table_id) if order.table_id else None, [], []
            )
        if station not in grouped[order.id].stations:
            grouped[order.id].stations.append(station)
        grouped[order.id].tickets.append(ticket.id)
    return list(grouped.values())


def floor(db: Session, actor: Actor, branch_id: uuid.UUID) -> Floor:
    require_at(db, actor, branch_id)
    branch = db.get(Branch, branch_id)
    if branch is None:
        raise NotFound()
    orders = {o.table_id: o for o in live_orders(db, branch_id) if o.table_id}
    totals = order_totals(db, [o.id for o in orders.values()])
    who = selling.names(db, {o.opened_by for o in orders.values()})
    ready_count: dict[uuid.UUID, int] = dict(
        db.execute(
            select(KitchenTicket.order_id, func.count())
            .where(KitchenTicket.branch_id == branch_id, KitchenTicket.status == "ready")
            .group_by(KitchenTicket.order_id)
        ).all()
    )
    view = Floor(branch_id, branch.name)
    for t in restaurant.tables(db, branch_id, active_only=True):
        o = orders.get(t.id)
        card = TableCard(
            t,
            o,
            totals.get(o.id, ZERO) if o else ZERO,
            who.get(o.opened_by) if o else None,
            ready_count.get(o.id, 0) if o else 0,
        )
        view.areas.setdefault(t.area, []).append(card)
        if o is None:
            view.free += 1
        else:
            view.open += 1
            view.covers += o.covers
    view.ready = ready_orders(db, branch_id)
    return view


# ------------------------------------------------------------------ prices


class _Prices:
    """Branch prices and modifier prices, loaded once."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.products: dict[uuid.UUID, Product] = {}
        self.own: dict[tuple[uuid.UUID, uuid.UUID], BranchPrice] = {}
        self.modifiers: dict[str, Modifier] = {}

    def product(self, product_id: uuid.UUID) -> Product:
        if product_id not in self.products:
            row = self.db.get(Product, product_id)
            assert row is not None  # noqa: S101  (foreign key)
            self.products[product_id] = row
        return self.products[product_id]

    def listed(self, product_id: uuid.UUID, branch_id: uuid.UUID) -> Decimal:
        key = (product_id, branch_id)
        if key not in self.own:
            row = self.db.scalars(
                select(BranchPrice).where(
                    BranchPrice.product_id == product_id, BranchPrice.branch_id == branch_id
                )
            ).first()
            if row is not None:
                self.own[key] = row
        mine = self.own.get(key)
        if mine is not None and mine.price is not None:
            return mine.price
        return self.product(product_id).price

    def modifier_rows(self, ids: list[str]) -> list[Modifier]:
        missing = [i for i in ids if i not in self.modifiers]
        if missing:
            for m in self.db.scalars(
                select(Modifier).where(
                    Modifier.id.in_([common.uuid_or_none(i) for i in missing if i])
                )
            ):
                self.modifiers[str(m.id)] = m
        return [self.modifiers[i] for i in ids if i in self.modifiers]

    def unit(self, line: OrderLine, branch_id: uuid.UUID) -> Decimal:
        extra = sum((m.price for m in self.modifier_rows(list(line.modifiers))), ZERO)
        return self.listed(line.product_id, branch_id) + extra

    def amount(self, line: OrderLine, branch_id: uuid.UUID) -> Decimal:
        return (line.quantity * self.unit(line, branch_id)).quantize(common.CENT)


# ------------------------------------------------------------------ a tab


def open_tab(
    db: Session, actor: Actor, table_id: uuid.UUID, *, covers: str, name: str = ""
) -> uuid.UUID:
    table = db.get(DiningTable, table_id)
    if table is None or not table.is_active:
        raise NotFound()
    require_at(db, actor, table.branch_id)
    if not restaurant.is_restaurant(db, table.branch_id):
        raise Conflict("Switch this branch to a restaurant in its POS settings first.")
    text = covers.strip() or "0"
    if not text.isdigit() or not 1 <= int(text) <= 99:
        raise ValidationFailed(field_errors={"covers": "Enter how many are eating, 1 to 99."})
    today = clock.today()
    number = next_display_no(db, table.branch_id, today)
    taken = db.scalar(select(Order.id).where(Order.table_id == table.id, Order.status.in_(LIVE)))
    if taken:
        raise Conflict(f"Table {table.name} already has a tab.")
    row = Order(
        branch_id=table.branch_id,
        table_id=table.id,
        order_type="dine_in",
        display_no=number,
        business_day=today,
        covers=int(text),
        name=" ".join(name.split())[:80] or None,
        opened_by=actor.user_id,
        opened_at=clock.now(),
    )
    db.add(row)
    db.flush()
    common.audit(db, actor, "order.open", "pos_order", row.id, table=table.name, covers=int(text))
    return row.id


@dataclass(frozen=True, slots=True)
class LineView:
    line: OrderLine
    name: str
    modifiers: str
    unit: Decimal
    amount: Decimal
    station: str | None
    ticket_status: str | None


@dataclass
class TabView:
    order: Order
    table: DiningTable | None
    branch: str
    opened_by: str
    lines: list[LineView]
    goods: Decimal
    charges: restaurant.Charges
    rounds: int

    @property
    def total(self) -> Decimal:
        return self.goods + self.charges.total

    @property
    def pending(self) -> list[LineView]:
        return [x for x in self.lines if x.line.status == "pending"]

    @property
    def sent(self) -> bool:
        return any(x.line.status == "sent" for x in self.lines)


def tab_view(db: Session, actor: Actor, order_id: uuid.UUID) -> TabView:
    order = _order(db, order_id)
    require_at(db, actor, order.branch_id)
    return _tab(db, order)


def _tab(db: Session, order: Order) -> TabView:
    prices = _Prices(db)
    stations = {s.id: s.name for s in db.scalars(select(Station))}
    tickets = {
        t.id: t.status
        for t in db.scalars(select(KitchenTicket).where(KitchenTicket.order_id == order.id))
    }
    rows = list(
        db.scalars(
            select(OrderLine)
            .where(OrderLine.order_id == order.id)
            .order_by(OrderLine.round, OrderLine.added_at)
        )
    )
    lines = []
    for line in rows:
        product = prices.product(line.product_id)
        mods = prices.modifier_rows(list(line.modifiers))
        lines.append(
            LineView(
                line,
                product.name,
                ", ".join(m.name for m in mods),
                prices.unit(line, order.branch_id),
                prices.amount(line, order.branch_id),
                stations.get(product.station_id) if product.station_id else None,
                tickets.get(line.ticket_id) if line.ticket_id else None,
            )
        )
    goods = sum((x.amount for x in lines if x.line.status != "voided"), ZERO)
    branch = db.get(Branch, order.branch_id)
    return TabView(
        order=order,
        table=db.get(DiningTable, order.table_id) if order.table_id else None,
        branch=branch.name if branch else "",
        opened_by=selling.names(db, {order.opened_by}).get(order.opened_by, ""),
        lines=lines,
        goods=goods,
        charges=restaurant.charges(db, order.branch_id, order.order_type, goods, clock.today()),
        rounds=max((x.line.round for x in lines), default=0),
    )


def _available(db: Session, product: Product, branch_id: uuid.UUID) -> None:
    if not product.is_active:
        raise ValidationFailed(field_errors={"product_id": "That product isn't sold any more."})
    own = db.scalars(
        select(BranchPrice).where(
            BranchPrice.product_id == product.id, BranchPrice.branch_id == branch_id
        )
    ).first()
    if own is not None and not own.is_available:
        raise Conflict(f"{product.name} isn't available at this branch.")


def add_line(
    db: Session,
    actor: Actor,
    order_id: uuid.UUID,
    *,
    product_id: str,
    quantity: str = "1",
    modifier_ids: list[str] | None = None,
    note: str = "",
) -> uuid.UUID:
    """Add to the tab's next round. The same product with the same options and note adds
    to the unsent line."""
    order = _order(db, order_id, lock=True)
    require_at(db, actor, order.branch_id)
    _live(order)
    product = db.get(Product, common.uuid_or_none(product_id) or uuid.uuid4())
    if product is None:
        raise ValidationFailed(field_errors={"product_id": "Choose a product."})
    _available(db, product, order.branch_id)
    amount = selling.parse_quantity(quantity)
    if amount is None:
        raise ValidationFailed(field_errors={"quantity": "Enter a quantity."})
    chosen = restaurant.choose(db, product, modifier_ids or [])
    ids = [str(m.id) for m in chosen.modifiers]
    text = restaurant.clean_note(note)
    rounds = db.scalar(
        select(func.max(OrderLine.round)).where(
            OrderLine.order_id == order.id, OrderLine.status != "pending"
        )
    )
    next_round = (rounds or 0) + 1
    same = db.scalars(
        select(OrderLine).where(
            OrderLine.order_id == order.id,
            OrderLine.status == "pending",
            OrderLine.product_id == product.id,
        )
    ).all()
    match = next((x for x in same if list(x.modifiers) == ids and x.note == text), None)
    if match is not None:
        match.quantity += amount
        row = match
    else:
        row = OrderLine(
            order_id=order.id,
            product_id=product.id,
            quantity=amount,
            modifiers=ids,
            note=text,
            round=next_round,
            added_by=actor.user_id,
            added_at=clock.now(),
        )
        db.add(row)
    if order.status == "bill_printed":
        order.status = "open"  # the bill is out of date
    db.flush()
    return row.id


def _line(db: Session, line_id: uuid.UUID) -> tuple[OrderLine, Order]:
    line = db.get(OrderLine, line_id)
    if line is None:
        raise NotFound()
    return line, _order(db, line.order_id, lock=True)


def change_pending(db: Session, actor: Actor, line_id: uuid.UUID, *, by: int) -> None:
    """Add or take one off a line not yet sent; at none it goes. No PIN needed."""
    line, order = _line(db, line_id)
    require_at(db, actor, order.branch_id)
    _live(order)
    if line.status != "pending":
        raise Conflict("That line has gone to the kitchen. Void it with a supervisor.")
    line.quantity += by
    if line.quantity <= 0:
        db.delete(line)
    if order.status == "bill_printed":
        order.status = "open"
    db.flush()


def send(db: Session, actor: Actor, order_id: uuid.UUID) -> int:
    """Send the tab's new lines: one ticket per station. Returns the tickets made."""
    order = _order(db, order_id, lock=True)
    require_at(db, actor, order.branch_id)
    _live(order)
    made = send_pending(db, order)
    if made < 0:
        raise Conflict("Nothing new to send.")
    common.audit(db, actor, "order.send", "pos_order", order.id, tickets=made)
    return made


def send_pending(db: Session, order: Order) -> int:
    """Turn an order's unsent lines into tickets, one per station; lines with no station
    are just marked sent. Returns the tickets made, or -1 if nothing was waiting."""
    pending = list(
        db.scalars(
            select(OrderLine).where(OrderLine.order_id == order.id, OrderLine.status == "pending")
        )
    )
    if not pending:
        return -1
    done = db.scalar(
        select(func.max(OrderLine.round)).where(
            OrderLine.order_id == order.id, OrderLine.status != "pending"
        )
    )
    this_round = (done or 0) + 1
    by_station: dict[uuid.UUID, list[OrderLine]] = defaultdict(list)
    for line in pending:
        product = db.get(Product, line.product_id)
        line.status, line.round = "sent", this_round
        if product is not None and product.station_id:
            by_station[product.station_id].append(line)
    now = clock.now()
    for station_id, lines in by_station.items():
        ticket = KitchenTicket(
            order_id=order.id,
            branch_id=order.branch_id,
            station_id=station_id,
            round=this_round,
            created_at=now,
        )
        db.add(ticket)
        db.flush()
        for line in lines:
            line.ticket_id = ticket.id
    db.flush()
    return len(by_station)


def print_bill(db: Session, actor: Actor, order_id: uuid.UUID) -> TabView:
    order = _order(db, order_id, lock=True)
    require_at(db, actor, order.branch_id)
    _live(order)
    view = _tab(db, order)
    if view.goods <= 0:
        raise Conflict("There's nothing on the tab to bill.")
    order.status, order.bill_printed_at = "bill_printed", clock.now()
    db.flush()
    common.audit(db, actor, "order.bill", "pos_order", order.id, total=str(view.total))
    return view


def bill_view(db: Session, actor: Actor, order_id: uuid.UUID) -> TabView:
    order = _order(db, order_id)
    require_at(db, actor, order.branch_id)
    return _tab(db, order)


# ------------------------------------------------------------------ voids


@dataclass(frozen=True, slots=True)
class VoidCheck:
    order: Order
    line: OrderLine | None
    needs_pin: bool
    amount: Decimal
    reason: str


def _reason(text: str) -> str:
    reason = " ".join(text.split())[:300]
    if len(reason) < 3:
        raise ValidationFailed(field_errors={"reason": "Say why it's being voided."})
    return reason


def check_void(
    db: Session, actor: Actor, order_id: uuid.UUID, line_id: uuid.UUID | None, reason: str
) -> VoidCheck:
    """What a void takes, before any PIN: a sent line, or an order with sent lines, needs
    a supervisor (ADR 0037). A reason is always required."""
    order = _order(db, order_id)
    require_at(db, actor, order.branch_id)
    _live(order)
    text = _reason(reason)
    prices = _Prices(db)
    if line_id is not None:
        line = db.get(OrderLine, line_id)
        if line is None or line.order_id != order.id:
            raise NotFound()
        if line.status == "voided":
            raise Conflict("That line is already voided.")
        return VoidCheck(
            order, line, line.status == "sent", prices.amount(line, order.branch_id), text
        )
    lines = list(
        db.scalars(
            select(OrderLine).where(OrderLine.order_id == order.id, OrderLine.status != "voided")
        )
    )
    return VoidCheck(
        order,
        None,
        any(x.status == "sent" for x in lines),
        sum((prices.amount(x, order.branch_id) for x in lines), ZERO),
        text,
    )


def void(db: Session, actor: Actor, check: VoidCheck, approval: Approval | None) -> None:
    """Void a line or the order, using the supervisor's approval when one is needed. A
    voided order moves no stock; wasted food is an inventory adjustment."""
    order = _order(db, check.order.id, lock=True)
    _live(order)
    if check.needs_pin and approval is None:
        raise PermissionDenied("A supervisor approves voiding what went to the kitchen.")
    now = clock.now()
    lines = (
        [check.line]
        if check.line is not None
        else list(
            db.scalars(
                select(OrderLine).where(
                    OrderLine.order_id == order.id, OrderLine.status != "voided"
                )
            )
        )
    )
    for line in lines:
        assert line is not None  # noqa: S101  (a line void names its line)
        line.status, line.void_reason = "voided", check.reason
    db.flush()
    _close_done_tickets(db, {x.ticket_id for x in lines if x and x.ticket_id})
    if check.line is None:
        order.status, order.void_reason, order.closed_at = "voided", check.reason, now
    elif order.status == "bill_printed":
        order.status = "open"
    if approval is not None:
        approval.amount, approval.used_at = check.amount, now
    db.flush()
    common.audit(
        db,
        actor,
        "order.void_line" if check.line else "order.void",
        "pos_order",
        order.id,
        line=str(check.line.id) if check.line else None,
        amount=str(check.amount),
        reason=check.reason,
        approved_by=str(approval.approved_by) if approval else None,
    )


def _close_done_tickets(db: Session, ticket_ids: set[uuid.UUID | None]) -> None:
    """A ticket whose lines are all voided has nothing left to cook."""
    for ticket_id in {t for t in ticket_ids if t}:
        live = db.scalar(
            select(func.count())
            .select_from(OrderLine)
            .where(OrderLine.ticket_id == ticket_id, OrderLine.status != "voided")
        )
        if not live:
            ticket = db.get(KitchenTicket, ticket_id)
            if ticket is not None and ticket.status != "done":
                ticket.status, ticket.done_at = "done", clock.now()
    db.flush()


# ------------------------------------------------------------------ paying at the till


@dataclass(frozen=True, slots=True)
class TillTab:
    order: Order
    table: str | None
    total: Decimal
    lines: list[LineView]


def till_tabs(db: Session, branch_id: uuid.UUID) -> list[TillTab]:
    """Open tabs at a branch, for the cashier to pay."""
    out = []
    tables = {
        t.id: t.name
        for t in db.scalars(select(DiningTable).where(DiningTable.branch_id == branch_id))
    }
    for order in live_orders(db, branch_id):
        view = _tab(db, order)
        if view.goods <= 0:
            continue
        out.append(
            TillTab(
                order,
                tables.get(order.table_id) if order.table_id else None,
                view.total,
                [x for x in view.lines if x.line.status != "voided"],
            )
        )
    return out


def for_payment(
    db: Session, order_id: uuid.UUID, branch_id: uuid.UUID
) -> tuple[Order, list[OrderLine]]:
    """Lock a tab for its payment at a till of its branch, sending anything unsent; returns
    it with its live lines."""
    order = _order(db, order_id, lock=True)
    if order.branch_id != branch_id:
        raise Conflict("Pay a tab at a till of its own branch.")
    _live(order)
    send_pending(db, order)
    lines = list(
        db.scalars(
            select(OrderLine)
            .where(OrderLine.order_id == order.id, OrderLine.status == "sent")
            .order_by(OrderLine.round, OrderLine.added_at)
        )
    )
    if not lines:
        raise Conflict("There's nothing on this tab to pay.")
    return order, lines


def mark_paid(order: Order, at: datetime) -> None:
    order.status, order.closed_at = "paid", at
