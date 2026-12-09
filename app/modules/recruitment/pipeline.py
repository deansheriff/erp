"""The hiring pipeline (ADR 0040, 17c): a job's applicants as a list and a board, the
candidate page, moving between stages, notes, and the rejection email.

- **Access:** HR (Organisation scope) sees every job's applicants; the hiring manager
  (Self scope, through the Employee role) sees their own jobs'. HR-only answers, and
  holding or editing rejection emails, need `recruitment.applicant.salary`.
- **Stages:** people move applicants between Applied and the organisation's stages;
  Offer and Hired are reached through offers (17e). Rejected and Withdrawn are statuses:
  the application keeps the stage it reached, and moving it back to a stage makes it
  active again.
- **Rejecting:** it needs a reason from the settings and queues the rejection email,
  sent after the delay (2 days, to confirm) unless HR holds it. Moving the candidate back
  cancels it.
- **Withdrawing:** HR marks it, or the candidate uses the private link shown when they
  applied.
"""

import hashlib
import hmac
import uuid
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.authz import engine
from app.authz.engine import Resource
from app.core import clock
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.files import service as files
from app.identity.schemas import Actor
from app.mail import service as mail
from app.modules.hr import service as people
from app.modules.recruitment import common
from app.modules.recruitment.models import (
    Application,
    ApplicationAnswer,
    CandidateNote,
    Job,
    JobQuestion,
    RejectionEmail,
    StageChange,
)
from app.notifications import service as notifications
from app.org import service as org

READ = "recruitment.applicant.read"
MOVE = "recruitment.applicant.move"
SALARY = "recruitment.applicant.salary"
CLOSED_TABS = ("rejected", "withdrawn")
STATUS_LABELS = {
    "active": "Active",
    "rejected": "Rejected",
    "withdrawn": "Withdrawn",
    "hired": "Hired",
}
STATUS_TONES = {
    "active": "neutral",
    "rejected": "danger",
    "withdrawn": "neutral",
    "hired": "success",
}
SOURCE_LABELS = {"careers": "Careers page", "internal": "Internal"}
NOTE_LIMIT = 2000


def _resource(job: Job) -> Resource:
    return Resource(owner_employee_id=job.hiring_manager_id)


def can(db: Session, actor: Actor, permission: str, job: Job) -> bool:
    return bool(engine.check(db, actor.user_id, permission, _resource(job)))


def _job(db: Session, actor: Actor, job_id: uuid.UUID, permission: str = READ) -> Job:
    job = db.get(Job, job_id)
    if job is None or not can(db, actor, READ, job):
        raise NotFound()
    if permission != READ and not can(db, actor, permission, job):
        raise PermissionDenied()
    return job


def _application(
    db: Session,
    actor: Actor,
    application_id: uuid.UUID,
    permission: str = READ,
    *,
    lock: bool = False,
) -> tuple[Application, Job]:
    query = select(Application).where(Application.id == application_id)
    row = db.scalars(query.with_for_update() if lock else query).first()
    if row is None:
        raise NotFound()
    return row, _job(db, actor, row.job_id, permission)


def stage_labels(db: Session) -> dict[str, str]:
    return dict(common.stage_list(common.settings(db)))


def movable_stages(db: Session) -> list[tuple[str, str]]:
    """Where people can move an application: Applied and the organisation's stages."""
    return [
        (k, v) for k, v in common.stage_list(common.settings(db)) if k not in ("offer", "hired")
    ]


# ------------------------------------------------------------------ lists and the board


@dataclass(frozen=True, slots=True)
class Row:
    app: Application
    knocked_out: bool
    is_new: bool


def counts(db: Session, job_id: uuid.UUID) -> dict[str, int]:
    """Applications per tab: each stage's active ones, rejected, withdrawn and all."""
    out: dict[str, int] = {"all": 0, "rejected": 0, "withdrawn": 0}
    for stage, status, n in db.execute(
        select(Application.stage, Application.status, func.count())
        .where(Application.job_id == job_id)
        .group_by(Application.stage, Application.status)
    ):
        out["all"] += n
        key = stage if status in ("active", "hired") else status
        out[key] = out.get(key, 0) + n
    return out


