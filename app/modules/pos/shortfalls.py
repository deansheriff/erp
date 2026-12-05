"""Short stock (ADR 0037, stage 15d): ingredients a sale used that weren't on hand. Someone
with `pos.shortfall.resolve` takes each out once the stock is there, which posts its own
journal (cost of sales against inventory, source `pos`), or dismisses it with a reason."""

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.identity.schemas import Actor
from app.modules.finance import service as finance
from app.modules.pos import common, selling
from app.modules.pos.models import Sale, SaleLine, Shortfall
from app.org.models import Branch

RESOLVE = "pos.shortfall.resolve"
STATUS_LABELS = {"open": "Open", "taken": "Taken out", "dismissed": "Dismissed"}
STATUS_TONES = {"open": "warning", "taken": "success", "dismissed": "neutral"}


@dataclass(frozen=True, slots=True)
class Filters:
    status: str = "open"
    branch_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class Row:
    shortfall: Shortfall
    item: finance.StockItem | None
    branch: str
    warehouse: str
    sale: str | None
    product: str | None
    on_hand: Decimal
    resolved_by: str | None
    journal: str | None

    @property
    def can_take(self) -> bool:
        return self.shortfall.status == "open" and self.on_hand >= self.shortfall.quantity


@dataclass(frozen=True, slots=True)
class Summary:
    open: int
    items: int
    branches: int


def listing(db: Session, actor: Actor, filters: Filters) -> tuple[list[Row], Summary]:
    common.require(db, actor, RESOLVE)
    query = select(Shortfall).order_by(Shortfall.created_at.desc()).limit(500)
    if filters.status in STATUS_LABELS:
        query = query.where(Shortfall.status == filters.status)
    if filters.branch_id:
        query = query.where(Shortfall.branch_id == filters.branch_id)
    rows = list(db.scalars(query))
    link = finance.link()
    items = {i: link.item(db, i) for i in {r.item_id for r in rows}}
    warehouses = dict(link.warehouses(db))
    branches = dict(db.execute(select(Branch.id, Branch.name)).all())
    sales = dict(
        db.execute(
            select(Sale.id, Sale.number).where(Sale.id.in_({r.sale_id for r in rows if r.sale_id}))
        ).all()
    )
    products = dict(
        db.execute(
            select(SaleLine.id, SaleLine.description).where(
                SaleLine.id.in_({r.sale_line_id for r in rows if r.sale_line_id})
            )
        ).all()
    )
    who = selling.names(db, {r.resolved_by for r in rows})
    journals = finance.statuses(db, "pos", [r.id for r in rows if r.journal_id])
    held: dict[tuple[uuid.UUID, uuid.UUID], Decimal] = {}
    out = []
    for r in rows:
        key = (r.item_id, r.warehouse_id)
        if r.status == "open" and key not in held:
            held[key] = link.on_hand(db, r.item_id, r.warehouse_id)
        out.append(
            Row(
                r,
                items.get(r.item_id),
                branches.get(r.branch_id, ""),
                warehouses.get(r.warehouse_id, ""),
                sales.get(r.sale_id) if r.sale_id else None,
                products.get(r.sale_line_id) if r.sale_line_id else None,
                held.get(key, common.ZERO),
                who.get(r.resolved_by) if r.resolved_by else None,
                journals.get(r.id, ("", None))[1],
            )
        )
    summary_query = select(
        func.count(),
        func.count(func.distinct(Shortfall.item_id)),
        func.count(func.distinct(Shortfall.branch_id)),
    ).where(Shortfall.status == "open")
    count, item_count, branch_count = db.execute(summary_query).one()
    return out, Summary(count, item_count, branch_count)


def open_count(db: Session) -> int:
    return (
        db.scalar(select(func.count()).select_from(Shortfall).where(Shortfall.status == "open"))
        or 0
    )


def _locked(db: Session, shortfall_id: uuid.UUID) -> Shortfall:
    row = db.scalars(
        select(Shortfall).where(Shortfall.id == shortfall_id).with_for_update()
    ).first()
    if row is None:
        raise NotFound()
    if row.status != "open":
        raise Conflict("This shortfall is already resolved.")
    return row


def take_out(db: Session, actor: Actor, shortfall_id: uuid.UUID, *, on: date | None = None) -> None:
    """Take the stock out now it's there, and post cost of sales against inventory."""
    common.require(db, actor, RESOLVE)
    row = _locked(db, shortfall_id)
    day = on or clock.today()
    link = finance.link()
    item = link.item(db, row.item_id)
    assert item is not None  # noqa: S101  (foreign key)
    held = link.on_hand(db, row.item_id, row.warehouse_id)
    if held < row.quantity:
        raise Conflict(
            f"Only {held.normalize():f} {item.unit} of {item.name} is on hand. "
            "Receive or move stock in first."
        )
    number = f"SHORT-{str(row.id)[:8].upper()}"
    source = finance.StockSource("sale", "pos_shortfall", row.id, number, day, actor.user_id)
    try:
        cost = link.move_out(
            db, source, finance.StockLine("shortfall", row.item_id, row.warehouse_id, row.quantity)
        )
    except ValidationFailed as exc:
        raise Conflict(next(iter((exc.field_errors or {}).values()), "Check the stock.")) from exc
    if cost:
        journal = finance.post_document_journal(
            db,
            source_id=row.id,
            journal_date=day,
            memo=f"POS short stock taken out: {item.name}",
            lines=[
                (_code(db, item.cogs_account_id), None, cost, common.ZERO),
                (_code(db, item.inventory_account_id), None, common.ZERO, cost),
            ],
            poster=actor.user_id,
            source="pos",
        )
        row.journal_id = journal.id
        link.set_journal(db, "pos_shortfall", row.id, journal.id)
    row.status, row.cost = "taken", cost
    row.resolved_by, row.resolved_at = actor.user_id, clock.now()
    db.flush()
    common.audit(
        db,
        actor,
        "shortfall.take",
        "pos_shortfall",
        row.id,
        item=item.code,
        quantity=str(row.quantity),
        cost=str(cost),
    )


def _code(db: Session, account_id: uuid.UUID) -> str:
    account = next((a for a in finance.all_accounts(db) if a.id == account_id), None)
    if account is None:
        raise Conflict("An account this item posts to is missing.")
    return account.code


def dismiss(db: Session, actor: Actor, shortfall_id: uuid.UUID, *, reason: str) -> None:
    """Close a shortfall without moving stock, such as when a count already corrected it."""
    common.require(db, actor, RESOLVE)
    row = _locked(db, shortfall_id)
    text = " ".join(reason.split())[:300]
    if len(text) < 5:
        raise ValidationFailed(field_errors={"reason": "Say why it's dismissed."})
    row.status, row.reason = "dismissed", text
    row.resolved_by, row.resolved_at = actor.user_id, clock.now()
    db.flush()
    common.audit(db, actor, "shortfall.dismiss", "pos_shortfall", row.id, reason=text)
