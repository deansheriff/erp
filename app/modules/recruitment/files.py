"""File purposes for recruitment (ADR 0040): an applicant's CV and cover letter, on their
application. The careers page attaches them as its service account (which holds only
`recruitment.application.submit`); HR and the job's hiring manager open them
(`recruitment.applicant.read`, the hiring manager at Self scope)."""

import uuid
from datetime import timedelta

from sqlalchemy.orm import Session

from app.authz.engine import Resource
from app.files.purposes import MB, FilePurpose
from app.modules.recruitment.models import Application, Job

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
    return Resource(owner_employee_id=job.hiring_manager_id if job else None)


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

PURPOSES = (RECRUITMENT_CV, RECRUITMENT_COVER)
