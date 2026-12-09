"""Jobs (ADR 0040): the listing HR writes from an approved requisition, or standalone (a
talent pool or general applications), with its screening questions. HR publishes and
closes jobs; a job closes by itself after its closing date. Published public jobs appear
on the careers page (17b)."""

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.core import clock
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.identity.schemas import Actor
from app.modules.recruitment import common
from app.modules.recruitment.models import (
    QUESTION_KINDS,
    WORK_PATTERNS,
    Application,
    Job,
    JobQuestion,
    JobRequisition,
)
from app.org import service as org

TABS = ("published", "draft", "closed", "all")
REMOTE = "remote"


@dataclass(frozen=True, slots=True)
class JobInput:
    title: str
    department_id: str
    location: str  # a branch id, or "remote"
    employment_type: str
    work_pattern: str
    openings: str
    closing_date: date | None
    description: str
    salary_min: str
    salary_max: str
    show_salary: bool
    internal_only: bool
    criteria: str  # one per line


def _row(db: Session, job_id: uuid.UUID, *, lock: bool = False) -> Job:
    query = select(Job).where(Job.id == job_id)
    row = db.scalars(query.with_for_update() if lock else query).first()
    if row is None:
        raise NotFound()
    return row


RESERVED_SLUGS = {
    "privacy",
    "withdraw",
    "interview",
    "offer",
}  # /careers/privacy, withdraw/…, interview/…


def _unique_slug(db: Session, text: str, own: uuid.UUID | None) -> str:
    base = common.slugify(text)
    slug, n = base, 1
    while True:
        if slug in RESERVED_SLUGS:
            n += 1
            slug = f"{base}-{n}"
            continue
        query = select(Job.id).where(Job.slug == slug)
        if own is not None:
            query = query.where(Job.id != own)
        if db.scalar(query) is None:
            return slug
        n += 1
        slug = f"{base}-{n}"


def defaults(db: Session, actor: Actor, requisition_id: uuid.UUID | None) -> dict[str, Any]:
    """The form's starting values: from an approved requisition, or blank."""
    common.require(db, actor, common.JOBS)
    s = common.settings(db)
    values: dict[str, Any] = {
        "employment_type": s.employment_types[0] if s.employment_types else "",
        "work_pattern": "on_site",
        "openings": "1",
        "criteria": "\n".join(s.scorecard_criteria),
    }
    if requisition_id is None:
        return values
    req = _approved_requisition(db, requisition_id)
    values.update(
        title=req.title,
        department_id=str(req.department_id or ""),
        location=str(req.branch_id or ""),
        openings=str(req.openings),
        salary_min=f"{req.budget_min:f}" if req.budget_min is not None else "",
        salary_max=f"{req.budget_max:f}" if req.budget_max is not None else "",
    )
    return values


def _approved_requisition(db: Session, requisition_id: uuid.UUID) -> JobRequisition:
    req = db.get(JobRequisition, requisition_id)
    if req is None:
        raise NotFound()
    if req.status != "approved":
        raise Conflict("Only an approved requisition can become a job.")
    if db.scalar(select(Job.id).where(Job.requisition_id == req.id)) is not None:
        raise Conflict("This requisition already has a job.")
    return req


def _clean(db: Session, data: JobInput, current_type: str | None) -> dict[str, Any]:
    errors: dict[str, str] = {}
    s = common.settings(db)
    title = data.title.strip()
    if not title:
        errors["title"] = "Enter the job title."
    department = common.uuid_or_none(data.department_id)
    departments = {d.id for d in org.list_departments(db)}
    if data.department_id and department not in departments:
        errors["department_id"] = "Choose an active department."
    if data.work_pattern not in WORK_PATTERNS:
        errors["work_pattern"] = "Choose on-site, hybrid or remote."
    branch = None
    if data.location != REMOTE:
        branch = common.uuid_or_none(data.location)
        branches = {b.id for b in org.list_reference(db, "branches") if b.is_active}
        if branch not in branches:
            errors["location"] = "Choose a branch, or Remote."
    elif data.work_pattern != "remote":
        errors["location"] = "A remote location needs the Remote work pattern."
    types = set(s.employment_types) | ({current_type} if current_type else set())
    if data.employment_type not in types:
        errors["employment_type"] = "Choose an employment type."
    openings = common.parse_count(data.openings, "openings", errors, low=1, high=100)
    low = common.parse_money(data.salary_min, "salary_min", errors, label="the lowest pay")
    high = common.parse_money(data.salary_max, "salary_max", errors, label="the highest pay")
    if low is not None and high is not None and high < low:
        errors["salary_max"] = "The highest can't be below the lowest."
    if data.show_salary and (low is None or high is None):
        errors["salary_min"] = "Enter the range to show it on the listing."
    criteria = [c.strip()[:60] for c in data.criteria.splitlines() if c.strip()]
    if len(criteria) > 12:
        errors["criteria"] = "Use at most 12 criteria."
    if errors:
        raise ValidationFailed(field_errors=errors)
    return {
        "title": title[:120],
        "department_id": department,
        "branch_id": branch,
        "employment_type": data.employment_type,
        "work_pattern": data.work_pattern,
        "openings": openings,
        "closing_date": data.closing_date,
        "description": data.description.strip(),
        "salary_min": low,
        "salary_max": high,
        "show_salary": data.show_salary,
        "internal_only": data.internal_only,
        "criteria": list(dict.fromkeys(criteria)),
    }


