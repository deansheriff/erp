"""Customers' credit limits (ADR 0043, 20b). A limit only makes a warning: an invoice over
it can still be issued."""

import uuid

from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.authz import engine
from app.core.errors import NotFound, PermissionDenied
from app.core.money import parse_money
from app.identity.schemas import Actor
from app.modules.finance.models import Customer

MANAGE = "finance.credit.manage"


def may_set(db: Session, actor: Actor) -> bool:
    return bool(engine.check(db, actor.user_id, MANAGE))


def set_limit(db: Session, actor: Actor, customer_id: uuid.UUID, text: str) -> str:
    """Saves the limit typed, or removes it when blank. Returns the customer's name."""
    if not may_set(db, actor):
        raise PermissionDenied()
    row = db.get(Customer, customer_id, with_for_update=True)
    if row is None:
        raise NotFound()
    limit, before = parse_money(text, "limit", blank=True), row.credit_limit
    if limit != before:
        row.credit_limit = limit
        db.flush()
        record_by(
            db,
            actor,
            "finance.customer.credit_limit",
            entity_type="customer",
            entity_id=str(row.id),
            changes={
                "credit_limit": {
                    "from": None if before is None else str(before),
                    "to": None if limit is None else str(limit),
                }
            },
        )
    return row.name
