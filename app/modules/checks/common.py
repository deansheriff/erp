"""Shared checks helpers (ADR 0043): the checks and who reviews each, labels, the settings
row, and how times are shown."""

from collections.abc import Iterable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authz import engine
from app.core import clock
from app.core.config import get_settings
from app.core.errors import PermissionDenied
from app.identity.schemas import Actor
from app.modules.checks.models import CheckSettings

MONEY = "checks.money.review"
SETTINGS = "checks.settings.manage"

BILL, BANK, ROUND, REPEAT, HOURS = "bill", "bank", "round", "repeat", "hours"
LABELS = {
    BANK: "Supplier bank details changed",
    BILL: "Likely duplicate bill",
    REPEAT: "Same expense twice",
    ROUND: "Round-sum expense",
    HOURS: "Journal at an odd hour",
}
# The permission that reviews each check. 20b adds stock and projects.
REVIEWS = dict.fromkeys(LABELS, MONEY)
STATUS_LABELS = {
    "open": "Open",
    "fine": "Fine",
    "problem": "Real problem",
    "gone": "No longer applies",
}
STATUS_TONES = {"open": "neutral", "fine": "success", "problem": "danger", "gone": "neutral"}
LINKS = {
    "supplier": "/finance/suppliers/",
    "payment": "/finance/payments/",
    "bill": "/finance/bills/",
    "journal": "/finance/journals/",
    "claim": "/expenses/",
}


def can(db: Session, actor: Actor, permission: str) -> bool:
    return bool(engine.check(db, actor.user_id, permission))


def require(db: Session, actor: Actor, permission: str) -> None:
    if not can(db, actor, permission):
        raise PermissionDenied()


def reviewable(db: Session, actor: Actor) -> list[str]:
    """The checks whose warnings this person may see and decide."""
    held = {p for p in set(REVIEWS.values()) if can(db, actor, p)}
    return [check for check, permission in REVIEWS.items() if permission in held]


def settings(db: Session) -> CheckSettings:
    row = db.get(CheckSettings, 1)
    if row is None:  # seeded by the migration; recreated (off) if it ever goes missing
        db.add(CheckSettings(id=1))
        db.flush()
        row = db.scalars(select(CheckSettings)).one()
    return row


def switched_on(row: CheckSettings) -> set[str]:
    pairs: Iterable[tuple[str, bool]] = (
        (BILL, row.bill_on),
        (BANK, row.bank_on),
        (ROUND, row.round_on),
        (REPEAT, row.repeat_on),
        (HOURS, row.hours_on),
    )
    return {check for check, on in pairs if on}


def local(moment: datetime) -> datetime:
    return moment.astimezone(ZoneInfo(get_settings().timezone))


def day(moment: datetime) -> str:
    value = local(moment)
    return f"{value.day} {value:%b %Y}"


def when_exact(moment: datetime) -> str:
    return f"{day(moment)}, {local(moment):%H:%M}"


def when(moment: datetime) -> str:
    """Today, 09:12 · Yesterday, 23:48 · 23 Dec, 16:40 · 23 Dec 2025, 16:40."""
    value, today = local(moment), clock.today()
    if value.date() == today:
        return f"Today, {value:%H:%M}"
    if value.date() == today - timedelta(days=1):
        return f"Yesterday, {value:%H:%M}"
    year = "" if value.year == today.year else f" {value.year}"
    return f"{value.day} {value:%b}{year}, {value:%H:%M}"
