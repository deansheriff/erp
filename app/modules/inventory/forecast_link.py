"""What the forecasts look at in inventory (ADR 0043, 20b): each item in each warehouse,
how much of it was used lately, and whether it's restocked by transfer. Facts only; no
permission is checked here."""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.modules.inventory.models import Item, ItemValue, StockMove, Unit, Warehouse

ZERO = Decimal(0)
USED = ("sale", "sale_return", "issue")
MOVED = ("transfer_out", "transfer_in")
Key = tuple[uuid.UUID, uuid.UUID]  # item, warehouse


@dataclass(frozen=True, slots=True)
class Place:
    item_id: uuid.UUID
    code: str
    name: str
    unit: str
    warehouse_id: uuid.UUID
    warehouse: str
    on_hand: Decimal
    value: Decimal
    reorder_level: Decimal
    reorder_quantity: Decimal
    used: Decimal  # since the window began
    first_day: date | None  # its first movement here
    restocked_on: date | None
    restocked_from: uuid.UUID | None  # the warehouse, when the last restock was a transfer


def _transferred_out(db: Session, since: date) -> dict[Key, Decimal]:
    """What left for another warehouse. A transfer between two bins of one warehouse nets
    to nothing."""
    out: dict[Key, Decimal] = defaultdict(lambda: ZERO)
    for item_id, warehouse_id, net in db.execute(
        select(StockMove.item_id, StockMove.warehouse_id, func.sum(StockMove.quantity))
        .where(StockMove.kind.in_(MOVED), StockMove.move_date > since)
        .group_by(StockMove.source_id, StockMove.item_id, StockMove.warehouse_id)
    ).all():
        if net < 0:
            out[item_id, warehouse_id] -= net
    return dict(out)


def _restocks(db: Session) -> dict[Key, tuple[date, uuid.UUID | None]]:
    """The last delivery or transfer in: its day, and the warehouse a transfer came from."""
    sent = (
        select(StockMove.source_id, StockMove.item_id, StockMove.warehouse_id)
        .where(StockMove.kind == "transfer_out")
        .distinct()
        .subquery()
    )
    rows = db.execute(
        select(StockMove.item_id, StockMove.warehouse_id, StockMove.move_date, sent.c.warehouse_id)
        .outerjoin(
            sent,
            (StockMove.kind == "transfer_in")
            & (sent.c.source_id == StockMove.source_id)
            & (sent.c.item_id == StockMove.item_id),
        )
        .where(
            StockMove.kind.in_(("receipt", "transfer_in")),
            sent.c.warehouse_id.is_distinct_from(StockMove.warehouse_id),
        )
        .ext(distinct_on(StockMove.item_id, StockMove.warehouse_id))
        .order_by(
            StockMove.item_id,
            StockMove.warehouse_id,
            StockMove.move_date.desc(),
            StockMove.created_at.desc(),
            StockMove.id,
        )
    ).all()
    return {(item, warehouse): (day, origin) for item, warehouse, day, origin in rows}


def places(db: Session, since: date) -> list[Place]:
    """Every active item in every active warehouse it has been in, with what was used after
    `since`: sold and issued, less returns, plus what went to other warehouses."""
    used: dict[Key, Decimal] = defaultdict(lambda: ZERO)
    for item_id, warehouse_id, net in db.execute(
        select(StockMove.item_id, StockMove.warehouse_id, func.sum(StockMove.quantity))
        .where(StockMove.kind.in_(USED), StockMove.move_date > since)
        .group_by(StockMove.item_id, StockMove.warehouse_id)
    ).all():
        used[item_id, warehouse_id] -= net
    for key, quantity in _transferred_out(db, since).items():
        used[key] += quantity
    first = {
        (item, warehouse): day
        for item, warehouse, day in db.execute(
            select(
                StockMove.item_id, StockMove.warehouse_id, func.min(StockMove.move_date)
            ).group_by(StockMove.item_id, StockMove.warehouse_id)
        ).all()
    }
    restocks = _restocks(db)
    out = []
    for held, item, unit, warehouse in db.execute(
        select(ItemValue, Item, Unit.code, Warehouse.name)
        .join(Item, Item.id == ItemValue.item_id)
        .join(Unit, Unit.id == Item.unit_id)
        .join(Warehouse, Warehouse.id == ItemValue.warehouse_id)
        .where(Item.is_active, Warehouse.is_active)
        .order_by(Item.name, Warehouse.name)
    ).all():
        key = (held.item_id, held.warehouse_id)
        restocked_on, origin = restocks.get(key, (None, None))
        out.append(
            Place(
                item.id,
                item.code,
                item.name,
                unit,
                held.warehouse_id,
                warehouse,
                held.quantity,
                held.value,
                item.reorder_level,
                item.reorder_quantity,
                max(used.get(key, ZERO), ZERO),
                first.get(key),
                restocked_on,
                origin,
            )
        )
    return out


def warehouses(db: Session) -> dict[uuid.UUID, str]:
    return dict(
        db.execute(
            select(Warehouse.id, Warehouse.name).where(Warehouse.is_active).order_by(Warehouse.name)
        ).all()
    )
