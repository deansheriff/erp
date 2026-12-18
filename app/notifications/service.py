"""The inbox (brief section 9.15) and quiet hours (ADR 0036).

Modules call `notify` inside their own transaction when something happens that a person
should hear about. The rows are the inbox; after the transaction commits, a worker
pushes them to the person's phones (app/notifications/push.py) unless their quiet hours
hold them. A notification says who and what, never a message's text.
"""

import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, time
from zoneinfo import ZoneInfo

from sqlalchemy import event, func, select, update
from sqlalchemy.orm import Session

from app.core import clock
from app.core.config import get_settings
from app.core.errors import NotFound, ValidationFailed
from app.identity import service as identity
from app.identity.models import User
from app.identity.schemas import Actor
from app.notifications.models import KINDS, Notification, NotificationPreference
from app.realtime import broker as realtime

PUSH_PENDING = "notifications.push_pending"
PAGE = 50


@dataclass(frozen=True, slots=True)
class NotificationView:
    id: uuid.UUID
    kind: str
    title: str
    context: str | None
    link: str | None
    created_at: datetime
    read: bool


@dataclass(frozen=True, slots=True)
class Preferences:
    quiet_enabled: bool
    quiet_start: time | None
    quiet_end: time | None


def notify(
    db: Session,
    user_ids: Iterable[uuid.UUID],
    kind: str,
    title: str,
    *,
    context: str | None = None,
    link: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    exclude: uuid.UUID | None = None,
) -> int:
    """Add one inbox entry per person (never to `exclude`, usually whoever acted) and
    push them to phones once `db` commits. `title` says who and what; `context` adds
    where (a conversation's name, a request's dates). Never pass a message's text."""
    if kind not in KINDS:
        raise ValueError(f"unknown notification kind: {kind}")
    recipients = {u for u in user_ids if u != exclude}
    for user_id in recipients:
        db.add(
            Notification(
                user_id=user_id,
                kind=kind,
                title=title[:200],
                context=(context or "")[:200] or None,
                link=(link or "")[:300] or None,
                entity_type=entity_type,
                entity_id=entity_id,
            )
        )
    if recipients:
        db.info[PUSH_PENDING] = True
        # Open pages play a sound and, in a background tab, show a pop-up. `id` lets a
        # person's tabs agree which one of them plays it.
        realtime.notify_after_commit(
            db,
            recipients,
            {
                "type": "notification",
                "id": str(uuid.uuid4()),
                "kind": kind,
                "title": title[:200],
                "context": (context or "")[:200],
                "link": (link or "")[:300],
            },
        )
    return len(recipients)


@event.listens_for(Session, "after_commit")
def _push_after_commit(session: Session) -> None:
    if session.info.pop(PUSH_PENDING, False):
        request_push()


@event.listens_for(Session, "after_rollback")
def _drop_after_rollback(session: Session) -> None:
    session.info.pop(PUSH_PENDING, None)


def request_push() -> None:
    """Ask a worker to push soon. Best effort: the beat schedule sweeps pending pushes
    anyway, so a missing broker only delays them."""
    try:
        from app.notifications import tasks  # noqa: PLC0415  (keep Celery out of requests)

        tasks.push_pending.apply_async(retry=False)
    except Exception:  # noqa: BLE001
        return


def deciders(
    db: Session, may_decide: Callable[[Actor], bool], *, exclude: uuid.UUID | None = None
) -> list[uuid.UUID]:
    """Everyone who may decide something now, by asking the module's own check for each
    active person. Used only to tell them; the decision itself is checked again."""
    out = []
    for user_id in db.scalars(select(User.id).where(User.status == "active")):
        if user_id == exclude:
            continue
        actor = identity.actor_for_user(db, user_id)
        if actor is not None and may_decide(actor):
            out.append(user_id)
    return out


def forget(db: Session, entity_type: str, entity_ids: Iterable[str]) -> int:
    """Delete everyone's notifications about these records (ADR 0040: erasing a candidate,
    whose name is in them)."""
    ids = list(entity_ids)
    if not ids:
        return 0
    rows = list(
        db.scalars(
            select(Notification).where(
                Notification.entity_type == entity_type, Notification.entity_id.in_(ids)
            )
        )
    )
    for row in rows:
        db.delete(row)
    db.flush()
    return len(rows)