def save(
    db: Session,
    actor: Actor,
    job_id: uuid.UUID | None,
    data: JobInput,
    *,
    requisition_id: uuid.UUID | None = None,
) -> uuid.UUID:
    common.require(db, actor, common.JOBS)
    if job_id is None:
        req = _approved_requisition(db, requisition_id) if requisition_id else None
        values = _clean(db, data, None)
        row = Job(
            requisition_id=req.id if req else None,
            position_id=req.position_id if req else None,
            hiring_manager_id=req.hiring_manager_id if req else common.me(db, actor),
            talent_pool=req is None or req.position_id is None,
            created_by=actor.user_id,
            slug="",
            **values,
        )
        db.add(row)
        db.flush()
        row.slug = _unique_slug(db, _slug_text(db, row), row.id)
    else:
        row = _row(db, job_id, lock=True)
        values = _clean(db, data, row.employment_type)
        for key, value in values.items():
            setattr(row, key, value)
        if row.status == "draft":
            row.slug = _unique_slug(db, _slug_text(db, row), row.id)
    db.flush()
    record_by(
        db,
        actor,
        "recruitment.job." + ("update" if job_id else "create"),
        entity_type="job",
        entity_id=str(row.id),
    )
    return row.id


def _slug_text(db: Session, row: Job) -> str:
    if row.branch_id is None:
        return f"{row.title} remote" if row.work_pattern == "remote" else row.title
    branch = {b.id: b.name for b in org.list_reference(db, "branches")}.get(row.branch_id, "")
    return f"{row.title} {branch}"


def publish(db: Session, actor: Actor, job_id: uuid.UUID) -> None:
    common.require(db, actor, common.JOBS)
    row = _row(db, job_id, lock=True)
    if row.status == "published":
        raise Conflict("This job is already published.")
    problems: dict[str, str] = {}
    if not row.description.strip():
        problems["description"] = "Write the description before publishing."
    if row.closing_date is not None and row.closing_date < clock.today():
        problems["closing_date"] = "The closing date has passed. Change it or clear it."
    if problems:
        raise ValidationFailed(field_errors=problems)
    row.status, row.published_at, row.closed_at = "published", clock.now(), None
    db.flush()
    record_by(db, actor, "recruitment.job.publish", entity_type="job", entity_id=str(row.id))


def close(db: Session, actor: Actor, job_id: uuid.UUID) -> None:
    common.require(db, actor, common.JOBS)
    row = _row(db, job_id, lock=True)
    if row.status != "published":
        raise Conflict("Only a published job can be closed.")
    row.status, row.closed_at = "closed", clock.now()
    db.flush()
    record_by(db, actor, "recruitment.job.close", entity_type="job", entity_id=str(row.id))


def close_expired(db: Session) -> int:
    """Close published jobs whose closing date has passed (the nightly task)."""
    today = clock.today()
    rows = list(
        db.scalars(
            select(Job).where(Job.status == "published", Job.closing_date < today).with_for_update()
        )
    )
    for row in rows:
        row.status, row.closed_at = "closed", clock.now()
        record_by(db, None, "recruitment.job.close", entity_type="job", entity_id=str(row.id))
    db.flush()
    return len(rows)


# ------------------------------------------------------------------ screening questions


@dataclass(frozen=True, slots=True)
class QuestionInput:
    text: str
    kind: str
    choices: str = ""  # one per line
    required: bool = True
    hr_only: bool = False
    knockout_answer: str = ""  # yes_no: "yes" or "no"
    knockout_choices: str = ""  # choice: one per line
    knockout_below: str = ""  # number


