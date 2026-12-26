"""Shared checks helpers (ADR 0043): the checks and who reviews each, labels, the settings
row, and how times are shown."""

import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from app.authz import engine
from app.core import clock
from app.core.config import get_settings
from app.core.errors import PermissionDenied
from app.identity.schemas import Actor
from app.modules.checks.models import CheckSettings, Warning
from app.modules.projects import service as projects

MONEY = "checks.money.review"
STOCK_REVIEW = "checks.stock.review"
SETTINGS = "checks.settings.manage"

BILL, BANK, ROUND, REPEAT, HOURS = "bill", "bank", "round", "repeat", "hours"
STOCK, CASH, LATE, LIMIT = "stock", "cash", "late", "limit"
OVER, FINISH = "over", "finish"
LABELS = {
    BANK: "Supplier bank details changed",
    BILL: "Likely duplicate bill",
    REPEAT: "Same expense twice",
    ROUND: "Round-sum expense",
    HOURS: "Journal at an odd hour",
    STOCK: "Stock about to run out",
    CASH: "Cash running low",
    LATE: "Paying later than usual",
    LIMIT: "Over the credit limit",
    OVER: "Heading over budget",
    FINISH: "Heading late",
}
# A project's warnings are for its own manager, and for people who manage every project.
PROJECTS = (OVER, FINISH)
# The permission that reviews each of the others.
REVIEWS = {c: MONEY for c in LABELS if c not in PROJECTS} | {STOCK: STOCK_REVIEW}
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
    "invoice": "/finance/sales/",
    "customer": "/finance/customers/",
    "item": "/inventory/items/",
    "project": "/projects/",
}
# Records that are a page of their own.
PAGES = {"cash": "/finance/cash-forecast", "reorder": "/inventory/reorder"}


def can(db: Session, actor: Actor, permission: str) -> bool:
    return bool(engine.check(db, actor.user_id, permission))


def require(db: Session, actor: Actor, permission: str) -> None:
    if not can(db, actor, permission):
        raise PermissionDenied()


def href(kind: str, record_id: uuid.UUID) -> str:
    return PAGES.get(kind) or f"{LINKS[kind]}{record_id}"


def reviewable(db: Session, actor: Actor) -> list[str]:
    """The checks whose warnings this person may see and decide. For projects it may be
    only those about projects they manage (`visible`)."""
    held = {p for p in set(REVIEWS.values()) if can(db, actor, p)}
    own, _ = projects.forecasts.may_review(db, actor)
    return [c for c in LABELS if (own if c in PROJECTS else REVIEWS[c] in held)]


def visible(db: Session, actor: Actor, checks: list[str]) -> ColumnElement[bool]:
    """Only the warnings among `checks` that are theirs to see."""
    _, every = projects.forecasts.may_review(db, actor)
    if every:
        return Warning.check.in_(checks)
    return Warning.check.in_([c for c in checks if c not in PROJECTS]) | (
        Warning.check.in_([c for c in checks if c in PROJECTS])
        & (Warning.owner_id == actor.user_id)
    )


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
        (STOCK, row.stock_on),
        (CASH, row.cash_on),
        (LATE, row.late_on),
        (LIMIT, row.limit_on),
        (OVER, row.over_on),
        (FINISH, row.finish_on),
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