def applicants(
    db: Session,
    actor: Actor,
    job_id: uuid.UUID,
    *,
    tab: str = "all",
    search: str = "",
    pool_only: bool = False,
) -> tuple[Job, list[Row]]:
    job = _job(db, actor, job_id)
    query = select(Application).where(Application.job_id == job.id)
    if tab in CLOSED_TABS:
        query = query.where(Application.status == tab)
    elif tab != "all":
        query = query.where(Application.stage == tab, Application.status.in_(("active", "hired")))
    if search.strip():
        like = f"%{search.strip()[:60]}%"
        query = query.where(
            or_(
                Application.first_name.ilike(like),
                Application.last_name.ilike(like),
                Application.email.ilike(like),
                func.concat(Application.first_name, " ", Application.last_name).ilike(like),
            )
        )
    if pool_only:
        query = query.where(Application.talent_pool.is_(True))
    rows = list(db.scalars(query.order_by(Application.created_at.desc()).limit(1000)))
    return job, [
        Row(
            r,
            r.status == "rejected" and r.rejection_reason == common.SCREENING_REASON,
            r.viewed_at is None,
        )
        for r in rows
    ]


@dataclass(frozen=True, slots=True)
class Column:
    key: str
    label: str
    rows: list[Row]


def board(db: Session, actor: Actor, job_id: uuid.UUID) -> tuple[Job, list[Column], dict[str, int]]:
    job, rows = applicants(db, actor, job_id, tab="all")
    active = [r for r in rows if r.app.status in ("active", "hired")]
    columns = [
        Column(key, label, [r for r in active if r.app.stage == key])
        for key, label in common.stage_list(common.settings(db))
    ]
    closed = {s: sum(1 for r in rows if r.app.status == s) for s in CLOSED_TABS}
    return job, columns, closed


# ------------------------------------------------------------------ the candidate


@dataclass(frozen=True, slots=True)
class FileLink:
    file_id: uuid.UUID
    name: str
    size: int | None


@dataclass(frozen=True, slots=True)
class HistoryItem:
    change: StageChange
    by: str | None


@dataclass(frozen=True, slots=True)
class NoteItem:
    note: CandidateNote
    author: str


@dataclass(frozen=True, slots=True)
class Other:
    app: Application
    job_title: str


@dataclass(frozen=True, slots=True)
class Candidate:
    app: Application
    job: Job
    answers: list[ApplicationAnswer]
    cv: FileLink | None
    cover: FileLink | None
    notes: list[NoteItem]
    history: list[HistoryItem]
    rejection: RejectionEmail | None
    others: list[Other]
    can_move: bool
    sees_pay: bool
    hidden_answers: int
    next_stage: tuple[str, str] | None
    knocked_out: bool = False
    stages: list[tuple[str, str]] = field(default_factory=list)


def _file(db: Session, row: Application, purpose: str) -> FileLink | None:
    """The newest version of the CV or cover letter (scanned or waiting for the scan)."""
    current = files.current_file(db, purpose_key=purpose, entity_id=str(row.id))
    if current is None:
        return None
    return FileLink(current.id, current.original_filename, current.size_bytes)


