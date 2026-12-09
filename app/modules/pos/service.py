"""What other modules may use from the point of sale (ADR 0037). The restaurant chat bot
(ADR 0038) reads restaurant branches, and, as the Restaurant bot service account set up
in POS Setup (15f), a branch's hours, menu and delivery zones and the orders it sent."""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.identity import service as identity
from app.identity.schemas import Actor
from app.modules.pos import bot, common, delivery
from app.modules.pos.models import BotOrder, BranchSettings
from app.org.models import Branch

__all__ = [
    "RestaurantBranch",
    "bot_actor",
    "branch_hours",
    "menu",
    "orders_for_phone",
    "phone_digits",
    "restaurant_branch",
    "restaurant_branches",
    "zones",
]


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


def bot_actor(db: Session) -> Actor | None:
    """The Restaurant bot service account, once a POS Manager has set it up and while
    it's active; None otherwise."""
    user_id = common.settings(db).bot_user_id
    return identity.actor_for_user(db, user_id) if user_id else None


def branch_hours(db: Session, actor: Actor, branch_id: uuid.UUID) -> dict[str, Any] | None:
    """A branch's weekly hours, closed dates ahead and whether it's open now."""
    return next((b for b in bot.branches(db, actor) if b["id"] == str(branch_id)), None)


def menu(db: Session, actor: Actor, branch_id: uuid.UUID) -> dict[str, Any]:
    """Sections, products at the branch price (VAT included) with availability, and
    option groups."""
    return bot.menu(db, actor, branch_id)


def zones(db: Session, actor: Actor, branch_id: uuid.UUID) -> list[dict[str, Any]]:
    return bot.zones(db, actor, branch_id)


def phone_digits(phone: str) -> str:
    """The last ten digits, so 0803…, +234803… and 234803… match."""
    return delivery.digits(phone)


def orders_for_phone(db: Session, actor: Actor, phone: str, limit: int = 3) -> list[dict[str, Any]]:
    """The latest orders this bot sent for a phone, newest first, with their status."""
    wanted = delivery.digits(phone)
    if len(wanted) < 7:
        return []
    rows = db.scalars(
        select(BotOrder)
        .where(BotOrder.sent_by == actor.user_id)
        .order_by(BotOrder.received_at.desc())
        .limit(200)
    )
    found = [r for r in rows if delivery.digits(r.phone) == wanted][:limit]
    return [{**bot.describe(db, r), "received": r.received_at.isoformat()} for r in found]