# ------------------------------------------------------------------ the inbox


def _view(row: Notification) -> NotificationView:
    return NotificationView(
        row.id, row.kind, row.title, row.context, row.link, row.created_at, row.read_at is not None
    )


def inbox(
    db: Session,
    actor: Actor,
    *,
    kind: str = "",
    unread_only: bool = False,
    before: datetime | None = None,
    limit: int = PAGE,
) -> list[NotificationView]:
    query = select(Notification).where(Notification.user_id == actor.user_id)
    if kind in KINDS:
        query = query.where(Notification.kind == kind)
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    if before is not None:
        query = query.where(Notification.created_at < before)
    rows = db.scalars(query.order_by(Notification.created_at.desc()).limit(min(limit, 100)))
    return [_view(r) for r in rows]


def unread_count(db: Session, user_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.user_id == user_id, Notification.read_at.is_(None))
        )
        or 0
    )


def unread_by_kind(db: Session, user_id: uuid.UUID) -> dict[str, int]:
    rows = db.execute(
        select(Notification.kind, func.count())
        .where(Notification.user_id == user_id, Notification.read_at.is_(None))
        .group_by(Notification.kind)
    ).all()
    return {str(kind): int(count) for kind, count in rows}


def mark_read(db: Session, actor: Actor, notification_id: uuid.UUID) -> str | None:
    """Mark one as read and return where it leads."""
    row = db.get(Notification, notification_id)
    if row is None or row.user_id != actor.user_id:
        raise NotFound()
    if row.read_at is None:
        row.read_at = clock.now()
    return row.link


def mark_all_read(db: Session, actor: Actor, *, kind: str = "") -> int:
    stmt = update(Notification).where(
        Notification.user_id == actor.user_id, Notification.read_at.is_(None)
    )
    if kind in KINDS:
        stmt = stmt.where(Notification.kind == kind)
    result = db.execute(stmt.values(read_at=clock.now()))
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


# ------------------------------------------------------------------ quiet hours


def preferences(db: Session, user_id: uuid.UUID) -> Preferences:
    row = db.get(NotificationPreference, user_id)
    if row is None:
        return Preferences(False, None, None)
    return Preferences(row.quiet_enabled, row.quiet_start, row.quiet_end)


def _clock_time(value: str, field: str, errors: dict[str, str]) -> time | None:
    try:
        return time.fromisoformat(value.strip()) if value.strip() else None
    except ValueError:
        errors[field] = "Enter a time such as 21:00."
        return None


def save_preferences(db: Session, actor: Actor, *, enabled: bool, start: str, end: str) -> None:
    errors: dict[str, str] = {}
    quiet_start = _clock_time(start, "quiet_start", errors)
    quiet_end = _clock_time(end, "quiet_end", errors)
    if enabled and not errors:
        if quiet_start is None:
            errors["quiet_start"] = "Choose when quiet hours start."
        if quiet_end is None:
            errors["quiet_end"] = "Choose when quiet hours end."
        if quiet_start is not None and quiet_start == quiet_end:
            errors["quiet_end"] = "Quiet hours must end at a different time."
    if errors:
        raise ValidationFailed(field_errors=errors)
    row = db.get(NotificationPreference, actor.user_id)
    if row is None:
        row = NotificationPreference(user_id=actor.user_id)
        db.add(row)
    row.quiet_enabled = enabled
    row.quiet_start = quiet_start
    row.quiet_end = quiet_end


def in_quiet_hours(prefs: Preferences, moment: datetime) -> bool:
    """Whether `moment` falls in the person's quiet hours, in the organisation's time
    zone. A window may run past midnight (21:00 to 07:00)."""
    if not prefs.quiet_enabled or prefs.quiet_start is None or prefs.quiet_end is None:
        return False
    local = moment.astimezone(ZoneInfo(get_settings().timezone)).time()
    start, end = prefs.quiet_start, prefs.quiet_end
    if start < end:
        return start <= local < end
    return local >= start or local < end