def candidate(db: Session, actor: Actor, application_id: uuid.UUID) -> Candidate:
    row, job = _application(db, actor, application_id)
    if row.viewed_at is None:
        row.viewed_at = clock.now()
        db.flush()
    sees_pay = bool(engine.check(db, actor.user_id, SALARY))
    all_answers = answers_of(db, row.id)
    answers = [a for a in all_answers if sees_pay or not a.hr_only]
    notes = list(
        db.scalars(
            select(CandidateNote)
            .where(CandidateNote.application_id == row.id)
            .order_by(CandidateNote.created_at.desc())
        )
    )
    history = list(
        db.scalars(
            select(StageChange)
            .where(StageChange.application_id == row.id)
            .order_by(StageChange.moved_at)
        )
    )
    who: set[uuid.UUID | None] = {n.author_id for n in notes}
    who.update(h.moved_by for h in history)
    names = common.user_names(db, who)
    rejection = db.scalars(
        select(RejectionEmail).where(
            RejectionEmail.application_id == row.id, RejectionEmail.status.in_(("waiting", "held"))
        )
    ).first()
    others = [
        Other(o, t)
        for o, t, hm in db.execute(
            select(Application, Job.title, Job.hiring_manager_id)
            .join(Job, Job.id == Application.job_id)
            .where(Application.email == row.email, Application.id != row.id)
            .order_by(Application.created_at.desc())
        ).all()
        if engine.check(db, actor.user_id, READ, Resource(owner_employee_id=hm))
    ]
    stages = movable_stages(db)
    keys = [k for k, _ in stages]
    next_stage = None
    if row.status == "active" and row.stage in keys and keys.index(row.stage) + 1 < len(keys):
        next_stage = stages[keys.index(row.stage) + 1]
    return Candidate(
        app=row,
        job=job,
        answers=answers,
        cv=_file(db, row, "recruitment_cv"),
        cover=_file(db, row, "recruitment_cover"),
        notes=[NoteItem(n, names.get(n.author_id, "—")) for n in notes],
        history=[HistoryItem(h, names.get(h.moved_by) if h.moved_by else None) for h in history],
        rejection=rejection,
        others=others,
        can_move=can(db, actor, MOVE, job) and row.status != "hired",
        sees_pay=sees_pay,
        hidden_answers=len(all_answers) - len(answers),
        next_stage=next_stage,
        knocked_out=row.status == "rejected" and row.rejection_reason == common.SCREENING_REASON,
        stages=stages,
    )


def answers_of(db: Session, application_id: uuid.UUID) -> list[ApplicationAnswer]:
    """An application's answers in the order the questions were asked (questions since
    removed come last)."""
    return list(
        db.scalars(
            select(ApplicationAnswer)
            .outerjoin(JobQuestion, JobQuestion.id == ApplicationAnswer.question_id)
            .where(ApplicationAnswer.application_id == application_id)
            .order_by(JobQuestion.position.nulls_last(), ApplicationAnswer.question)
        )
    )


# ------------------------------------------------------------------ moving


def _record(
    db: Session,
    row: Application,
    stage: str,
    status: str,
    *,
    reason: str | None,
    by: uuid.UUID | None,
) -> None:
    db.add(
        StageChange(
            application_id=row.id,
            from_stage=row.stage,
            from_status=row.status,
            to_stage=stage,
            to_status=status,
            reason=reason,
            moved_by=by,
        )
    )
    row.stage, row.status, row.updated_at = stage, status, clock.now()


def _cancel_rejection(db: Session, row: Application) -> None:
    for email in db.scalars(
        select(RejectionEmail).where(
            RejectionEmail.application_id == row.id, RejectionEmail.status.in_(("waiting", "held"))
        )
    ):
        email.status = "cancelled"


def _render(template: str, row: Application, job: Job, organisation: str) -> str:
    values = {"first_name": row.first_name, "job": job.title, "organisation": organisation}
    out = template
    for key, value in values.items():
        out = out.replace("{" + key + "}", value)
    return out


def record_move(
    db: Session,
    row: Application,
    stage: str,
    status: str,
    *,
    reason: str | None,
    by: uuid.UUID | None,
) -> None:
    """A move made by offers (17e): to Offer, Hired, or Withdrawn when they decline. Any
    waiting rejection email is cancelled."""
    _record(db, row, stage, status, reason=reason, by=by)
    _cancel_rejection(db, row)


def organisation_name(db: Session) -> str:
    view = org.get_organization(db)
    return view.display_name if view else "us"


