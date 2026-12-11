"""Shared AI workforce helpers (ADR 0041): permission keys, labels, the limits row, the
monthly task count, and what an agent's role may hold."""

import uuid
from datetime import datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.authz import engine
from app.authz.permissions import Scope
from app.core import clock
from app.core.config import get_settings
from app.core.errors import PermissionDenied
from app.identity.schemas import Actor
from app.modules.agents.models import AgentSettings, AgentTask

GIVE = "agents.task.give"
MANAGE = "agents.agent.manage"

STATUS_LABELS = {
    "queued": "Queued",
    "working": "Working",
    "waiting": "Waiting for you",
    "done": "Done",
    "failed": "Failed",
    "cancelled": "Cancelled",
}
STATUS_TONES = {
    "queued": "neutral",
    "working": "info",
    "waiting": "warning",
    "done": "success",
    "failed": "danger",
    "cancelled": "neutral",
}
OPEN = ("queued", "working", "waiting")
# An agent's role may not hold these (ADR 0041): agents never approve, pay or post, and
# never administer the system.
ADMIN_MODULES = frozenset({"system", "identity", "authz", "audit"})
APPROVING = ("approve", "decide", "reimburse", "authoris", "release")
NEVER = frozenset({"finance.journal.post", "finance.payment.create"})


def can(db: Session, actor: Actor, permission: str) -> bool:
    return bool(engine.check(db, actor.user_id, permission))


def require(db: Session, actor: Actor, permission: str) -> None:
    if not can(db, actor, permission):
        raise PermissionDenied()


def settings(db: Session, *, lock: bool = False) -> AgentSettings:
    query = select(AgentSettings).where(AgentSettings.id == 1)
    row = db.scalars(query.with_for_update() if lock else query).first()
    if row is None:  # seeded by the migration; recreated if it ever goes missing
        row = AgentSettings(id=1, task_cap=100, step_cap=25, draft_days=14, file_days=30)
        db.add(row)
        db.flush()
    return row


def forbidden_for_agents(key: str) -> bool:
    """Whether an agent's role may not hold this permission."""
    module, _, rest = key.partition(".")
    action = rest.rpartition(".")[2]
    return (
        module in ADMIN_MODULES
        or key in NEVER
        or any(action.startswith(word) for word in APPROVING)
    )


def forbidden_in(grants: dict[str, Scope]) -> list[str]:
    return sorted(k for k in grants if forbidden_for_agents(k))


def month_start() -> datetime:
    zone = ZoneInfo(get_settings().timezone)
    return datetime.combine(clock.today().replace(day=1), time.min, tzinfo=zone)


def tasks_this_month(db: Session, user_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(AgentTask)
            .where(AgentTask.given_by == user_id, AgentTask.created_at >= month_start())
        )
        or 0
    )
