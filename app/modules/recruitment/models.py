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
