"""Shared point-of-sale helpers (ADR 0037): permission keys, labels, the settings row and
form parsing."""

import uuid
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.authz import engine
from app.core.errors import Conflict, PermissionDenied
from app.identity.schemas import Actor
from app.modules.pos.models import PosSettings

CATALOGUE = "pos.catalogue.manage"
SETTINGS = "pos.settings.manage"
SUPERVISE = "pos.till.supervise"
CENT = Decimal("0.01")
ZERO = Decimal(0)
HUNDRED = Decimal(100)
KIND_LABELS = {"stock": "Stock", "recipe": "Recipe", "service": "Service"}
TENDER_LABELS = {
    "cash": "Cash",
    "card": "Card (POS terminal)",
    "transfer": "Bank transfer",
    "platform": "Delivery platform",
    "online": "Online payment",
}
ORDER_TYPE_LABELS = {
    "counter": "Counter",
    "dine_in": "Dine-in",
    "takeaway": "Takeaway",
    "delivery": "Delivery",
    "platform": "Platform",
}
CHARGE_ORDER_TYPES = ("dine_in", "takeaway", "delivery")
VAT_LABELS = {"standard": "Standard", "zero": "Zero-rated", "exempt": "Exempt"}
DISCOUNT_BASIS_LABELS = {"percent": "Percentage", "amount": "Amount (₦)"}
DISCOUNT_SCOPE_LABELS = {"line": "One line", "sale": "Whole sale"}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def can(db: Session, actor: Actor, permission: str) -> bool:
    return bool(engine.check(db, actor.user_id, permission))


def require(db: Session, actor: Actor, permission: str) -> None:
    if not can(db, actor, permission):
        raise PermissionDenied()


def uuid_or_none(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


def settings(db: Session) -> PosSettings:
    row = db.get(PosSettings, 1)
    if row is None:  # seeded by migration 0028
        raise Conflict("POS settings are missing.")
    return row


def parse_money(
    value: str, key: str, errors: dict[str, str], *, blank: bool = False
) -> Decimal | None:
    """Naira and kobo, zero or more. Blank gives None when allowed."""
    text = value.strip().replace(",", "").replace("₦", "")
    if not text:
        if not blank:
            errors[key] = "Enter an amount."
        return None
    try:
        amount = Decimal(text)
    except InvalidOperation:
        errors[key] = "Enter an amount, like 2,500.00."
        return None
    if not amount.is_finite() or amount < 0 or amount != amount.quantize(CENT):
        errors[key] = "Enter an amount in naira and kobo, 0 or more."
        return None
    return amount


def parse_percent(value: str, key: str, errors: dict[str, str]) -> Decimal | None:
    text = value.strip().rstrip("%").strip()
    try:
        amount = Decimal(text)
    except InvalidOperation:
        errors[key] = "Enter a percentage, like 10."
        return None
    if not amount.is_finite() or not ZERO <= amount <= HUNDRED or amount != amount.quantize(CENT):
        errors[key] = "Enter a percentage from 0 to 100."
        return None
    return amount


def vat_in(gross: Decimal, rate: Decimal) -> Decimal:
    """The VAT inside a VAT-inclusive amount: gross * rate / (100 + rate)."""
    return (gross * rate / (HUNDRED + rate)).quantize(CENT, rounding=ROUND_HALF_UP)


def audit(
    db: Session, actor: Actor, action: str, entity: str, entity_id: object, **changes: object
) -> None:
    record_by(
        db,
        actor,
        f"pos.{action}",
        entity_type=entity,
        entity_id=str(entity_id),
        changes=changes or None,
    )
