"""The public careers page (ADR 0040, 17b): published public jobs, one job with its
description and questions, and applying. Applicants don't sign in.

- The page confirms an application on screen; no email is sent.
- The CV and cover letter are attached as the Careers page service account, which holds
  only `recruitment.application.submit`.
- Spam: at most N applications an hour from one address (a salted hash of it is kept a
  day), and a hidden field people never fill in quietly drops the post.
- A knock-out answer still saves the application, straight to Rejected with the reason
  "Screening answer".
- The same email applying again for the same job replaces the first application while
  it's in Applied; later, it's refused.
"""

import hashlib
import hmac
import re
import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal, InvalidOperation

import markdown as md
import nh3
from sqlalchemy import ColumnElement, delete, func, select
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.authz import service as authz
from app.core import clock, numbering
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.formatting import format_size
from app.files import service as files
from app.files.purposes import MB
from app.identity import service as identity
from app.identity.schemas import Actor
from app.modules.recruitment import common, pipeline
from app.modules.recruitment.jobs import location_label
from app.modules.recruitment.models import (
    Application,
    ApplicationAnswer,
    ApplicationAttempt,
    Job,
    JobQuestion,
)
from app.org import service as org

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE = re.compile(r"^\+?[0-9 ()-]{7,20}$")
COVER_LETTER_LIMIT = 5000
TRAP_FIELD = "website"  # hidden from people; bots fill it in
SCREENING_REASON = common.SCREENING_REASON
MARKDOWN_TAGS = {
    "p", "br", "strong", "em", "ul", "ol", "li", "h2", "h3", "h4", "a", "blockquote", "hr",
}  # fmt: skip


def render_description(text: str) -> str:
    """A job's Markdown as HTML, keeping only harmless tags and links."""
    html = md.markdown(text, extensions=["sane_lists"])
    return nh3.clean(
        html,
        tags=MARKDOWN_TAGS,
        attributes={"a": {"href"}},
        url_schemes={"http", "https", "mailto"},
        link_rel="noopener noreferrer nofollow",
    )


# ------------------------------------------------------------------ reading


def _public() -> list[ColumnElement[bool]]:
    return [Job.status == "published", Job.internal_only.is_(False)]


@dataclass(frozen=True, slots=True)
class Listing:
    job: Job
    department: str | None
    location: str
    is_new: bool


def _names(db: Session) -> tuple[dict[uuid.UUID, str], dict[uuid.UUID, str]]:
    departments = {d.id: d.name for d in org.list_departments(db, include_inactive=True)}
    branches = {b.id: b.name for b in org.list_reference(db, "branches")}
    return departments, branches


def open_jobs(
    db: Session,
    *,
    search: str = "",
    department_id: uuid.UUID | None = None,
    location: str = "",
    employment_type: str = "",
) -> list[Listing]:
    """Published public jobs, newest first, with the filters the page offers."""
    query = select(Job).where(*_public())
    if search.strip():
        query = query.where(Job.title.ilike(f"%{search.strip()[:60]}%"))
    if department_id is not None:
        query = query.where(Job.department_id == department_id)
    if location == "remote":
        query = query.where(Job.branch_id.is_(None))
    elif common.uuid_or_none(location):
        query = query.where(Job.branch_id == common.uuid_or_none(location))
    if employment_type:
        query = query.where(Job.employment_type == employment_type)
    rows = list(db.scalars(query.order_by(Job.talent_pool, Job.published_at.desc()).limit(200)))
    departments, branches = _names(db)
    week_ago = clock.now() - timedelta(days=7)
    return [
        Listing(
            j,
            departments.get(j.department_id) if j.department_id else None,
            location_label(j, branches),
            bool(j.published_at and j.published_at >= week_ago),
        )
        for j in rows
    ]


def filters(db: Session) -> dict[str, object]:
    """Only the departments, locations and types that have open jobs."""
    rows = list(db.scalars(select(Job).where(*_public())))
    departments, branches = _names(db)
    return {
        "departments": sorted(
            {(d, departments[d]) for j in rows if (d := j.department_id) in departments},
            key=lambda p: p[1],
        ),
        "branches": sorted(
            {(b, branches[b]) for j in rows if (b := j.branch_id) in branches}, key=lambda p: p[1]
        ),
        "remote": any(j.branch_id is None for j in rows),
        "types": sorted({j.employment_type for j in rows}),
        "count": len(rows),
    }


@dataclass(frozen=True, slots=True)
class Posting:
    job: Job
    department: str | None
    location: str
    description_html: str
    questions: list[JobQuestion] = field(default_factory=list)
    open: bool = True  # False once closed: the page says so and takes no applications


