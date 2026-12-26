"""Running the checks (ADR 0043): keep the warnings in step with what the rules find, send
bank-detail changes at once, and send the morning message."""

import logging
import uuid
from collections import Counter
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core import clock
from app.modules.checks import common, rules
from app.modules.checks.found import Found
from app.modules.checks.models import CheckSettings, Warning, WarningRecord
from app.modules.projects import service as projects
from app.notifications import service as notifications

log = logging.getLogger(__name__)
QUICK_LOOK = timedelta(days=2)


def _locked(db: Session) -> CheckSettings | None:
    """The settings row, held so two runs never overlap; None when another run has it."""
    common.settings(db)
    return db.scalars(
        select(CheckSettings).where(CheckSettings.id == 1).with_for_update(skip_locked=True)
    ).first()


def run(db: Session, *, full: bool = False) -> int:
    """Look for warnings; returns how many are new or returned. A quick run looks at the
    last two days and at credit limits; a full one at everything since checks were turned
    on and at the forecasts, and closes open warnings whose cause has gone."""
    s = _locked(db)
    if s is None or not s.enabled or s.since is None:
        return 0
    now = clock.now()
    start = max(s.since, now - QUICK_LOOK)
    if full:
        oldest = db.scalar(select(func.min(Warning.record_at)).where(Warning.status == "open"))
        start = min(s.since, oldest) if oldest else s.since
    found = {f.key: f for f in rules.look(db, s, start, now=now, full=full)}
    existing = {w.key: w for w in db.scalars(select(Warning).where(Warning.key.in_(found)))}
    fresh, urgent = 0, []
    for key, f in found.items():
        row = existing.get(key)
        if row is None:
            if f.record_at < s.since:
                continue
            row = Warning(key=key, check=f.check, found_at=now, record_at=f.record_at)
            is_new = True
        else:
            is_new = _returns(row, f)
        turned_high = f.high and (is_new or row.severity != "high")
        _fill(row, f, reopened=is_new)
        if is_new:
            row.status, row.found_at, row.told_at = "open", now, None
            row.decided_by = row.decided_at = row.note = None
            fresh += 1
        db.add(row)
        db.flush()
        _keep_records(db, row, f)
        if f.check == common.BANK and row.status == "open" and (is_new or turned_high):
            urgent.append(row)
    if full:
        _close_gone(db, set(found), common.switched_on(s), now)
    for row in urgent:
        _send_now(db, row)
    db.flush()
    return fresh


def _returns(row: Warning, f: Found) -> bool:
    """A warning that no longer applied and does again, or was marked fine and is now
    about something different. A real problem stays as it was marked."""
    return row.status == "gone" or (row.status == "fine" and row.signature != f.signature)


def _fill(row: Warning, f: Found, *, reopened: bool) -> None:
    if reopened or row.signature != f.signature:
        row.explanation = row.explained_at = None
    row.signature = f.signature
    row.severity = "high" if f.high else "normal"
    row.subject, row.reason, row.amount = f.subject[:200], f.reason, f.amount
    row.facts = [list(pair) for pair in f.facts]
    row.brief = list(f.brief)
    row.involved = sorted(str(i) for i in f.involved)
    row.owner_id = f.owner


def _keep_records(db: Session, row: Warning, f: Found) -> None:
    wanted = [(r.type, r.id, r.label[:300]) for r in f.records]
    held = [
        (r.entity_type, r.entity_id, r.label)
        for r in db.scalars(
            select(WarningRecord)
            .where(WarningRecord.warning_id == row.id)
            .order_by(WarningRecord.position)
        )
    ]
    if wanted == held:
        return
    db.execute(delete(WarningRecord).where(WarningRecord.warning_id == row.id))
    for position, (kind, record_id, label) in enumerate(wanted):
        db.add(
            WarningRecord(
                warning_id=row.id,
                entity_type=kind,
                entity_id=record_id,
                label=label,
                position=position,
            )
        )


def _close_gone(db: Session, found: set[str], on: set[str], now: object) -> None:
    for row in db.scalars(
        select(Warning).where(Warning.status == "open", Warning.check.in_(on or {""}))
    ):
        if row.key not in found:
            row.status, row.decided_at = "gone", now  # type: ignore[assignment]


# ------------------------------------------------------------------ telling people


def reviewers(db: Session, permission: str) -> list[uuid.UUID]:
    return notifications.deciders(db, lambda actor: common.can(db, actor, permission))


def _send_now(db: Session, row: Warning) -> None:
    """A bank-detail change: its own message, naming the supplier but not the account."""
    title = f"Bank details changed: {row.subject}"
    if row.severity == "high":
        title = f"Bank details changed near a payment: {row.subject}"
    notifications.notify(
        db,
        reviewers(db, common.REVIEWS[row.check]),
        "reminder",
        title,
        context="Confirm the new account with the supplier before paying.",
        link=f"/checks/{row.id}",
        entity_type="check_warning",
        entity_id=str(row.id),
    )
    row.told_at = clock.now()


def morning_message(db: Session) -> int:
    """Once a day, after the chosen time: one message to each reviewer saying how many
    open warnings are new since the last one. Returns how many people were told."""
    s = _locked(db)
    now = clock.now()
    today = clock.today()
    if s is None or not s.enabled or s.message_on == today:
        return 0
    if common.local(now).time() < s.message_at:
        return 0
    s.message_on = today
    rows = list(
        db.scalars(select(Warning).where(Warning.status == "open", Warning.told_at.is_(None)))
    )
    told = 0
    for person, count in sorted(_new_for(db, rows).items()):
        told += notifications.notify(
            db,
            [person],
            "reminder",
            f"{count} new warning{'s' if count != 1 else ''} to check",
            context="Things in your records that are worth a second look.",
            link="/checks",
        )
    for row in rows:
        row.told_at = now
    db.flush()
    return told


def _new_for(db: Session, rows: list[Warning]) -> dict[uuid.UUID, int]:
    """How many of these warnings each person reviews."""
    counts: Counter[uuid.UUID] = Counter()
    for permission in sorted(set(common.REVIEWS.values())):
        mine = sum(1 for w in rows if common.REVIEWS.get(w.check) == permission)
        if mine:
            counts.update(dict.fromkeys(reviewers(db, permission), mine))
    owned = Counter(w.owner_id for w in rows if w.check in common.PROJECTS and w.owner_id)
    if owned:
        managers = notifications.deciders(
            db, lambda actor: projects.forecasts.may_review(db, actor)[0]
        )
        for person in managers:
            if owned[person]:
                counts[person] += owned[person]
    return dict(counts)


def request_look(*, full: bool = False) -> None:
    """Ask a worker to look in a few seconds, once the page's change is saved. Best
    effort: the five-minute run (or the night's full one) finds it anyway."""
    try:
        from app.modules.checks import tasks  # noqa: PLC0415  (keep Celery out of requests)

        task = tasks.full_look if full else tasks.quick_look
        task.apply_async(countdown=5, retry=False)
    except Exception:  # noqa: BLE001
        log.info("checks.look_not_queued")