def _knockout(
    data: QuestionInput, choices: list[str], errors: dict[str, str]
) -> dict[str, Any] | None:
    """The answer that rejects an application, by kind of question, or None."""
    if data.kind == "yes_no" and data.knockout_answer in ("yes", "no"):
        return {"answer": data.knockout_answer}
    if data.kind == "choice":
        rejecting = [c.strip() for c in data.knockout_choices.splitlines() if c.strip()]
        if any(c not in choices for c in rejecting):
            errors["q_knockout_choices"] = "Knock-out answers must be among the choices."
        elif rejecting and len(rejecting) == len(choices):
            errors["q_knockout_choices"] = "At least one choice must pass."
        elif rejecting:
            return {"answers": rejecting}
        return None
    if data.kind == "number" and data.knockout_below.strip():
        try:
            below = Decimal(data.knockout_below.strip().replace(",", ""))
        except InvalidOperation:
            below = Decimal("NaN")
        if below.is_finite():
            return {"below": f"{below.normalize():f}"}
        errors["q_knockout_below"] = "Enter a number."
    return None


def _clean_question(data: QuestionInput) -> dict[str, Any]:
    errors: dict[str, str] = {}
    text = data.text.strip()
    if not text:
        errors["q_text"] = "Write the question."
    if data.kind not in QUESTION_KINDS:
        errors["q_kind"] = "Choose the kind of answer."
    choices = list(dict.fromkeys(c.strip()[:80] for c in data.choices.splitlines() if c.strip()))
    if data.kind == "choice" and len(choices) < 2:
        errors["q_choices"] = "Give at least two choices, one per line."
    knockout = _knockout(data, choices, errors)
    if data.hr_only and knockout is not None:
        errors["q_hr_only"] = "An HR-only question can't knock anyone out."
    if errors:
        raise ValidationFailed(field_errors=errors)
    return {
        "text": text[:300],
        "kind": data.kind,
        "choices": choices if data.kind == "choice" else [],
        "required": data.required,
        "hr_only": data.hr_only,
        "knockout": knockout,
    }


def _questions(db: Session, job_id: uuid.UUID) -> list[JobQuestion]:
    return list(
        db.scalars(
            select(JobQuestion).where(JobQuestion.job_id == job_id).order_by(JobQuestion.position)
        )
    )


def _editable(db: Session, actor: Actor, job_id: uuid.UUID) -> Job:
    common.require(db, actor, common.JOBS)
    row = _row(db, job_id, lock=True)
    if row.status == "closed":
        raise Conflict("This job is closed.")
    return row


def save_question(
    db: Session,
    actor: Actor,
    job_id: uuid.UUID,
    question_id: uuid.UUID | None,
    data: QuestionInput,
) -> uuid.UUID:
    job = _editable(db, actor, job_id)
    values = _clean_question(data)
    if question_id is None:
        existing = _questions(db, job.id)
        if len(existing) >= 20:
            raise Conflict("A job can have at most 20 questions.")
        question = JobQuestion(job_id=job.id, position=len(existing), **values)
        db.add(question)
    else:
        found = db.get(JobQuestion, question_id)
        if found is None or found.job_id != job.id:
            raise NotFound()
        question = found
        for key, value in values.items():
            setattr(question, key, value)
    db.flush()
    record_by(db, actor, "recruitment.job.questions", entity_type="job", entity_id=str(job.id))
    return question.id


def delete_question(db: Session, actor: Actor, job_id: uuid.UUID, question_id: uuid.UUID) -> None:
    job = _editable(db, actor, job_id)
    found = db.get(JobQuestion, question_id)
    if found is None or found.job_id != job.id:
        raise NotFound()
    db.delete(found)
    db.flush()
    for i, q in enumerate(_questions(db, job.id)):
        q.position = i
    db.flush()
    record_by(db, actor, "recruitment.job.questions", entity_type="job", entity_id=str(job.id))


def move_question(
    db: Session, actor: Actor, job_id: uuid.UUID, question_id: uuid.UUID, *, up: bool
) -> None:
    job = _editable(db, actor, job_id)
    questions = _questions(db, job.id)
    index = next((i for i, q in enumerate(questions) if q.id == question_id), None)
    if index is None:
        raise NotFound()
    other = index - 1 if up else index + 1
    if 0 <= other < len(questions):
        questions[index], questions[other] = questions[other], questions[index]
        for i, q in enumerate(questions):
            q.position = 100 + i  # step clear of the old numbers first
        db.flush()
        for i, q in enumerate(questions):
            q.position = i
        db.flush()


# ------------------------------------------------------------------ reading


@dataclass(frozen=True, slots=True)
class Row:
    job: Job
    department: str | None
    location: str
    applicants: int
    new_applicants: int
    filled: int


