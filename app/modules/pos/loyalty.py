"""Loyalty points (ADR 0037, stage 15c). Named customers earn points on what they pay for
goods after discounts, and redeem them as a discount with no PIN. Each earning keeps what
is left of it, so redemptions, take-backs and expiry use the oldest points first. Points
expire a set number of months after they're earned (a daily task)."""

import calendar
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_FLOOR, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import ValidationFailed
from app.identity.schemas import Actor
from app.modules.pos import common
from app.modules.pos.models import LoyaltyEntry, PosSettings


def add_months(day: date, months: int) -> date:
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def balance(db: Session, customer_id: uuid.UUID) -> int:
    total = db.scalar(
        select(func.coalesce(func.sum(LoyaltyEntry.points), 0)).where(
            LoyaltyEntry.customer_id == customer_id
        )
    )
    return int(total or 0)


@dataclass(frozen=True, slots=True)
class Standing:
    on: bool
    points: int
    worth: Decimal
    next_expiry: tuple[int, date] | None  # (points, day)
    point_value: Decimal


def standing(db: Session, customer_id: uuid.UUID) -> Standing:
    settings = common.settings(db)
    points = balance(db, customer_id)
    soonest = db.execute(
        select(LoyaltyEntry.expires_on, func.sum(LoyaltyEntry.remaining))
        .where(
            LoyaltyEntry.customer_id == customer_id,
            LoyaltyEntry.kind == "earn",
            LoyaltyEntry.remaining > 0,
        )
        .group_by(LoyaltyEntry.expires_on)
        .order_by(LoyaltyEntry.expires_on)
        .limit(1)
    ).first()
    return Standing(
        settings.loyalty_on,
        points,
        points * settings.loyalty_point_value,
        (int(soonest[1]), soonest[0]) if soonest and soonest[0] else None,
        settings.loyalty_point_value,
    )


def points_for(settings: PosSettings, spent: Decimal) -> int:
    if not settings.loyalty_on or spent <= 0:
        return 0
    return int((spent / settings.loyalty_spend_per_point).to_integral_value(rounding=ROUND_FLOOR))


def earn(db: Session, customer_id: uuid.UUID, sale_id: uuid.UUID, points: int, on: date) -> None:
    if points <= 0:
        return
    months = common.settings(db).loyalty_expiry_months
    db.add(
        LoyaltyEntry(
            customer_id=customer_id,
            kind="earn",
            points=points,
            remaining=points,
            expires_on=add_months(on, months),
            sale_id=sale_id,
        )
    )
    db.flush()


def _consume(db: Session, customer_id: uuid.UUID, points: int) -> int:
    """Use up to `points` of the oldest earnings. Returns how many were there."""
    left = points
    for row in db.scalars(
        select(LoyaltyEntry)
        .where(
            LoyaltyEntry.customer_id == customer_id,
            LoyaltyEntry.kind == "earn",
            LoyaltyEntry.remaining > 0,
        )
        .order_by(LoyaltyEntry.expires_on, LoyaltyEntry.created_at)
        .with_for_update()
    ):
        used = min(left, row.remaining)
        row.remaining -= used
        left -= used
        if not left:
            break
    db.flush()
    return points - left


def redeem(db: Session, customer_id: uuid.UUID, sale_id: uuid.UUID, points: int) -> None:
    """Take redeemed points off; the caller has checked the balance."""
    used = _consume(db, customer_id, points)
    if used != points:
        raise ValidationFailed(field_errors={"points": "The customer doesn't have those points."})
    db.add(LoyaltyEntry(customer_id=customer_id, kind="redeem", points=-points, sale_id=sale_id))
    db.flush()


def take_back(db: Session, customer_id: uuid.UUID, refund_id: uuid.UUID, points: int) -> int:
    """Take back points a refunded sale earned, as far as the customer still has them.
    Returns how many were taken back."""
    if points <= 0:
        return 0
    taken = _consume(db, customer_id, min(points, max(balance(db, customer_id), 0)))
    if taken:
        db.add(
            LoyaltyEntry(
                customer_id=customer_id, kind="reverse", points=-taken, refund_id=refund_id
            )
        )
        db.flush()
    return taken


def expire(db: Session, today: date) -> int:
    """Expire what is left of earnings whose day has passed. Returns the points expired."""
    total = 0
    for row in db.scalars(
        select(LoyaltyEntry)
        .where(
            LoyaltyEntry.kind == "earn",
            LoyaltyEntry.remaining > 0,
            LoyaltyEntry.expires_on < today,
        )
        .with_for_update()
    ):
        db.add(LoyaltyEntry(customer_id=row.customer_id, kind="expire", points=-row.remaining))
        total += row.remaining
        row.remaining = 0
    db.flush()
    return total


@dataclass(frozen=True, slots=True)
class LoyaltyInput:
    on: bool
    spend_per_point: str
    point_value: str
    expiry_months: str


def save_settings(db: Session, actor: Actor, data: LoyaltyInput) -> None:
    common.require(db, actor, common.SETTINGS)
    errors: dict[str, str] = {}
    spend = common.parse_money(data.spend_per_point, "spend_per_point", errors)
    value = common.parse_money(data.point_value, "point_value", errors)
    if spend is not None and spend <= 0:
        errors["spend_per_point"] = "Enter more than 0."
    if value is not None and value <= 0:
        errors["point_value"] = "Enter more than 0."
    months = data.expiry_months.strip()
    if not months.isdigit() or not 1 <= int(months) <= 60:
        errors["expiry_months"] = "Enter a whole number of months from 1 to 60."
    if errors:
        raise ValidationFailed(field_errors=errors)
    assert spend is not None and value is not None  # noqa: S101  (checked above)
    row = common.settings(db)
    before = (row.loyalty_on, str(row.loyalty_spend_per_point), str(row.loyalty_point_value))
    row.loyalty_on, row.loyalty_spend_per_point = data.on, spend
    row.loyalty_point_value, row.loyalty_expiry_months = value, int(months)
    db.flush()
    common.audit(
        db,
        actor,
        "loyalty.settings",
        "pos_settings",
        1,
        before=list(before),
        after=[data.on, str(spend), str(value), int(months)],
    )
