"""Company announcements (Phase 14b, ADR 0036).

People who hold `announcements.announcement.post` post to everyone or to chosen departments or
branches, within their scope: organisation scope may address anyone; department scope
only their own departments and those under them. Who it was sent to is fixed when it's
posted. The poster decides whether recipients must acknowledge it, and sees who has.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.authz import engine
from app.authz.permissions import Scope
from app.core import clock
from app.core.errors import NotFound, PermissionDenied, ValidationFailed
from app.files import service as files
from app.identity.models import User
from app.identity.schemas import Actor
from app.modules.announcements.models import (
    BODY_LIMIT,
    TITLE_LIMIT,
    Announcement,
    AnnouncementAttachment,
    AnnouncementRecipient,
)
from app.modules.hr import service as people
from app.notifications import service as notifications
from app.org import resolver as org_resolver
from app.org import service as org

POST = "announcements.announcement.post"


@dataclass(frozen=True, slots=True)
class Upload:
    filename: str | None
    mime: str | None
    data: bytes


@dataclass(frozen=True, slots=True)
class AudienceChoices:
    everyone: bool  # may address the whole organisation
    departments: list[tuple[uuid.UUID, str]]
    branches: list[tuple[uuid.UUID, str]]


@dataclass(frozen=True, slots=True)
class AnnouncementInput:
    title: str
    body: str
    audience: str  # everyone, chosen
    department_ids: list[str]
    branch_ids: list[str]
    requires_ack: bool


@dataclass(frozen=True, slots=True)
class AttachmentView:
    file_id: uuid.UUID
    name: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class AnnouncementView:
    id: uuid.UUID
    title: str
    excerpt: str
    poster: str
    posted_at: datetime
    audience: list[str]  # "Everyone", or the departments and branches
    requires_ack: bool
    acknowledged: bool
    read: bool
    mine: bool
    attachments: int
    acknowledged_count: int | None  # for the poster only
    recipient_count: int | None
    withdrawn: bool


@dataclass(frozen=True, slots=True)
class AnnouncementDetail:
    view: AnnouncementView
    body: str
    attachments: list[AttachmentView]


@dataclass(frozen=True, slots=True)
class Acknowledgement:
    user_id: uuid.UUID
    name: str
    at: datetime | None


# ------------------------------------------------------------------ who may address whom


def _scope(db: Session, actor: Actor) -> Scope | None:
    widest = engine.load_grants(db, actor.user_id).widest(POST)
    return widest if widest in (Scope.DEPARTMENT, Scope.ORGANIZATION) else None


def can_post(db: Session, actor: Actor) -> bool:
    return _scope(db, actor) is not None


def _own_departments(db: Session, actor: Actor) -> set[uuid.UUID]:
    employee = people.employee_of_user(db, actor.user_id)
    if employee is None:
        return set()
    out: set[uuid.UUID] = set()
    for department in org_resolver.departments_of(db, employee):
        out |= org_resolver.departments_under(db, department)
    return out


def audience_choices(db: Session, actor: Actor) -> AudienceChoices:
    scope = _scope(db, actor)
    if scope is None:
        raise PermissionDenied()
    departments = [(d.id, d.name) for d in org.list_departments(db) if d.is_active]
    if scope == Scope.ORGANIZATION:
        branches = [(b.id, b.name) for b in org.list_reference(db, "branches") if b.is_active]
        return AudienceChoices(True, departments, branches)
    allowed = _own_departments(db, actor)
    return AudienceChoices(False, [d for d in departments if d[0] in allowed], [])


def _ids(values: list[str]) -> set[uuid.UUID]:
    out = set()
    for value in values:
        try:
            out.add(uuid.UUID(value))
        except ValueError:
            continue
    return out


def _recipients(
    db: Session, audience: str, departments: set[uuid.UUID], branches: set[uuid.UUID]
) -> set[uuid.UUID]:
    if audience == "everyone":
        return set(db.scalars(select(User.id).where(User.status == "active")))
    today = clock.today()
    reached: set[uuid.UUID] = set()
    for department in departments:
        reached |= org_resolver.department_employees(
            db, org_resolver.departments_under(db, department), today
        )
    reached |= org.branch_employees(db, branches, today)
    accounts = people.accounts_of(db, reached)
    return set(
        db.scalars(
            select(User.id).where(User.id.in_(set(accounts.values())), User.status == "active")
        )
    )


# ------------------------------------------------------------------ posting


def _checked(
    data: AnnouncementInput, choices: AudienceChoices
) -> tuple[str, str, str, set[uuid.UUID], set[uuid.UUID]]:
    """The cleaned title, body, audience, departments and branches, or field errors."""
    errors: dict[str, str] = {}
    title, body = data.title.strip(), data.body.strip()
    if not title:
        errors["title"] = "Give it a title."
    elif len(title) > TITLE_LIMIT:
        errors["title"] = f"Keep the title under {TITLE_LIMIT} characters."
    if not body:
        errors["body"] = "Write the announcement."
    elif len(body) > BODY_LIMIT:
        errors["body"] = f"Keep it under {BODY_LIMIT:,} characters."
    departments, branches = _ids(data.department_ids), _ids(data.branch_ids)
    audience = data.audience if data.audience in ("everyone", "chosen") else ""
    problem = _audience_problem(audience, departments, branches, choices)
    if problem:
        errors["audience"] = problem
    if errors:
        raise ValidationFailed(field_errors=errors)
    return title, body, audience, departments, branches


def _audience_problem(
    audience: str, departments: set[uuid.UUID], branches: set[uuid.UUID], choices: AudienceChoices
) -> str | None:
    if not audience:
        return "Choose who it's for."
    if audience == "everyone":
        return None if choices.everyone else "You can post only to your own departments."
    if not departments and not branches:
        return "Choose at least one department or branch."
    allowed_departments = {d for d, _ in choices.departments}
    allowed_branches = {b for b, _ in choices.branches}
    if not departments <= allowed_departments or not branches <= allowed_branches:
        return "You can't post to some of the places you chose."
    return None


def post(
    db: Session, actor: Actor, data: AnnouncementInput, uploads: list[Upload] | None = None
) -> uuid.UUID:
    choices = audience_choices(db, actor)
    title, body, audience, departments, branches = _checked(data, choices)
    recipients = _recipients(db, audience, departments, branches) - {actor.user_id}
    if not recipients:
        raise ValidationFailed(field_errors={"audience": "Nobody is in the places you chose."})
    row = Announcement(
        title=title,
        body=body,
        audience=audience,
        department_ids=sorted(str(d) for d in departments),
        branch_ids=sorted(str(b) for b in branches),
        requires_ack=data.requires_ack,
        posted_by=actor.user_id,
    )
    db.add(row)
    db.flush()
    db.add_all(AnnouncementRecipient(announcement_id=row.id, user_id=u) for u in recipients)
    for upload in uploads or []:
        if not upload.data:
            continue
        file_id = files.upload(
            db,
            actor,
            purpose_key="announcement_attachment",
            entity_id=str(row.id),
            filename=upload.filename,
            declared_mime=upload.mime,
            data=upload.data,
        )
        db.add(
            AnnouncementAttachment(
                announcement_id=row.id,
                file_id=file_id,
                name=files.sanitise_filename(upload.filename),
                size_bytes=len(upload.data),
            )
        )
    record_by(
        db,
        actor,
        "announcements.announcement.post",
        entity_type="announcement",
        entity_id=str(row.id),
        changes={
            "title": {"from": None, "to": title},
            "audience": {"from": None, "to": ", ".join(_audience(db, row))},
            "recipients": {"from": None, "to": len(recipients)},
            "requires_ack": {"from": None, "to": data.requires_ack},
        },
    )
    notifications.notify(
        db,
        recipients,
        "announcement",
        f"Announcement: {title}",
        context=f"From {actor.full_name}" + (" · please acknowledge" if data.requires_ack else ""),
        link=f"/announcements/{row.id}",
        entity_type="announcement",
        entity_id=str(row.id),
    )
    return row.id


def withdraw(db: Session, actor: Actor, announcement_id: uuid.UUID) -> None:
    """The poster takes it down: recipients no longer see it."""
    row = db.get(Announcement, announcement_id)
    if row is None or row.posted_by != actor.user_id:
        raise NotFound()
    if row.withdrawn_at is None:
        row.withdrawn_at = clock.now()
        record_by(
            db, actor, "announcements.withdraw", entity_type="announcement", entity_id=str(row.id)
        )


# ------------------------------------------------------------------ reading


def _audience(db: Session, row: Announcement) -> list[str]:
    if row.audience == "everyone":
        return ["Everyone"]
    departments = {d.id: d.name for d in org.list_departments(db, include_inactive=True)}
    branches = {b.id: b.name for b in org.list_reference(db, "branches")}
    names = [departments.get(uuid.UUID(d), "") for d in row.department_ids]
    names += [branches.get(uuid.UUID(b), "") for b in row.branch_ids]
    return [n for n in names if n]


def _excerpt(body: str, limit: int = 180) -> str:
    text = " ".join(body.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _counts(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, int]]:
    """(recipients, acknowledged) per announcement."""
    if not ids:
        return {}
    rows = db.execute(
        select(
            AnnouncementRecipient.announcement_id,
            func.count(),
            func.count(AnnouncementRecipient.acknowledged_at),
        )
        .where(AnnouncementRecipient.announcement_id.in_(ids))
        .group_by(AnnouncementRecipient.announcement_id)
    ).all()
    return {a: (int(total), int(acked)) for a, total, acked in rows}


def _views(db: Session, actor: Actor, rows: list[Announcement]) -> list[AnnouncementView]:
    ids = [r.id for r in rows]
    mine = {
        r.announcement_id: r
        for r in db.scalars(
            select(AnnouncementRecipient).where(
                AnnouncementRecipient.announcement_id.in_(ids),
                AnnouncementRecipient.user_id == actor.user_id,
            )
        )
    }
    posters = dict(
        db.execute(
            select(User.id, User.full_name).where(User.id.in_({r.posted_by for r in rows}))
        ).all()
    )
    attachments = dict(
        db.execute(
            select(AnnouncementAttachment.announcement_id, func.count())
            .where(AnnouncementAttachment.announcement_id.in_(ids))
            .group_by(AnnouncementAttachment.announcement_id)
        ).all()
    )
    counts = _counts(db, [r.id for r in rows if r.posted_by == actor.user_id])
    out = []
    for r in rows:
        me = mine.get(r.id)
        own = r.posted_by == actor.user_id
        total, acked = counts.get(r.id, (0, 0))
        out.append(
            AnnouncementView(
                id=r.id,
                title=r.title,
                excerpt=_excerpt(r.body),
                poster=posters.get(r.posted_by, ""),
                posted_at=r.posted_at,
                audience=_audience(db, r),
                requires_ack=r.requires_ack,
                acknowledged=bool(me and me.acknowledged_at),
                read=own or bool(me and me.read_at),
                mine=own,
                attachments=int(attachments.get(r.id, 0)),
                acknowledged_count=acked if own else None,
                recipient_count=total if own else None,
                withdrawn=r.withdrawn_at is not None,
            )
        )
    return out


def feed(db: Session, actor: Actor, tab: str = "all") -> list[AnnouncementView]:
    """What this person may read: sent to them (not withdrawn), or posted by them.
    Tabs: all, to_acknowledge, mine."""
    received = select(AnnouncementRecipient.announcement_id).where(
        AnnouncementRecipient.user_id == actor.user_id
    )
    query = select(Announcement)
    if tab == "mine":
        query = query.where(Announcement.posted_by == actor.user_id)
    elif tab == "to_acknowledge":
        query = query.where(
            Announcement.withdrawn_at.is_(None),
            Announcement.requires_ack.is_(True),
            Announcement.id.in_(received.where(AnnouncementRecipient.acknowledged_at.is_(None))),
        )
    else:
        query = query.where(
            (Announcement.posted_by == actor.user_id)
            | (Announcement.id.in_(received) & Announcement.withdrawn_at.is_(None))
        )
    rows = list(db.scalars(query.order_by(Announcement.posted_at.desc()).limit(100)))
    return _views(db, actor, rows)


def to_acknowledge(db: Session, user_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(AnnouncementRecipient)
            .join(Announcement, Announcement.id == AnnouncementRecipient.announcement_id)
            .where(
                AnnouncementRecipient.user_id == user_id,
                AnnouncementRecipient.acknowledged_at.is_(None),
                Announcement.requires_ack.is_(True),
                Announcement.withdrawn_at.is_(None),
            )
        )
        or 0
    )


def _readable(db: Session, actor: Actor, announcement_id: uuid.UUID) -> Announcement:
    row = db.get(Announcement, announcement_id)
    if row is None:
        raise NotFound()
    if row.posted_by == actor.user_id:
        return row
    if (
        row.withdrawn_at is not None
        or db.get(AnnouncementRecipient, (row.id, actor.user_id)) is None
    ):
        raise NotFound()
    return row


def get(db: Session, actor: Actor, announcement_id: uuid.UUID) -> AnnouncementDetail:
    """Open an announcement; for a recipient this marks it read."""
    row = _readable(db, actor, announcement_id)
    me = db.get(AnnouncementRecipient, (row.id, actor.user_id))
    if me is not None and me.read_at is None:
        me.read_at = clock.now()
    attachments = [
        AttachmentView(a.file_id, a.name, a.size_bytes)
        for a in db.scalars(
            select(AnnouncementAttachment)
            .where(AnnouncementAttachment.announcement_id == row.id)
            .order_by(AnnouncementAttachment.name)
        )
    ]
    [view] = _views(db, actor, [row])
    return AnnouncementDetail(view, row.body, attachments)


def acknowledge(db: Session, actor: Actor, announcement_id: uuid.UUID) -> None:
    row = _readable(db, actor, announcement_id)
    me = db.get(AnnouncementRecipient, (row.id, actor.user_id))
    if me is None or not row.requires_ack:
        raise NotFound()
    now = clock.now()
    me.read_at = me.read_at or now
    if me.acknowledged_at is None:
        me.acknowledged_at = now
        record_by(
            db,
            actor,
            "announcements.acknowledge",
            entity_type="announcement",
            entity_id=str(row.id),
        )


def acknowledgements(
    db: Session, actor: Actor, announcement_id: uuid.UUID
) -> tuple[list[Acknowledgement], list[Acknowledgement]]:
    """For the poster: who has acknowledged (first first) and who hasn't yet."""
    row = db.get(Announcement, announcement_id)
    if row is None or row.posted_by != actor.user_id:
        raise NotFound()
    rows = db.execute(
        select(AnnouncementRecipient.user_id, User.full_name, AnnouncementRecipient.acknowledged_at)
        .join(User, User.id == AnnouncementRecipient.user_id)
        .where(AnnouncementRecipient.announcement_id == row.id)
        .order_by(User.full_name)
    ).all()
    done = sorted(
        (Acknowledgement(u, n, at) for u, n, at in rows if at is not None),
        key=lambda a: a.at or clock.now(),
    )
    waiting = [Acknowledgement(u, n, None) for u, n, at in rows if at is None]
    return done, waiting
