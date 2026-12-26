"""What other modules may use from procurement (ADR 0043, 20b): starting a draft requisition
from the reorder page, and what open requisitions already ask for."""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.authz.engine import Resource, check
from app.identity.schemas import Actor
from app.modules.hr import service as people
from app.modules.procurement import requisitions
from app.modules.procurement.models import Requisition, RequisitionLine


@dataclass(frozen=True, slots=True)
class StockLine:
    item_id: uuid.UUID
    warehouse_id: uuid.UUID
    quantity: Decimal
    price: Decimal


def may_start(db: Session, actor: Actor) -> bool:
    """Whether they may raise a purchase requisition: they're on the staff list and hold
    the permission."""
    employee = people.employee_of_user(db, actor.user_id)
    return employee is not None and bool(
        check(db, actor.user_id, requisitions.CREATE, Resource(owner_employee_id=employee))
    )


def start(db: Session, actor: Actor, purpose: str, lines: list[StockLine]) -> uuid.UUID:
    """A draft of theirs to check and submit in the usual way (ADR 0030)."""
    return requisitions.save(
        db,
        actor,
        None,
        requisitions.RequisitionInput(
            None,
            purpose,
            tuple(
                requisitions.LineInput(
                    str(line.item_id),
                    str(line.warehouse_id),
                    "",
                    "",
                    f"{line.quantity.normalize():f}",
                    f"{line.price:.2f}",
                )
                for line in lines
            ),
        ),
    )


def requested(db: Session) -> dict[tuple[uuid.UUID, uuid.UUID], Decimal]:
    """By item and warehouse: what's on requisitions not yet ordered, drafts included."""
    out: dict[tuple[uuid.UUID, uuid.UUID], Decimal] = defaultdict(Decimal)
    for item_id, warehouse_id, quantity in db.execute(
        select(
            RequisitionLine.item_id,
            RequisitionLine.warehouse_id,
            func.sum(RequisitionLine.quantity),
        )
        .join(Requisition, Requisition.id == RequisitionLine.requisition_id)
        .where(
            Requisition.status.in_(("draft", "submitted", "approved")),
            RequisitionLine.item_id.is_not(None),
        )
        .group_by(RequisitionLine.item_id, RequisitionLine.warehouse_id)
    ).all():
        if item_id and warehouse_id:
            out[item_id, warehouse_id] = quantity
    return dict(out)