def _queue_rejection(db: Session, row: Application, job: Job) -> None:
    s = common.settings(db)
    organisation = organisation_name(db)
    existing = db.scalars(
        select(RejectionEmail).where(RejectionEmail.application_id == row.id)
    ).first()
    if existing is not None and existing.status == "sent":
        return  # they've already been told once
    if existing is None:
        existing = RejectionEmail(application_id=row.id, subject="", body="", send_at=clock.now())
        db.add(existing)
    existing.subject = _render(s.rejection_subject, row, job, organisation)[:200]
    existing.body = _render(s.rejection_body, row, job, organisation)
    existing.send_at = clock.now() + timedelta(days=s.rejection_delay_days)
    existing.status, existing.edited_by, existing.sent_at = "waiting", None, None


def move(
    db: Session, actor: Actor, application_id: uuid.UUID, *, to: str, reason: str = ""
) -> None:
    """Move to a stage, or to Rejected (with a reason) or Withdrawn."""
    row, job = _application(db, actor, application_id, MOVE, lock=True)
    if row.status == "hired":
        raise Conflict("This candidate has been hired.")
    if to == "rejected":
        reasons = common.settings(db).rejection_reasons
        if reason not in reasons:
            raise ValidationFailed(field_errors={"reason": "Choose a reason."})
        if row.status == "rejected":
            raise Conflict("This candidate is already rejected.")
        _record(db, row, row.stage, "rejected", reason=reason, by=actor.user_id)
        row.rejection_reason, row.rejected_at = reason, clock.now()
        _queue_rejection(db, row, job)
    elif to == "withdrawn":
        if row.status == "withdrawn":
            raise Conflict("This candidate has already withdrawn.")
        note = reason.strip()[:200] or None
        _record(db, row, row.stage, "withdrawn", reason=note, by=actor.user_id)
        _cancel_rejection(db, row)
    else:
        if to not in dict(movable_stages(db)):
            raise ValidationFailed(field_errors={"to": "Choose a stage."})
        if row.status == "active" and row.stage == to:
            return
        _record(db, row, to, "active", reason=None, by=actor.user_id)
        row.rejection_reason, row.rejected_at = None, None
        _cancel_rejection(db, row)
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.applicant.move",
        entity_type="application",
        entity_id=str(row.id),
        changes={"to": to, **({"reason": reason} if reason else {})},
    )


def move_many(
    db: Session, actor: Actor, application_ids: list[uuid.UUID], *, to: str, reason: str = ""
) -> int:
    moved = 0
    for application_id in application_ids[:200]:
        try:
            with db.begin_nested():
                move(db, actor, application_id, to=to, reason=reason)
            moved += 1
        except Conflict:
            continue
    return moved


def add_note(db: Session, actor: Actor, application_id: uuid.UUID, text: str) -> None:
    row, _ = _application(db, actor, application_id)
    text = text.strip()
    if not text:
        raise ValidationFailed(field_errors={"note": "Write the note."})
    db.add(CandidateNote(application_id=row.id, author_id=actor.user_id, text=text[:NOTE_LIMIT]))
    db.flush()
    record_by(
        db, actor, "recruitment.applicant.note", entity_type="application", entity_id=str(row.id)
    )


# ------------------------------------------------------------------ the rejection email


def _waiting_email(db: Session, actor: Actor, application_id: uuid.UUID) -> RejectionEmail:
    row, _ = _application(db, actor, application_id)
    if not engine.check(db, actor.user_id, SALARY):
        raise PermissionDenied()
    email = db.scalars(
        select(RejectionEmail)
        .where(
            RejectionEmail.application_id == row.id, RejectionEmail.status.in_(("waiting", "held"))
        )
        .with_for_update()
    ).first()
    if email is None:
        raise Conflict("There's no rejection email waiting.")
    return email


def hold(db: Session, actor: Actor, application_id: uuid.UUID, *, held: bool) -> None:
    """Hold the rejection email (it never sends) or let it go again."""
    email = _waiting_email(db, actor, application_id)
    email.status = "held" if held else "waiting"
    if not held and email.send_at < clock.now():
        email.send_at = clock.now()
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.rejection_email." + ("hold" if held else "release"),
        entity_type="application",
        entity_id=str(application_id),
    )