def posting(db: Session, slug: str) -> Posting:
    """A public job by its slug. A closed one still shows, without the form; drafts and
    internal-only jobs don't exist here."""
    job = db.scalars(
        select(Job).where(Job.slug == slug, Job.internal_only.is_(False), Job.status != "draft")
    ).first()
    if job is None:
        raise NotFound()
    departments, branches = _names(db)
    questions = list(
        db.scalars(
            select(JobQuestion).where(JobQuestion.job_id == job.id).order_by(JobQuestion.position)
        )
    )
    return Posting(
        job,
        departments.get(job.department_id) if job.department_id else None,
        location_label(job, branches),
        render_description(job.description),
        questions,
        open=job.status == "published"
        and (job.closing_date is None or job.closing_date >= clock.today()),
    )


# ------------------------------------------------------------------ applying


@dataclass(frozen=True, slots=True)
class Upload:
    filename: str | None
    content_type: str | None
    data: bytes


@dataclass(frozen=True, slots=True)
class ApplyInput:
    first_name: str
    last_name: str
    email: str
    phone: str
    location: str
    cover_letter: str
    answers: dict[str, str]  # question id: answer
    consent: bool
    talent_pool: bool
    cv: Upload | None
    cover_file: Upload | None
    trap: str = ""


@dataclass(frozen=True, slots=True)
class Received:
    number: str
    first_name: str
    email: str
    job_title: str
    withdraw_token: str = ""  # the private link shown on the confirmation (17c)


def address_hash(address: str | None) -> str:
    """A salted hash of the visitor's address: enough to count, never stored plainly."""
    key = get_settings().secret_key.get_secret_value().encode()
    return hmac.new(key, (address or "unknown").encode(), hashlib.sha256).hexdigest()


def _limited(db: Session, digest: str, limit: int) -> bool:
    since = clock.now() - timedelta(hours=1)
    count = db.scalar(
        select(func.count())
        .select_from(ApplicationAttempt)
        .where(ApplicationAttempt.address_hash == digest, ApplicationAttempt.created_at >= since)
    )
    return (count or 0) >= limit


def check_answer(q: JobQuestion, raw: str, errors: dict[str, str]) -> str:
    value = raw.strip()[:500]
    key = f"q_{q.id}"
    if not value:
        if q.required:
            errors[key] = "Answer this question."
        return ""
    if q.kind == "yes_no" and value not in ("yes", "no"):
        errors[key] = "Choose Yes or No."
    elif q.kind == "choice" and value not in q.choices:
        errors[key] = "Choose one of the answers."
    elif q.kind == "number":
        try:
            number = Decimal(value.replace(",", ""))
        except InvalidOperation:
            number = Decimal("NaN")
        if not number.is_finite():
            errors[key] = "Enter a number."
    return value


def knocked_out(q: JobQuestion, value: str) -> bool:
    rule = q.knockout or {}
    if not rule or not value:
        return False
    if q.kind == "yes_no":
        return value == rule.get("answer")
    if q.kind == "choice":
        return value in rule.get("answers", [])
    if q.kind == "number":
        try:
            return Decimal(value.replace(",", "")) < Decimal(rule["below"])
        except (InvalidOperation, KeyError):
            return False
    return False


def check_file(upload: Upload | None, key: str, limit: int, errors: dict[str, str]) -> None:
    if upload is None or not upload.data:
        return
    if len(upload.data) > limit:
        errors[key] = f"This file is too large. The limit is {format_size(limit)}."


def _careers_actor(db: Session) -> Actor:
    """The Careers page service account, made on first use with its role."""
    user_id = identity.create_service_account(db, None, name="Careers page", handle="careers")
    authz.grant_service_role(
        db, None, user_id=user_id, template_key="careers_page", reason="Careers page uploads"
    )
    actor = identity.service_actor(db, user_id)
    if actor is None:  # pragma: no cover  (just made active above)
        raise Conflict("The careers page isn't available right now.")
    return actor


def _validate(
    db: Session, data: ApplyInput, questions: list[JobQuestion]
) -> tuple[dict[str, str], dict[uuid.UUID, str]]:
    s = common.settings(db)
    errors: dict[str, str] = {}
    for key, value, label in (
        ("first_name", data.first_name, "your first name"),
        ("last_name", data.last_name, "your last name"),
    ):
        if not value.strip():
            errors[key] = f"Enter {label}."
    if not EMAIL.match(data.email.strip()):
        errors["email"] = "Enter your email address, like name@example.com."
    if not PHONE.match(data.phone.strip()):
        errors["phone"] = "Enter your phone number, like 0803 123 4567."
    if data.cv is None or not data.cv.data:
        errors["cv"] = "Attach your CV."
    limit = s.cv_max_mb * MB
    check_file(data.cv, "cv", limit, errors)
    check_file(data.cover_file, "cover_file", limit, errors)
    if len(data.cover_letter) > COVER_LETTER_LIMIT:
        errors["cover_letter"] = f"Keep the cover letter under {COVER_LETTER_LIMIT:,} characters."
    if not data.consent:
        errors["consent"] = "Agree to the privacy notice to apply."
    answers = {q.id: check_answer(q, data.answers.get(str(q.id), ""), errors) for q in questions}
    return errors, answers


