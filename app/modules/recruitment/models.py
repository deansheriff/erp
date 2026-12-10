"""Recruitment (ADR 0040), stage 17a: the settings, requisitions (requests to hire, which
an HR Manager approves), and jobs with their screening questions. Applications,
interviews and offers arrive in later stages."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, IdMixin

Money = Numeric(16, 2)
REQUISITION_KINDS = ("existing", "new", "standalone")
REQUISITION_STATUSES = ("draft", "submitted", "approved", "rejected", "cancelled")
JOB_STATUSES = ("draft", "published", "closed")
WORK_PATTERNS = ("on_site", "hybrid", "remote")
QUESTION_KINDS = ("yes_no", "choice", "text", "number")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class RecruitmentSettings(Base):
    """One row (id 1). Every figure is a default to confirm before go-live."""

    __tablename__ = "recruitment_settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="one_row"),
        CheckConstraint("rejection_delay_days BETWEEN 0 AND 30", name="rejection_delay"),
        CheckConstraint("offer_expiry_days BETWEEN 1 AND 90", name="offer_expiry"),
        CheckConstraint("keep_months BETWEEN 1 AND 120", name="keep_months"),
        CheckConstraint("keep_pool_months BETWEEN 1 AND 120", name="keep_pool_months"),
        CheckConstraint("rate_limit_per_hour BETWEEN 1 AND 100", name="rate_limit"),
        CheckConstraint("cv_max_mb BETWEEN 1 AND 25", name="cv_max"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    # The stages between Applied and Offer: [{"key": "screening", "label": "Screening"}].
    # Applied, Offer, Hired, Rejected and Withdrawn are fixed.
    stages: Mapped[list[dict[str, str]]] = mapped_column(JSONB, server_default="[]")
    rejection_reasons: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    scorecard_criteria: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    employment_types: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    rejection_delay_days: Mapped[int] = mapped_column(SmallInteger, server_default="2")
    offer_expiry_days: Mapped[int] = mapped_column(SmallInteger, server_default="7")
    keep_months: Mapped[int] = mapped_column(SmallInteger, server_default="6")
    keep_pool_months: Mapped[int] = mapped_column(SmallInteger, server_default="12")
    rate_limit_per_hour: Mapped[int] = mapped_column(SmallInteger, server_default="5")
    cv_max_mb: Mapped[int] = mapped_column(SmallInteger, server_default="10")
    careers_intro: Mapped[str] = mapped_column(Text, server_default="")
    privacy_notice: Mapped[str] = mapped_column(Text, server_default="")
    # Changing the notice starts a new version; applicants consent to the one they saw.
    privacy_version: Mapped[int] = mapped_column(Integer, server_default="1")
    privacy_updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # The rejection email (17c): {first_name}, {job} and {organisation} are filled in.
    rejection_subject: Mapped[str] = mapped_column(String(200), server_default="")
    rejection_body: Mapped[str] = mapped_column(Text, server_default="")
    # The offer letter (17e), with merge fields, and the default probation (to confirm).
    offer_letter: Mapped[str] = mapped_column(Text, server_default="")
    probation_months: Mapped[int] = mapped_column(SmallInteger, server_default="6")


class JobRequisition(IdMixin, Base):
    """A request to hire: for an existing vacant position, a new position (created vacant
    when an HR Manager approves), or standalone (a talent pool or general applications)."""

    __tablename__ = "recruitment_requisitions"
    __table_args__ = (
        CheckConstraint(_in("kind", REQUISITION_KINDS), name="kind"),
        CheckConstraint(_in("status", REQUISITION_STATUSES), name="status"),
        CheckConstraint("openings BETWEEN 1 AND 100", name="openings"),
        CheckConstraint(
            "budget_min IS NULL OR budget_max IS NULL OR budget_max >= budget_min",
            name="budget",
        ),
    )

    number: Mapped[str] = mapped_column(String(20), unique=True)
    kind: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10), server_default="draft", index=True)
    # The position filled: chosen for "existing", created on approval for "new".
    position_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("positions.id"))
    # A new position's details, until it's created.
    new_title: Mapped[str | None] = mapped_column(String(120))
    new_grade_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("grades.id"))
    new_branch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("branches.id"))
    new_parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("positions.id"))
    # The position's department (or the standalone requisition's, which is optional).
    department_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("departments.id"))
    branch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("branches.id"))
    title: Mapped[str] = mapped_column(String(120))  # for lists, e.g. "General applications"
    openings: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    hiring_manager_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("employees.id"))
    reason: Mapped[str] = mapped_column(Text, server_default="")
    target_start: Mapped[date | None]
    # HR only.
    budget_min: Mapped[Decimal | None] = mapped_column(Money)
    budget_max: Mapped[Decimal | None] = mapped_column(Money)
    raised_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    submitted_at: Mapped[datetime | None]
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None]
    decision_note: Mapped[str | None] = mapped_column(Text)


class Job(IdMixin, Base):
    """A job listing, from an approved requisition or standalone. Published jobs appear on
    the careers page (17b) unless they're internal only."""

    __tablename__ = "recruitment_jobs"
    __table_args__ = (
        CheckConstraint(_in("status", JOB_STATUSES), name="status"),
        CheckConstraint(_in("work_pattern", WORK_PATTERNS), name="work_pattern"),
        CheckConstraint("openings BETWEEN 1 AND 100", name="openings"),
        CheckConstraint(
            "salary_min IS NULL OR salary_max IS NULL OR salary_max >= salary_min",
            name="salary",
        ),
    )

    requisition_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("recruitment_requisitions.id"), unique=True
    )
    position_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("positions.id"))
    title: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(140), unique=True)
    status: Mapped[str] = mapped_column(String(10), server_default="draft", index=True)
    department_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("departments.id"))
    branch_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("branches.id"))
    employment_type: Mapped[str] = mapped_column(String(40))
    work_pattern: Mapped[str] = mapped_column(String(8), server_default="on_site")
    openings: Mapped[int] = mapped_column(SmallInteger, server_default="1")
    closing_date: Mapped[date | None]
    description: Mapped[str] = mapped_column(Text, server_default="")
    salary_min: Mapped[Decimal | None] = mapped_column(Money)
    salary_max: Mapped[Decimal | None] = mapped_column(Money)
    show_salary: Mapped[bool] = mapped_column(Boolean, server_default=false())
    internal_only: Mapped[bool] = mapped_column(Boolean, server_default=false())
    talent_pool: Mapped[bool] = mapped_column(Boolean, server_default=false())
    hiring_manager_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("employees.id"))
    criteria: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    created_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    published_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]


