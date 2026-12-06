"""What other modules may use from the point of sale (ADR 0037). The restaurant chat bot
(ADR 0038) reads restaurant branches here; later stages add its menu, hours, zones and
orders."""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.pos.models import BranchSettings
from app.org.models import Branch

__all__ = ["RestaurantBranch", "restaurant_branch", "restaurant_branches"]


@dataclass(frozen=True, slots=True)
class RestaurantBranch:
    id: uuid.UUID
    name: str


def restaurant_branches(db: Session) -> list[RestaurantBranch]:
    """Active branches whose POS settings mark them as restaurants."""
    rows = db.execute(
        select(Branch.id, Branch.name)
        .join(BranchSettings, BranchSettings.branch_id == Branch.id)
        .where(Branch.is_active, BranchSettings.is_restaurant)
        .order_by(Branch.name)
    ).all()
    return [RestaurantBranch(i, n) for i, n in rows]


def restaurant_branch(db: Session, branch_id: uuid.UUID) -> RestaurantBranch | None:
    return next((b for b in restaurant_branches(db) if b.id == branch_id), None)