def apply(db: Session, slug: str, data: ApplyInput, *, address: str | None) -> Received | None:
    """Receive an application. Returns None when the hidden trap field was filled in (the
    visitor still sees a confirmation, so bots learn nothing)."""
    job = db.scalars(select(Job).where(Job.slug == slug, *_public()).with_for_update()).first()
    if job is None or (job.closing_date is not None and job.closing_date < clock.today()):
        raise Conflict("This job has closed, so it isn't taking applications.")
    s = common.settings(db)
    digest = address_hash(address)
    if _limited(db, digest, s.rate_limit_per_hour):
        raise Conflict("Too many applications from your connection. Try again in an hour.")
    db.add(ApplicationAttempt(address_hash=digest))
    db.flush()
    if data.trap.strip():
        return None
    questions = list(
        db.scalars(
            select(JobQuestion).where(JobQuestion.job_id == job.id).order_by(JobQuestion.position)
        )
    )
    errors, answers = _validate(db, data, questions)
    if errors:
        raise ValidationFailed(field_errors=errors)

    email = data.email.strip().lower()
    row = db.scalars(
        select(Application)
        .where(Application.job_id == job.id, Application.email == email)
        .with_for_update()
    ).first()
    if row is not None and (row.stage != "applied" or row.status != "active"):
        raise Conflict("You've already applied for this job. HR has your application.")
    is_new = row is None
    if row is None:
        row = Application(
            number=numbering.next_number(db, "application"),
            job_id=job.id,
            email=email,
            source="careers",
            consent_version=s.privacy_version,
            consent_at=clock.now(),
        )
        db.add(row)
    else:  # a second application while still in Applied replaces the first
        db.execute(delete(ApplicationAnswer).where(ApplicationAnswer.application_id == row.id))
    row.first_name = data.first_name.strip()[:80]
    row.last_name = data.last_name.strip()[:80]
    row.phone = data.phone.strip()[:30]
    row.location = data.location.strip()[:120]
    row.cover_letter = data.cover_letter.strip() or None
    row.talent_pool = data.talent_pool
    row.consent_version, row.consent_at = s.privacy_version, clock.now()
    row.updated_at = clock.now()
    screened_out = any(knocked_out(q, answers[q.id]) for q in questions)
    row.status = "rejected" if screened_out else "active"
    row.rejection_reason = SCREENING_REASON if screened_out else None
    row.rejected_at = clock.now() if screened_out else None
    db.flush()
    for q in questions:
        db.add(
            ApplicationAnswer(
                application_id=row.id,
                question_id=q.id,
                question=q.text,
                hr_only=q.hr_only,
                value=answers[q.id],
            )
        )
    careers = _careers_actor(db)
    for upload, purpose, attr in (
        (data.cv, "recruitment_cv", "cv_file_id"),
        (data.cover_file, "recruitment_cover", "cover_file_id"),
    ):
        if upload is not None and upload.data:
            file_id = files.upload(
                db,
                careers,
                purpose_key=purpose,
                entity_id=str(row.id),
                filename=upload.filename,
                declared_mime=upload.content_type,
                data=upload.data,
                replaces=getattr(row, attr),  # a new version of an earlier application's
            )
            setattr(row, attr, file_id)
    db.flush()
    record_by(
        db,
        None,
        "recruitment.application.receive",
        entity_type="application",
        entity_id=str(row.id),
        changes={"knocked_out": True} if screened_out else None,
    )
    if is_new:
        pipeline.first_stage_change(db, row)
        pipeline.tell_hiring_manager(db, row, job)
        db.flush()
    return Received(
        row.number, row.first_name, row.email, job.title, pipeline.withdraw_token(row.id)
    )


def prune_attempts(db: Session) -> int:
    """Drop rate-limit records older than a day (the nightly task)."""
    result = db.execute(
        delete(ApplicationAttempt).where(
            ApplicationAttempt.created_at < clock.now() - timedelta(days=1)
        )
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def page_context(db: Session) -> dict[str, object]:
    """The organisation's name and initials, the introduction and the privacy notice."""
    view = org.get_organization(db)
    name = view.display_name if view else "Careers"
    initials = "".join(w[0] for w in name.split()[:2]).upper() or "K"
    s = common.settings(db)
    return {
        "org_name": name,
        "org_initials": initials,
        "intro": s.careers_intro,
        "privacy_notice": s.privacy_notice,
        "privacy_version": s.privacy_version,
        "keep_pool_months": s.keep_pool_months,
        "cv_limit": format_size(s.cv_max_mb * MB),
    }
