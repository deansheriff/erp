"""File purposes for recruitment (ADR 0040): an applicant's CV and cover letter, on their
application. The careers page attaches them as its service account (which holds only
`recruitment.application.submit`), and an employee applying attaches their own (Self
scope); HR and the job's hiring manager open them (`recruitment.applicant.read`, the
hiring manager at Self scope)."""

import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authz.engine import Resource
from app.files.purposes import MB, FilePurpose
from app.modules.hr import service as people
from app.modules.recruitment.models import Application, Interview, InterviewPanelist, Job

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOC = "application/msword"
DOCUMENTS = frozenset({"application/pdf", DOCX, DOC})
# The reader's ceiling; the careers settings set the real limit (10 MB, to confirm).
MAX_BYTES = 25 * MB


def _application(db: Session, entity_id: str) -> Resource | None:
    try:
        key = uuid.UUID(entity_id)
    except ValueError:
        return None
    row = db.get(Application, key)
    if row is None:
        return None
    job = db.get(Job, row.job_id)
    # An employee applying (17f) owns their own application's files at Self scope.
    applicant = (
        people.accounts_of(db, {row.employee_id}).get(row.employee_id) if row.employee_id else None
    )
    return Resource(
        owner_user_id=applicant, owner_employee_id=job.hiring_manager_id if job else None
    )


def _purpose(key: str, label: str) -> FilePurpose:
    return FilePurpose(
        key=key,
        label=label,
        entity_type="application",
        allowed_types=DOCUMENTS,
        max_bytes=MAX_BYTES,
        attach_permission="recruitment.application.submit",
        view_permission="recruitment.applicant.read",
        retention=timedelta(days=30),
        inline=False,
        classification="personal",
        resolve=_application,
    )


RECRUITMENT_CV = _purpose("recruitment_cv", "CV")
RECRUITMENT_COVER = _purpose("recruitment_cover", "Cover letter")


def _interview(db: Session, entity_id: str) -> Resource | None:
    try:
        key = uuid.UUID(entity_id)
    except ValueError:
        return None
    interview = db.get(Interview, key)
    row = db.get(Application, interview.application_id) if interview else None
    job = db.get(Job, row.job_id) if row else None
    return Resource(owner_employee_id=job.hiring_manager_id) if job else None


def _on_panel(db: Session, user_id: uuid.UUID, entity_id: str) -> bool:
    """Only the interview's panel opens documents through the interview."""
    try:
        key = uuid.UUID(entity_id)
    except ValueError:
        return False
    me = people.employee_of_user(db, user_id)
    return (
        me is not None
        and db.scalar(
            select(InterviewPanelist.id).where(
                InterviewPanelist.interview_id == key, InterviewPanelist.employee_id == me
            )
        )
        is not None
    )


# The CV and cover letter linked to an interview (17d), so its panel can open them.
# Linking needs the interview permission; opening needs a seat on the panel.
RECRUITMENT_INTERVIEW_DOC = FilePurpose(
    key="recruitment_interview_doc",
    label="Interview document",
    entity_type="interview",
    allowed_types=DOCUMENTS,
    max_bytes=MAX_BYTES,
    attach_permission="recruitment.interview.manage",
    view_permission=None,
    retention=timedelta(days=30),
    inline=False,
    classification="personal",
    resolve=_interview,
    allow=_on_panel,
)

PURPOSES = (RECRUITMENT_CV, RECRUITMENT_COVER, RECRUITMENT_INTERVIEW_DOC)