def edit_email(
    db: Session, actor: Actor, application_id: uuid.UUID, *, subject: str, body: str
) -> None:
    email = _waiting_email(db, actor, application_id)
    errors: dict[str, str] = {}
    if not subject.strip():
        errors["subject"] = "Write a subject."
    if not body.strip():
        errors["body"] = "Write the message."
    if errors:
        raise ValidationFailed(field_errors=errors)
    email.subject, email.body, email.edited_by = subject.strip()[:200], body.strip(), actor.user_id
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.rejection_email.edit",
        entity_type="application",
        entity_id=str(application_id),
    )


def send_due(db: Session) -> int:
    """Send rejection emails whose time has come (the task, every 15 minutes)."""
    due = list(
        db.scalars(
            select(RejectionEmail)
            .where(RejectionEmail.status == "waiting", RejectionEmail.send_at <= clock.now())
            .with_for_update(skip_locked=True)
            .limit(200)
        )
    )
    sent = 0
    for email in due:
        row = db.get(Application, email.application_id)
        if row is None or row.status != "rejected":
            email.status = "cancelled"
            continue
        mail.queue(
            db,
            to=row.email,
            template="recruitment_rejection",
            context={
                "email_subject": email.subject,
                "body": email.body,
                "organisation": organisation_name(db),
            },
        )
        email.status, email.sent_at = "sent", clock.now()
        sent += 1
    db.flush()
    return sent


# ------------------------------------------------------------------ the withdraw link


def _signature(application_id: uuid.UUID) -> str:
    key = get_settings().secret_key.get_secret_value().encode()
    message = b"recruitment.withdraw:" + application_id.bytes
    return hmac.new(key, message, hashlib.sha256).hexdigest()[:32]


def withdraw_token(application_id: uuid.UUID) -> str:
    return f"{application_id.hex}.{_signature(application_id)}"


def _from_token(db: Session, token: str) -> Application:
    head, _, sig = token.partition(".")
    try:
        application_id = uuid.UUID(hex=head)
    except ValueError:
        raise NotFound() from None
    if not hmac.compare_digest(sig, _signature(application_id)):
        raise NotFound()
    row = db.get(Application, application_id)
    if row is None:
        raise NotFound()
    return row


@dataclass(frozen=True, slots=True)
class Withdrawal:
    number: str
    job_title: str
    status: str


def withdrawal(db: Session, token: str) -> Withdrawal:
    row = _from_token(db, token)
    job = db.get(Job, row.job_id)
    return Withdrawal(row.number, job.title if job else "", row.status)


def withdraw_by_candidate(db: Session, token: str, note: str) -> Withdrawal:
    row = _from_token(db, token)
    job = db.get(Job, row.job_id)
    if row.status in ("withdrawn", "hired"):
        return Withdrawal(row.number, job.title if job else "", row.status)
    _record(db, row, row.stage, "withdrawn", reason="Withdrawn by the candidate", by=None)
    row.withdrawn_note = note.strip()[:1000] or None
    _cancel_rejection(db, row)
    db.flush()
    record_by(
        db, None, "recruitment.applicant.withdraw", entity_type="application", entity_id=str(row.id)
    )
    return Withdrawal(row.number, job.title if job else "", "withdrawn")


# ------------------------------------------------------------------ new applications


def tell_hiring_manager(db: Session, row: Application, job: Job) -> None:
    """An inbox note to the hiring manager for each application that passes screening."""
    if row.status != "active" or job.hiring_manager_id is None:
        return
    user = people.accounts_of(db, {job.hiring_manager_id}).get(job.hiring_manager_id)
    if user is None:
        return
    notifications.notify(
        db,
        [user],
        "approval",
        f"New application for {job.title}",
        context=f"{row.first_name} {row.last_name} · {row.number}",
        link=f"/hr/recruitment/applicants/{row.id}",
        entity_type="application",
        entity_id=str(row.id),
    )


def first_stage_change(db: Session, row: Application) -> None:
    """The history's first line: applied from the careers page (or internally)."""
    db.add(
        StageChange(
            application_id=row.id,
            from_stage=None,
            from_status=None,
            to_stage="applied",
            to_status=row.status,
            reason=row.rejection_reason,
            moved_by=None,
        )
    )