class JobQuestion(IdMixin, Base):
    """A screening question on a job. A knock-out answer rejects the application (17b)."""

    __tablename__ = "recruitment_job_questions"
    __table_args__ = (CheckConstraint(_in("kind", QUESTION_KINDS), name="kind"),)

    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recruitment_jobs.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(SmallInteger)
    text: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(8))
    choices: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    required: Mapped[bool] = mapped_column(Boolean, server_default=true())
    hr_only: Mapped[bool] = mapped_column(Boolean, server_default=false())
    # yes_no: {"answer": "no"}; choice: {"answers": [...]}; number: {"below": "2"}.
    knockout: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


APPLICATION_STATUSES = ("active", "rejected", "withdrawn", "hired")
SOURCES = ("careers", "internal")


class Application(IdMixin, Base):
    """Someone applying for a job (17b): from the careers page, or an employee (17f). The
    stage is a key from the settings (`applied` first); the status says whether it's
    still in the running."""

    __tablename__ = "recruitment_applications"
    __table_args__ = (
        CheckConstraint(_in("status", APPLICATION_STATUSES), name="status"),
        CheckConstraint(_in("source", SOURCES), name="source"),
    )

    number: Mapped[str] = mapped_column(String(20), unique=True)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("recruitment_jobs.id"), index=True)
    first_name: Mapped[str] = mapped_column(String(80))
    last_name: Mapped[str] = mapped_column(String(80))
    email: Mapped[str] = mapped_column(String(254), index=True)  # lower case
    phone: Mapped[str] = mapped_column(String(30))
    location: Mapped[str] = mapped_column(String(120), server_default="")
    cover_letter: Mapped[str | None] = mapped_column(Text)
    cv_file_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("files.id"))
    cover_file_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("files.id"))
    stage: Mapped[str] = mapped_column(String(40), server_default="applied")
    status: Mapped[str] = mapped_column(String(10), server_default="active", index=True)
    rejection_reason: Mapped[str | None] = mapped_column(String(60))
    rejected_at: Mapped[datetime | None]
    source: Mapped[str] = mapped_column(String(8), server_default="careers")
    employee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("employees.id"))
    # Consent to the privacy notice: the version they saw, and when.
    consent_version: Mapped[int] = mapped_column(Integer)
    consent_at: Mapped[datetime]
    talent_pool: Mapped[bool] = mapped_column(Boolean, server_default=false())
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # First opened by HR or the hiring manager: until then it's marked new (17c).
    viewed_at: Mapped[datetime | None]
    withdrawn_note: Mapped[str | None] = mapped_column(Text)


