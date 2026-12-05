"""Delivery (ADR 0037, stage 15f): a branch's delivery zones with a fee (VAT inside,
confirm) and a minimum order, which the bot quotes and the till charges; whether a
branch is open now; and matching a phone number to a finance customer."""

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.identity.schemas import Actor
from app.modules.finance import service as finance
from app.modules.pos import common
from app.modules.pos.models import ClosedDate, DeliveryZone, OpeningHours
from app.org.models import Branch

ZERO = common.ZERO


def zones(db: Session, branch_id: uuid.UUID, *, active_only: bool = False) -> list[DeliveryZone]:
    query = (
        select(DeliveryZone)
        .where(DeliveryZone.branch_id == branch_id)
        .order_by(DeliveryZone.is_active.desc(), DeliveryZone.position, DeliveryZone.name)
    )
    if active_only:
        query = query.where(DeliveryZone.is_active)
    return list(db.scalars(query))


@dataclass(frozen=True, slots=True)
class ZoneInput:
    name: str
    areas: str
    fee: str
    minimum: str
    is_active: bool


def save_zone(
    db: Session, actor: Actor, branch_id: uuid.UUID, zone_id: uuid.UUID | None, data: ZoneInput
) -> uuid.UUID:
    common.require(db, actor, common.CATALOGUE)
    if db.get(Branch, branch_id) is None:
        raise NotFound()
    row = db.get(DeliveryZone, zone_id) if zone_id else None
    if zone_id and (row is None or row.branch_id != branch_id):
        raise NotFound()
    errors: dict[str, str] = {}
    name = " ".join(data.name.split())
    if not name:
        errors["zone_name"] = "Enter a name."
    elif len(name) > 60:
        errors["zone_name"] = "Keep it to 60 characters."
    areas = " ".join(data.areas.split())
    if len(areas) > 500:
        errors["zone_areas"] = "Keep it to 500 characters."
    fee = common.parse_money(data.fee or "0", "zone_fee", errors)
    minimum = common.parse_money(data.minimum or "0", "zone_minimum", errors)
    taken = db.scalar(
        select(DeliveryZone.id).where(
            DeliveryZone.branch_id == branch_id, func.lower(DeliveryZone.name) == name.lower()
        )
    )
    if name and taken and taken != zone_id:
        errors["zone_name"] = f"There's already a zone called {name} here."
    if errors:
        raise ValidationFailed(field_errors=errors)
    assert fee is not None and minimum is not None  # noqa: S101  (checked above)
    if row is None:
        position = (
            db.scalar(
                select(func.coalesce(func.max(DeliveryZone.position), -1)).where(
                    DeliveryZone.branch_id == branch_id
                )
            )
            or 0
        )
        row = DeliveryZone(branch_id=branch_id, name=name, fee=fee, position=position + 1)
        db.add(row)
    row.name, row.areas, row.fee, row.minimum = name, areas, fee, minimum
    row.is_active = data.is_active
    db.flush()
    common.audit(
        db,
        actor,
        "zone.save",
        "pos_delivery_zone",
        row.id,
        branch=str(branch_id),
        name=name,
        fee=str(fee),
        minimum=str(minimum),
        active=data.is_active,
    )
    return row.id


@dataclass(frozen=True, slots=True)
class Fee:
    zone: DeliveryZone | None
    fee: Decimal
    vat: Decimal  # inside the fee


NO_FEE = Fee(None, ZERO, ZERO)


def fee_for(
    db: Session, branch_id: uuid.UUID, zone_id: uuid.UUID | None, goods: Decimal, on: object
) -> Fee:
    """The zone's fee for a delivery, refused below the zone's minimum (decided before
    15f). The fee is standard-rated with VAT inside it (confirm)."""
    zone = db.get(DeliveryZone, zone_id) if zone_id else None
    if zone is None or zone.branch_id != branch_id or not zone.is_active:
        raise ValidationFailed(field_errors={"zone_id": "Choose a delivery zone of this branch."})
    if goods < zone.minimum:
        raise ValidationFailed(
            field_errors={
                "zone_id": f"Delivery to {zone.name} needs an order of at least "
                f"₦{zone.minimum:,.2f}."
            }
        )
    vat = ZERO
    if zone.fee:
        rate = finance.vat_rate_on(db, on)  # type: ignore[arg-type]
        if rate is None:
            raise Conflict("No VAT rate is set for today. Ask Finance to add one.")
        vat = common.vat_in(zone.fee, rate)
    return Fee(zone, zone.fee, vat)


# ------------------------------------------------------------------ opening hours


def _local(at: datetime) -> datetime:
    return at.astimezone(ZoneInfo(get_settings().timezone))


def is_open(db: Session, branch_id: uuid.UUID, at: datetime | None = None) -> bool:
    """Whether a branch is open at a moment: not a closed date, and inside the day's hours
    (a closing time before the opening time runs past midnight, into the next day)."""
    now = _local(at or clock.now())
    hours = {
        h.weekday: (h.opens, h.closes)
        for h in db.scalars(select(OpeningHours).where(OpeningHours.branch_id == branch_id))
    }
    closed = set(db.scalars(select(ClosedDate.day).where(ClosedDate.branch_id == branch_id)))
    today, clock_now = now.date(), now.time()
    if today not in closed and now.weekday() in hours:
        opens, closes = hours[now.weekday()]
        if (opens < closes and opens <= clock_now < closes) or (
            closes <= opens and clock_now >= opens
        ):
            return True
    yesterday = today - timedelta(days=1)
    if yesterday not in closed and yesterday.weekday() in hours:
        opens, closes = hours[yesterday.weekday()]
        if closes <= opens and clock_now < closes and closes != time(0, 0):
            return True
    return False


# ------------------------------------------------------------------ customers by phone


def digits(phone: str) -> str:
    """The last ten digits of a Nigerian number, so 0803…, +234803… and 234803… match."""
    return re.sub(r"\D", "", phone)[-10:]


def customer_by_phone(db: Session, phone: str) -> finance.CustomerMatch | None:
    """A finance customer who already has this phone. Nobody is ever created here."""
    return finance.find_customer_by_phone(db, digits(phone))