def _filters(
    tab: str, search: str, department_id: uuid.UUID | None, location: str, employment_type: str
) -> list[ColumnElement[bool]]:
    where: list[ColumnElement[bool]] = []
    if tab in ("published", "draft", "closed"):
        where.append(Job.status == tab)
    if search.strip():
        where.append(Job.title.ilike(f"%{search.strip()}%"))
    if department_id is not None:
        where.append(Job.department_id == department_id)
    if location == REMOTE:
        where.append(Job.branch_id.is_(None))
    elif common.uuid_or_none(location):
        where.append(Job.branch_id == common.uuid_or_none(location))
    if employment_type:
        where.append(Job.employment_type == employment_type)
    return where


def list_jobs(
    db: Session,
    actor: Actor,
    *,
    tab: str = "published",
    search: str = "",
    department_id: uuid.UUID | None = None,
    location: str = "",
    employment_type: str = "",
) -> list[Row]:
    common.require(db, actor, common.JOBS)
    rows = list(
        db.scalars(
            select(Job)
            .where(*_filters(tab, search, department_id, location, employment_type))
            .order_by(Job.status, Job.created_at.desc())
            .limit(500)
        )
    )
    departments = {d.id: d.name for d in org.list_departments(db, include_inactive=True)}
    branches = {b.id: b.name for b in org.list_reference(db, "branches")}
    tally = _tally(db, [j.id for j in rows])
    return [
        Row(
            j,
            departments.get(j.department_id) if j.department_id else None,
            location_label(j, branches),
            *tally.get(j.id, (0, 0, 0)),
        )
        for j in rows
    ]


def _tally(db: Session, job_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, int, int]]:
    """Per job: applications, new ones (not yet opened, still in the running), and hires."""
    if not job_ids:
        return {}
    rows = db.execute(
        select(
            Application.job_id,
            func.count(),
            func.count().filter(Application.viewed_at.is_(None), Application.status == "active"),
            func.count().filter(Application.status == "hired"),
        )
        .where(Application.job_id.in_(job_ids))
        .group_by(Application.job_id)
    ).all()
    return {job_id: (total, new, hired) for job_id, total, new, hired in rows}


def location_label(job: Job, branches: dict[uuid.UUID, str]) -> str:
    where = branches.get(job.branch_id, "—") if job.branch_id else "Remote"
    pattern = common.PATTERN_LABELS[job.work_pattern]
    return where if where == "Remote" else f"{where} · {pattern}"


def tab_counts(db: Session, actor: Actor) -> dict[str, int]:
    common.require(db, actor, common.JOBS)
    found = dict(db.execute(select(Job.status, func.count()).group_by(Job.status)).all())
    return {
        "published": found.get("published", 0),
        "draft": found.get("draft", 0),
        "closed": found.get("closed", 0),
        "all": sum(found.values()),
    }


@dataclass(frozen=True, slots=True)
class View:
    job: Job
    requisition: JobRequisition | None
    hiring_manager: str | None
    questions: list[JobQuestion] = field(default_factory=list)


def get(db: Session, actor: Actor, job_id: uuid.UUID) -> View:
    common.require(db, actor, common.JOBS)
    row = _row(db, job_id)
    req = db.get(JobRequisition, row.requisition_id) if row.requisition_id else None
    manager = (
        common.employee_names(db, {row.hiring_manager_id}).get(row.hiring_manager_id)
        if row.hiring_manager_id
        else None
    )
    return View(row, req, manager, _questions(db, row.id))


def form_values(job: Job) -> dict[str, Any]:
    return {
        "title": job.title,
        "department_id": str(job.department_id or ""),
        "location": str(job.branch_id) if job.branch_id else REMOTE,
        "employment_type": job.employment_type,
        "work_pattern": job.work_pattern,
        "openings": str(job.openings),
        "closing_date": job.closing_date.isoformat() if job.closing_date else "",
        "description": job.description,
        "salary_min": f"{job.salary_min:f}" if job.salary_min is not None else "",
        "salary_max": f"{job.salary_max:f}" if job.salary_max is not None else "",
        "show_salary": job.show_salary,
        "internal_only": job.internal_only,
        "criteria": "\n".join(job.criteria),
    }


def job_choices(db: Session) -> dict[str, Any]:
    s = common.settings(db)
    return {
        "departments": [(d.id, d.name) for d in org.list_departments(db)],
        "branches": [(b.id, b.name) for b in org.list_reference(db, "branches") if b.is_active],
        "types": list(s.employment_types),
    }