class ApplicationAnswer(IdMixin, Base):
    """An answer to a screening question, with the question's text as it was asked."""

    __tablename__ = "recruitment_answers"

    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recruitment_applications.id", ondelete="CASCADE"), index=True
    )
    question_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("recruitment_job_questions.id", ondelete="SET NULL")
    )
    question: Mapped[str] = mapped_column(String(300))
    hr_only: Mapped[bool] = mapped_column(Boolean, server_default=false())
    value: Mapped[str] = mapped_column(Text, server_default="")


class ApplicationAttempt(IdMixin, Base):
    """One post of the careers form from an address (a salted hash of it), for the hourly
    limit. Pruned after a day."""

    __tablename__ = "recruitment_attempts"

    address_hash: Mapped[str] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)


REJECTION_EMAIL_STATUSES = ("waiting", "held", "sent", "cancelled")


class StageChange(IdMixin, Base):
    """One move of an application: its stage and status before and after, who moved it
    (None for the careers page or the candidate) and why (17c)."""

    __tablename__ = "recruitment_stage_changes"

    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recruitment_applications.id", ondelete="CASCADE"), index=True
    )
    from_stage: Mapped[str | None] = mapped_column(String(40))
    from_status: Mapped[str | None] = mapped_column(String(10))
    to_stage: Mapped[str] = mapped_column(String(40))
    to_status: Mapped[str] = mapped_column(String(10))
    reason: Mapped[str | None] = mapped_column(String(200))
    moved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    moved_at: Mapped[datetime] = mapped_column(server_default=func.now())


class CandidateNote(IdMixin, Base):
    """A note on an application, seen by HR and the hiring manager (17c)."""

    __tablename__ = "recruitment_notes"

    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recruitment_applications.id", ondelete="CASCADE"), index=True
    )
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RejectionEmail(IdMixin, Base):
    """The rejection email waiting to go (17c): sent after the delay unless HR holds it;
    HR can change its text. Cancelled when the candidate is moved back."""

    __tablename__ = "recruitment_rejection_emails"
    __table_args__ = (CheckConstraint(_in("status", REJECTION_EMAIL_STATUSES), name="status"),)

    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recruitment_applications.id", ondelete="CASCADE"), unique=True
    )
    send_at: Mapped[datetime] = mapped_column(index=True)
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), server_default="waiting")
    edited_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    sent_at: Mapped[datetime | None]


INTERVIEW_MODES = ("in_person", "video", "phone")
INTERVIEW_STATUSES = ("booked", "cancelled")
RECOMMENDATIONS = ("strong_no", "no", "yes", "strong_yes")


class Interview(IdMixin, Base):
    """An interview booked for an application (17d): when, how, where, and the panel.
    `sequence` counts updates, for the calendar files. The candidate can say they can't
    make it through their private link."""

    __tablename__ = "recruitment_interviews"
    __table_args__ = (
        CheckConstraint(_in("mode", INTERVIEW_MODES), name="mode"),
        CheckConstraint(_in("status", INTERVIEW_STATUSES), name="status"),
        CheckConstraint("minutes BETWEEN 10 AND 480", name="minutes"),
    )

    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recruitment_applications.id", ondelete="CASCADE"), index=True
    )
    starts_at: Mapped[datetime] = mapped_column(index=True)
    minutes: Mapped[int] = mapped_column(SmallInteger)
    mode: Mapped[str] = mapped_column(String(10))
    place: Mapped[str] = mapped_column(String(200), server_default="")
    video_link: Mapped[str] = mapped_column(String(500), server_default="")
    message: Mapped[str] = mapped_column(Text, server_default="")
    status: Mapped[str] = mapped_column(String(10), server_default="booked")
    sequence: Mapped[int] = mapped_column(Integer, server_default="0")
    booked_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    cancelled_at: Mapped[datetime | None]
    cant_make_it_at: Mapped[datetime | None]
    cant_make_it_note: Mapped[str | None] = mapped_column(Text)
    reminded_at: Mapped[datetime | None]


