"""Shared forecast helpers (ADR 0043, 20b): the figures' row and small sums."""

from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authz import engine
from app.core.errors import PermissionDenied
from app.identity.schemas import Actor
from app.modules.forecasts.models import ForecastSettings

STOCK = "forecasts.stock.read"
CASH = "forecasts.cash.read"
ZERO = Decimal(0)
CENT = Decimal("0.01")


def require(db: Session, actor: Actor, permission: str) -> None:
    if not engine.check(db, actor.user_id, permission):
        raise PermissionDenied()


def settings(db: Session) -> ForecastSettings:
    row = db.get(ForecastSettings, 1)
    if row is None:  # seeded by the migration; recreated if it ever goes missing
        db.add(ForecastSettings(id=1))
        db.flush()
        row = db.scalars(select(ForecastSettings)).one()
    return row


def cents(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def settle(amount: Decimal) -> Decimal:
    """Drops the tail a division leaves, so 36.99999… counts as 37 when it's rounded up or
    down to a whole number."""
    return amount.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


def average_days(days: list[int], *, up: bool = False) -> int:
    """To the nearest whole day, or up to the next one."""
    mean = Decimal(sum(days)) / len(days)
    return int(mean.to_integral_value(ROUND_CEILING if up else ROUND_HALF_UP))


def days(count: int) -> str:
    return f"{count} day{'s' if count != 1 else ''}"
