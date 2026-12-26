"""Seeing and deciding warnings (ADR 0043). A person sees the checks they review, and
never decides a warning about their own entry. Deciding changes nothing else."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.models import User
from app.identity.schemas import Actor
from app.modules.checks import common
from app.modules.checks.models import STATUSES, Warning, WarningRecord

PAGE = 50
MIN_NOTE = 5
OWN_ENTRY = "This warning is about something you entered, so someone else must decide it."


@dataclass(frozen=True, slots=True)
class Row:
    id: uuid.UUID
    label: str
    high: bool
    reason: str
    subject: str
    amount: Decimal | None
    found: str


@dataclass(frozen=True, slots=True)
class Listing:
    rows: list[Row]
    counts: dict[str, int]
    total: int  # matching the filters
    page: int
    pages: int


def _seen(db: Session, actor: Actor) -> list[str]:
    checks = common.reviewable(db, actor)
    if not checks:
        raise PermissionDenied()
    return checks


def listing(
    db: Session, actor: Actor, *, status: str = "open", check: str = "", q: str = "", page: int = 1
) -> Listing:
    checks = _seen(db, actor)
    counts: dict[str, int] = dict.fromkeys(STATUSES, 0)
    counts.update(
        db.execute(
            select(Warning.status, func.count())
            .where(common.visible(db, actor, checks))
            .group_by(Warning.status)
        ).all()
    )
    where = [
        common.visible(db, actor, [check] if check in checks else checks),
        Warning.status == status,
    ]
    text = " ".join(q.split())
    if text:
        like = "%" + text.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"
        where.append(or_(Warning.subject.ilike(like), Warning.reason.ilike(like)))
    total = int(db.scalar(select(func.count()).select_from(Warning).where(*where)) or 0)
    pages = max(1, -(-total // PAGE))
    page = min(max(1, page), pages)
    rows = db.scalars(
        select(Warning)
        .where(*where)
        .order_by(Warning.severity, Warning.found_at.desc(), Warning.id)  # "high" sorts first
        .offset((page - 1) * PAGE)
        .limit(PAGE)
    )
    return Listing(
        [
            Row(
                w.id,
                common.LABELS[w.check],
                w.severity == "high",
                w.reason,
                w.subject,
                w.amount,
                common.when(w.found_at),
            )
            for w in rows
        ],
        counts,
        total,
        page,
        pages,
    )


@dataclass(frozen=True, slots=True)
class Link:
    label: str
    href: str


@dataclass(frozen=True, slots=True)
class View:
    warning: Warning
    label: str
    found: str
    records: list[Link]
    decided_by: str | None
    own: bool  # about something this person entered

    @property
    def can_decide(self) -> bool:
        return not self.own and self.warning.status == "open"

    @property
    def can_reopen(self) -> bool:
        return not self.own and self.warning.status in ("fine", "problem")


def get(db: Session, actor: Actor, warning_id: uuid.UUID) -> View:
    row = _one(db, actor, warning_id)
    records = db.scalars(
        select(WarningRecord)
        .where(WarningRecord.warning_id == row.id)
        .order_by(WarningRecord.position)
    )
    decider = db.get(User, row.decided_by) if row.decided_by else None
    return View(
        row,
        common.LABELS[row.check],
        common.when(row.found_at),
        [Link(r.label, common.href(r.entity_type, r.entity_id)) for r in records],
        decider.full_name if decider else None,
        str(actor.user_id) in row.involved,
    )


def _one(db: Session, actor: Actor, warning_id: uuid.UUID, *, lock: bool = False) -> Warning:
    checks = _seen(db, actor)
    query = select(Warning).where(Warning.id == warning_id, common.visible(db, actor, checks))
    row = db.scalars(query.with_for_update() if lock else query).first()
    if row is None:
        raise NotFound()
    return row


def _not_own(actor: Actor, row: Warning) -> None:
    if str(actor.user_id) in row.involved:
        raise PermissionDenied(OWN_ENTRY)


def decide(db: Session, actor: Actor, warning_id: uuid.UUID, *, decision: str, note: str) -> None:
    row = _one(db, actor, warning_id, lock=True)
    _not_own(actor, row)
    if decision not in ("fine", "problem"):
        raise ValidationFailed(field_errors={"form": "Choose what you decided."})
    if row.status != "open":
        raise Conflict("This warning was already decided. Reload to see it.")
    note = note.strip()[:2000]
    if len(note) < MIN_NOTE:
        raise ValidationFailed(
            field_errors={
                "note": "Say why it's fine."
                if decision == "fine"
                else "Say what the problem is, so others can follow it up."
            }
        )
    row.status, row.note = decision, note
    row.decided_by, row.decided_at = actor.user_id, clock.now()
    db.flush()
    _record(db, actor, row, "checks.warning.decide", "open", reason=note)


def reopen(db: Session, actor: Actor, warning_id: uuid.UUID) -> None:
    row = _one(db, actor, warning_id, lock=True)
    _not_own(actor, row)
    if row.status not in ("fine", "problem"):
        raise Conflict("Only a decided warning can be reopened.")
    before = row.status
    row.status, row.note, row.decided_by, row.decided_at = "open", None, None, None
    db.flush()
    _record(db, actor, row, "checks.warning.reopen", before)


def _record(
    db: Session, actor: Actor, row: Warning, action: str, before: str, *, reason: str | None = None
) -> None:
    record_by(
        db,
        actor,
        action,
        entity_type="check_warning",
        entity_id=str(row.id),
        changes={
            "status": {"from": before, "to": row.status},
            "check": row.check,
            "record": row.subject,
        },
        reason=reason,
    )


# ------------------------------------------------------------------ on the records


@dataclass(frozen=True, slots=True)
class Notice:
    title: str
    text: str
    high: bool
    link: str | None  # for people who may review it
    decided_at: datetime | None = None


def notices(
    db: Session, actor: Actor, entity_type: str, entity_id: uuid.UUID, *, check: str = ""
) -> list[Notice]:
    """The warnings to show on a record's page, to anyone who can open it: those still
    open, and those marked as a real problem."""
    query = (
        select(Warning)
        .where(
            Warning.status.in_(("open", "problem")),
            Warning.id.in_(
                select(WarningRecord.warning_id).where(
                    WarningRecord.entity_type == entity_type, WarningRecord.entity_id == entity_id
                )
            ),
        )
        .order_by(Warning.severity, Warning.found_at.desc())
    )
    if check:
        query = query.where(Warning.check == check)
    rows = list(db.scalars(query))
    if not rows:
        return []
    checks = common.reviewable(db, actor)
    out = []
    for w in rows:
        text = w.reason
        if w.check == common.BANK:
            text += " Confirm it with the supplier before you pay."
        if w.status == "problem":
            text += " Marked as a real problem."
        out.append(
            Notice(
                common.LABELS[w.check],
                text,
                w.severity == "high" or w.status == "problem",
                f"/checks/{w.id}" if w.check in checks else None,
            )
        )
    return out


def payment_notices(
    db: Session, actor: Actor, payment_id: uuid.UUID, supplier_id: uuid.UUID, *, draft: bool
) -> list[Notice]:
    """A payment's own warnings and, while it waits for approval, any about its supplier's
    bank details, even before the next run links the two."""
    out = notices(db, actor, "payment", payment_id)
    if draft:
        out += notices(db, actor, "supplier", supplier_id, check=common.BANK)
    seen: set[tuple[str, str]] = set()
    unique = []
    for n in out:
        if (n.title, n.text) not in seen:
            seen.add((n.title, n.text))
            unique.append(n)
    return unique