class InterviewPanelist(IdMixin, Base):
    """An employee on an interview's panel."""

    __tablename__ = "recruitment_interview_panel"
    __table_args__ = (UniqueConstraint("interview_id", "employee_id"),)

    interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recruitment_interviews.id", ondelete="CASCADE"), index=True
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("employees.id"), index=True)


class Scorecard(IdMixin, Base):
    """A panel member's scorecard: each criterion rated 1 to 5 with a comment, a
    recommendation and notes. Changeable while the candidate is at the Interview stage."""

    __tablename__ = "recruitment_scorecards"
    __table_args__ = (
        UniqueConstraint("interview_id", "employee_id"),
        CheckConstraint(_in("recommendation", RECOMMENDATIONS), name="recommendation"),
    )

    interview_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recruitment_interviews.id", ondelete="CASCADE"), index=True
    )
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("employees.id"))
    # [{"criterion": "Skills", "score": 4, "comment": "…"}]
    ratings: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    recommendation: Mapped[str] = mapped_column(String(10))
    notes: Mapped[str] = mapped_column(Text, server_default="")
    # The application's stage when it was first submitted: it locks once that changes.
    stage: Mapped[str] = mapped_column(String(40))
    submitted_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())


OFFER_STATUSES = ("draft", "waiting", "returned", "sent", "accepted", "declined", "expired")


class Offer(IdMixin, Base):
    """A job offer (17e): drafted by HR, approved by an HR Manager (never the drafter),
    then sent with a private link the candidate answers before it expires. The letter is
    fixed when it's approved. Accepting makes the hire."""

    __tablename__ = "recruitment_offers"
    __table_args__ = (
        CheckConstraint(_in("status", OFFER_STATUSES), name="status"),
        CheckConstraint("salary >= 0", name="salary"),
        CheckConstraint("probation_months BETWEEN 0 AND 24", name="probation"),
        CheckConstraint("expiry_days BETWEEN 1 AND 90", name="expiry"),
    )

    number: Mapped[str] = mapped_column(String(20), unique=True)
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recruitment_applications.id", ondelete="CASCADE"), index=True
    )
    position_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("positions.id"))
    start_date: Mapped[date]
    salary: Mapped[Decimal] = mapped_column(Money)  # gross, a month
    probation_months: Mapped[int] = mapped_column(SmallInteger)
    work_email: Mapped[str] = mapped_column(String(254))
    expiry_days: Mapped[int] = mapped_column(SmallInteger)
    terms: Mapped[str] = mapped_column(Text, server_default="")
    letter: Mapped[str] = mapped_column(Text, server_default="")  # fixed on approval
    status: Mapped[str] = mapped_column(String(10), server_default="draft", index=True)
    drafted_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    submitted_at: Mapped[datetime | None]
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None]
    decision_note: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None]
    expires_at: Mapped[datetime | None]
    answered_at: Mapped[datetime | None]
    answer_note: Mapped[str | None] = mapped_column(Text)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("employees.id"))
    hire_problems: Mapped[list[str]] = mapped_column(JSONB, server_default="[]")
    invited_at: Mapped[datetime | None]


class ApplicationCount(IdMixin, Base):
    """What's left of an application once it's deleted (17f), after the keeping period or
    on request: no person, only what the report counts."""

    __tablename__ = "recruitment_application_counts"
    __table_args__ = (
        CheckConstraint(_in("status", APPLICATION_STATUSES), name="status"),
        CheckConstraint(_in("source", SOURCES), name="source"),
        CheckConstraint(_in("why", ("kept", "request")), name="why"),
    )

    job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recruitment_jobs.id", ondelete="CASCADE"), index=True
    )
    source: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(10))  # where it ended
    applied_at: Mapped[datetime]
    interviewed: Mapped[bool] = mapped_column(Boolean, server_default=false())
    offered: Mapped[bool] = mapped_column(Boolean, server_default=false())
    hired_at: Mapped[datetime | None]  # when they accepted
    why: Mapped[str] = mapped_column(String(8))
    erased_at: Mapped[datetime] = mapped_column(server_default=func.now())
