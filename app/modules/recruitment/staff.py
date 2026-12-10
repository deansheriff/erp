"""Employees applying for jobs (ADR 0040, 17f), on the web (`/me/jobs`) and in the app.

- **Who:** any employee who's employed (active or on leave) and not leaving. They see
  every published job that hasn't closed, internal-only ones included.
- **Applying:** their name, email, phone and current position come from their HR
  record. They answer the screening questions (knock-outs apply as on the careers page)
  and may add a CV and a note. The job's hiring manager is told, as for any applicant;
  their line manager isn't.
- **Their view:** a simple status (Applied, In progress, Not progressed, Offer, Hired,
  Withdrawn), never the internal stage names or reasons. They can withdraw while it's
  Applied or In progress.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.core import clock, numbering
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.files import service as files
from app.files.purposes import MB
from app.identity.schemas import Actor
from app.modules.hr import service as people
from app.modules.recruitment import careers, common, pipeline
from app.modules.recruitment.careers import Upload
from app.modules.recruitment.jobs import location_label
from app.modules.recruitment.models import Application, ApplicationAnswer, Job, JobQuestion
from app.org import service as org

SUBMIT = "recruitment.application.submit"
NOTE_LIMIT = 2000
STATUS_LABELS = {
    "applied": "Applied",
    "in_progress": "In progress",
    "not_progressed": "Not progressed",
    "offer": "Offer",
    "hired": "Hired",
    "withdrawn": "Withdrawn",
}
STATUS_TONES = {
    "applied": "info",
    "in_progress": "info",
    "not_progressed": "danger",
    "offer": "success",
    "hired": "success",
    "withdrawn": "neutral",
}


def simple_status(row: Application) -> str:
    """What the employee sees: no stage names or reasons."""
    if row.status == "rejected":
        return "not_progressed"
    if row.status in ("withdrawn", "hired"):
        return row.status
    if row.stage == "offer":
        return "offer"
    return "applied" if row.stage == "applied" else "in_progress"


def _me(db: Session, actor: Actor) -> people.InternalApplicant:
    if not common.can(db, actor, SUBMIT):
        raise PermissionDenied()
    me = people.internal_applicant(db, actor.user_id)
    if me is None:
        raise PermissionDenied("Only current employees can apply for jobs here.")
    return me


def _is_open(job: Job) -> bool:
    return job.status == "published" and (
        job.closing_date is None or job.closing_date >= clock.today()
    )


@dataclass(frozen=True, slots=True)
class StaffJob:
    job: Job
    department: str
    location: str
    mine: Application | None  # their application, if they've applied


def _names(db: Session) -> tuple[dict[uuid.UUID, str], dict[uuid.UUID, str]]:
    departments = {d.id: d.name for d in org.list_departments(db, include_inactive=True)}
    branches = {b.id: b.name for b in org.list_reference(db, "branches")}
    return departments, branches


def _mine_by_job(db: Session, employee_id: uuid.UUID) -> dict[uuid.UUID, Application]:
    rows = db.scalars(
        select(Application)
        .where(Application.employee_id == employee_id)
        .order_by(Application.created_at)
    )
    return {row.job_id: row for row in rows}


def open_jobs(
    db: Session, actor: Actor, *, search: str = "", department: str = ""
) -> list[StaffJob]:
    me = _me(db, actor)
    departments, branches = _names(db)
    mine = _mine_by_job(db, me.employee_id)
    wanted = search.strip().lower()
    out = []
    for job in db.scalars(select(Job).where(Job.status == "published").order_by(Job.title)):
        if not _is_open(job):
            continue
        if wanted and wanted not in job.title.lower():
            continue
        if department and str(job.department_id) != department:
            continue
        out.append(
            StaffJob(
                job,
                departments.get(job.department_id, "") if job.department_id else "",
                location_label(job, branches),
                mine.get(job.id),
            )
        )
    return out


def department_choices(db: Session) -> list[tuple[uuid.UUID, str]]:
    return [(n.id, n.name) for n in org.list_departments(db)]


@dataclass(frozen=True, slots=True)
class StaffPosting:
    job: Job
    department: str
    location: str
    description_html: str
    questions: list[JobQuestion]
    me: people.InternalApplicant
    mine: Application | None
    is_hiring_manager: bool
    cv_limit_mb: int


def posting(db: Session, actor: Actor, job_id: uuid.UUID) -> StaffPosting:
    me = _me(db, actor)
    job = db.get(Job, job_id)
    if job is None or not _is_open(job):
        raise NotFound()
    departments, branches = _names(db)
    questions = list(
        db.scalars(
            select(JobQuestion).where(JobQuestion.job_id == job.id).order_by(JobQuestion.position)
        )
    )
    return StaffPosting(
        job=job,
        department=departments.get(job.department_id, "") if job.department_id else "",
        location=location_label(job, branches),
        description_html=careers.render_description(job.description),
        questions=questions,
        me=me,
        mine=_mine_by_job(db, me.employee_id).get(job.id),
        is_hiring_manager=job.hiring_manager_id == me.employee_id,
        cv_limit_mb=common.settings(db).cv_max_mb,
    )


@dataclass(frozen=True, slots=True)
class StaffApplyInput:
    answers: dict[str, str]  # question id: answer
    note: str
    cv: Upload | None


def apply(db: Session, actor: Actor, job_id: uuid.UUID, data: StaffApplyInput) -> uuid.UUID:
    p = posting(db, actor, job_id)
    job = db.scalars(select(Job).where(Job.id == job_id).with_for_update()).one()
    if p.mine is not None:
        raise Conflict("You've already applied for this job.")
    if p.is_hiring_manager:
        raise Conflict("You're the hiring manager for this job, so you can't apply for it.")
    errors: dict[str, str] = {}
    answers = {
        q.id: careers.check_answer(q, data.answers.get(str(q.id), ""), errors) for q in p.questions
    }
    careers.check_file(data.cv, "cv", p.cv_limit_mb * MB, errors)
    if len(data.note) > NOTE_LIMIT:
        errors["note"] = f"Keep the note under {NOTE_LIMIT:,} characters."
    if errors:
        raise ValidationFailed(field_errors=errors)
    s = common.settings(db)
    screened_out = any(careers.knocked_out(q, answers[q.id]) for q in p.questions)
    me = p.me
    row = Application(
        number=numbering.next_number(db, "application"),
        job_id=job.id,
        first_name=me.first_name[:80],
        last_name=me.last_name[:80],
        email=me.email.lower(),
        phone=me.phone[:30],
        location="",
        cover_letter=data.note.strip() or None,
        source="internal",
        employee_id=me.employee_id,
        consent_version=s.privacy_version,
        consent_at=clock.now(),
        talent_pool=False,
        status="rejected" if screened_out else "active",
        rejection_reason=common.SCREENING_REASON if screened_out else None,
        rejected_at=clock.now() if screened_out else None,
    )
    db.add(row)
    db.flush()
    for q in p.questions:
        db.add(
            ApplicationAnswer(
                application_id=row.id,
                question_id=q.id,
                question=q.text,
                hr_only=q.hr_only,
                value=answers[q.id],
            )
        )
    if data.cv is not None and data.cv.data:
        row.cv_file_id = files.upload(
            db,
            actor,
            purpose_key="recruitment_cv",
            entity_id=str(row.id),
            filename=data.cv.filename,
            declared_mime=data.cv.content_type,
            data=data.cv.data,
        )
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.application.submit",
        entity_type="application",
        entity_id=str(row.id),
        changes={"knocked_out": True} if screened_out else None,
    )
    pipeline.first_stage_change(db, row)
    pipeline.tell_hiring_manager(db, row, job)
    db.flush()
    return row.id


@dataclass(frozen=True, slots=True)
class Mine:
    app: Application
    job_title: str
    status: str  # a key of STATUS_LABELS
    can_withdraw: bool


def mine(db: Session, actor: Actor) -> list[Mine]:
    me = _me(db, actor)
    rows = list(
        db.scalars(
            select(Application)
            .where(Application.employee_id == me.employee_id)
            .order_by(Application.created_at.desc())
        )
    )
    titles = dict(
        db.execute(select(Job.id, Job.title).where(Job.id.in_({r.job_id for r in rows}))).all()
    )
    out = []
    for row in rows:
        status = simple_status(row)
        out.append(
            Mine(row, titles.get(row.job_id, ""), status, status in ("applied", "in_progress"))
        )
    return out


def withdraw(db: Session, actor: Actor, application_id: uuid.UUID) -> None:
    me = _me(db, actor)
    row = db.scalars(
        select(Application).where(Application.id == application_id).with_for_update()
    ).first()
    if row is None or row.employee_id != me.employee_id:
        raise NotFound()
    if simple_status(row) not in ("applied", "in_progress"):
        raise Conflict("This application can't be withdrawn now. Talk to HR.")
    pipeline.record_move(
        db, row, row.stage, "withdrawn", reason="Withdrawn by the candidate", by=actor.user_id
    )
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.applicant.withdraw",
        entity_type="application",
        entity_id=str(row.id),
    )
