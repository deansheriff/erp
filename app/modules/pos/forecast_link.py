"""What the cash forecast looks at in the tills (ADR 0043, 20b): sales, less refunds, and
the cost of the stock they took. Totals only; no permission is checked here."""

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.config import get_settings
from app.modules.pos.models import Refund, Sale

ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class TillTotals:
    first_day: date | None  # the first sale ever
    sales: Decimal
    cost: Decimal


def totals(db: Session, start: date, end: date) -> TillTotals:
    """From `start` up to but not including `end`."""
    zone = ZoneInfo(get_settings().timezone)
    since, until = (datetime.combine(d, time.min, tzinfo=zone) for d in (start, end))
    first = db.scalar(select(func.min(Sale.sold_at)))
    sold, cost = db.execute(
        select(func.coalesce(func.sum(Sale.total), 0), func.coalesce(func.sum(Sale.cost), 0)).where(
            Sale.sold_at >= since, Sale.sold_at < until
        )
    ).one()
    back, cost_back = db.execute(
        select(
            func.coalesce(func.sum(Refund.total), 0), func.coalesce(func.sum(Refund.cost_back), 0)
        ).where(Refund.created_at >= since, Refund.created_at < until)
    ).one()
    return TillTotals(
        clock.local_date(first) if first else None,
        max(sold - back, ZERO),
        max(cost - cost_back, ZERO),
    )
