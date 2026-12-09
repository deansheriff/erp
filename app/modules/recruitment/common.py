"""Shared recruitment helpers (ADR 0040): permission keys and scope, labels, the settings
row and names."""

import re
import uuid
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authz import engine
from app.authz.permissions import Scope
from app.core.errors import PermissionDenied
from app.identity.models import User
from app.identity.schemas import Actor
from app.modules.hr import service as people
from app.modules.recruitment.models import RecruitmentSettings

RAISE = "recruitment.requisition.raise"
APPROVE = "recruitment.requisition.approve"
JOBS = "recruitment.job.manage"
SETTINGS = "recruitment.settings.manage"

KIND_LABELS = {
    "existing": "Vacant position",
    "new": "New position",
    "standalone": "Standalone",
}
REQUISITION_LABELS = {
    "draft": "Draft",
    "submitted": "Waiting for approval",
    "approved": "Approved",
    "rejected": "Rejected",
    "cancelled": "Cancelled",
}
REQUISITION_TONES = {
    "draft": "neutral",
    "submitted": "warning",
    "approved": "success",
    "rejected": "danger",
    "cancelled": "neutral",
}
JOB_LABELS = {"draft": "Draft", "published": "Published", "closed": "Closed"}
JOB_TONES = {"draft": "neutral", "published": "success", "closed": "neutral"}
PATTERN_LABELS = {"on_site": "On-site", "hybrid": "Hybrid", "remote": "Remote"}
QUESTION_LABELS = {"yes_no": "Yes/No", "choice": "Choice", "text": "Short text", "number": "Number"}
FIXED_BEFORE = (("applied", "Applied"),)
FIXED_AFTER = (("offer", "Offer"), ("hired", "Hired"))
FIXED_CLOSED = (("rejected", "Rejected"), ("withdrawn", "Withdrawn"))
SCREENING_REASON = "Screening answer"  # a knock-out answer (17b)


def can(db: Session, actor: Actor, permission: str) -> bool:
    return bool(engine.check(db, actor.user_id, permission))


def require(db: Session, actor: Actor, permission: str) -> None:
    if not can(db, actor, permission):
        raise PermissionDenied()


def widest_scope(db: Session, actor: Actor, permission: str) -> Scope | None:
    grants = engine.load_grants(db, actor.user_id).by_permission.get(permission) or []
    return max((g.scope for g in grants), key=lambda s: s.rank, default=None)


def raises_for_everyone(db: Session, actor: Actor) -> bool:
    """HR raises requisitions for any position, and standalone ones; a line manager (Team
    scope) only for positions in their team."""
    return widest_scope(db, actor, RAISE) is Scope.ORGANIZATION


def me(db: Session, actor: Actor) -> uuid.UUID | None:
    return people.employee_of_user(db, actor.user_id)


def settings(db: Session, *, lock: bool = False) -> RecruitmentSettings:
    query = select(RecruitmentSettings).where(RecruitmentSettings.id == 1)
    return db.scalars(query.with_for_update() if lock else query).one()


def user_names(db: Session, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    return dict(db.execute(select(User.id, User.full_name).where(User.id.in_(wanted))).all())


def employee_names(db: Session, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    return people.names(db, {i for i in ids if i})


def uuid_or_none(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


def parse_money(text: str, key: str, errors: dict[str, str], *, label: str) -> Decimal | None:
    raw = (text or "").strip().replace(",", "").replace("₦", "")
    if not raw:
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation:
        value = Decimal(-1)
    if not value.is_finite() or value < 0 or value != value.quantize(Decimal("0.01")):
        errors[key] = f"Enter {label} in naira."
        return None
    return value


def parse_count(text: str, key: str, errors: dict[str, str], *, low: int, high: int) -> int:
    try:
        value = int((text or "").strip())
    except ValueError:
        value = -1
    if not low <= value <= high:
        errors[key] = f"Enter a whole number from {low} to {high}."
        return low
    return value


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:100] or "job"


def stage_list(row: RecruitmentSettings) -> list[tuple[str, str]]:
    """Every pipeline stage in order: the fixed ones around the organisation's own."""
    middle = [(s["key"], s["label"]) for s in row.stages]
    return [*FIXED_BEFORE, *middle, *FIXED_AFTER]
