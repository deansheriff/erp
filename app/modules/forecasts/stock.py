"""Stock that will run out before more can arrive (ADR 0043, 20b), and starting a draft
requisition for it. Fixed sums from the stock ledger and purchase orders; no AI."""

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import ValidationFailed
from app.identity.schemas import Actor
from app.modules.finance import service as finance
from app.modules.forecasts import common
from app.modules.forecasts.common import ZERO
from app.modules.inventory import service as inventory
from app.modules.procurement import service as procurement

MIN_HISTORY = 14  # days of history before daily use means anything
MOST = 1_000_000  # of one item on a requisition: more is a slip of the finger
ORDERS = 5  # delivery time comes from the item's newest orders
PURPOSE = "Restock, from the reorder page"


@dataclass(frozen=True, slots=True)
class Row:
    item_id: uuid.UUID
    warehouse_id: uuid.UUID
    code: str
    name: str
    unit: str
    warehouse: str
    on_hand: Decimal
    on_order: Decimal  # approved purchase orders, not yet delivered
    requested: Decimal  # open requisitions and draft orders: a note, not subtracted
    use: Decimal | None  # a day; None without enough history
    days_left: int | None  # counting what's on order; None when nothing is being used
    runs_out: date | None
    delivery: int
    delivery_known: bool
    quantity: Decimal
    price: Decimal
    high: bool
    from_warehouse_id: uuid.UUID | None  # restocked by transfer from there
    from_warehouse: str | None
    restocked_on: date | None

    @property
    def key(self) -> str:
        return f"{self.item_id}:{self.warehouse_id}"

    @property
    def cost(self) -> Decimal:
        return common.cents(self.quantity * self.price)


def rows(db: Session, *, warehouse: uuid.UUID | None = None, q: str = "") -> list[Row]:
    """What to reorder, soonest to run out first. Checks no permission."""
    s, today = common.settings(db), clock.today()
    places = inventory.forecasts.places(db, today - timedelta(days=s.use_days))
    names = inventory.forecasts.warehouses(db)
    on_order = finance.forecasts.on_order(db)
    drafted = finance.forecasts.on_order(db, draft=True)
    requested = procurement.requested(db)
    delivery = finance.forecasts.delivery_days(db, ORDERS)
    prices = finance.forecasts.last_prices(db)
    text = q.strip().casefold()
    out = []
    for p in places:
        if warehouse and p.warehouse_id != warehouse:
            continue
        if text and text not in p.name.casefold() and text not in p.code.casefold():
            continue
        place = (p.item_id, p.warehouse_id)
        history = (today - p.first_day).days if p.first_day else 0
        use = None
        if history >= MIN_HISTORY:
            use = p.used / min(history, s.use_days)
        coming = on_order.get(place, ZERO)
        have = p.on_hand + coming
        known = delivery.get(p.item_id)
        lead = common.average_days(known, up=True) if known else s.lead_days
        days_left = int(common.settle(have / use)) if use else None
        short = days_left is not None and days_left < lead + s.spare_days
        low = p.reorder_level > 0 and have <= p.reorder_level
        if not short and not low:
            continue
        wanted = (use or ZERO) * (lead + s.spare_days + s.cover_days) - have
        quantity = common.settle(max(wanted, p.reorder_quantity, ZERO))
        quantity = quantity.to_integral_value(ROUND_CEILING)
        price = prices.get(p.item_id)
        if price is None:
            price = common.cents(p.value / p.on_hand) if p.on_hand else ZERO
        origin = p.restocked_from if p.restocked_from in names else None
        out.append(
            Row(
                p.item_id,
                p.warehouse_id,
                p.code,
                p.name,
                p.unit,
                p.warehouse,
                p.on_hand,
                coming,
                requested.get(place, ZERO) + drafted.get(place, ZERO),
                use,
                days_left,
                today + timedelta(days=days_left) if days_left is not None else None,
                lead,
                known is not None,
                quantity,
                price,
                days_left is not None and days_left < lead,
                origin,
                names.get(origin) if origin else None,
                p.restocked_on,
            )
        )
    return sorted(
        out, key=lambda r: (r.days_left is None, r.days_left or 0, r.name.casefold(), r.warehouse)
    )


def _quantity(text: str) -> Decimal | None:
    try:
        value = Decimal(text.strip().replace(",", ""))
    except InvalidOperation:
        return None
    if not value.is_finite() or not 0 < value <= MOST:
        return None
    return value if value == value.quantize(Decimal("0.001")) else None


def start_requisition(db: Session, actor: Actor, picked: list[tuple[str, str]]) -> uuid.UUID:
    """A draft requisition for the ticked rows, each (row key, quantity typed). A row that's
    restocked by transfer can't go on one, so the same need isn't bought twice."""
    common.require(db, actor, common.STOCK)
    if not picked:
        raise ValidationFailed(field_errors={"form": "Tick at least one item."})
    listed = {r.key: r for r in rows(db)}
    errors: dict[str, str] = {}
    lines = []
    for key, text in dict(picked).items():
        row = listed.get(key)
        if row is None or row.from_warehouse_id:
            errors["form"] = "An item you ticked no longer needs an order. Check the list again."
            continue
        quantity = _quantity(text)
        if quantity is None:
            errors[key] = "Enter how many, like 12 or 2.5, up to 1,000,000."
            continue
        lines.append(procurement.StockLine(row.item_id, row.warehouse_id, quantity, row.price))
    if errors:
        raise ValidationFailed(field_errors=errors)
    return procurement.start(db, actor, PURPOSE, lines)
