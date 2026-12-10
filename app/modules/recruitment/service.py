"""What other modules may use from recruitment (ADR 0040): requisitions and offers waiting
for this person's decision, one of them, and deciding it, for the inbox's approvals."""

import uuid

from sqlalchemy.orm import Session

from app.identity.schemas import Actor
from app.modules.recruitment.common import KIND_LABELS, user_names
from app.modules.recruitment.jobs import JobInput, list_jobs
from app.modules.recruitment.jobs import Row as JobRow
from app.modules.recruitment.jobs import save as save_job
from app.modules.recruitment.models import JobRequisition, Offer
from app.modules.recruitment.offers import View as OfferView
from app.modules.recruitment.offers import decide as decide_offer
from app.modules.recruitment.offers import get as get_offer
from app.modules.recruitment.offers import waiting as offers_waiting
from app.modules.recruitment.requisitions import RequisitionInput
from app.modules.recruitment.requisitions import View as RequisitionView
from app.modules.recruitment.requisitions import decide as decide_requisition
from app.modules.recruitment.requisitions import get as get_requisition
from app.modules.recruitment.requisitions import save as save_requisition
from app.modules.recruitment.requisitions import waiting as requisitions_waiting


def raised_by_name(db: Session, requisition: JobRequisition) -> str:
    return user_names(db, {requisition.raised_by}).get(requisition.raised_by, "Someone")


def job_rows(db: Session, actor: Actor) -> list[JobRow]:
    """Published jobs with their applicant counts (ADR 0041: an agent's lookup). Checks
    `recruitment.job.manage`."""
    return list_jobs(db, actor, tab="published")


def raise_requisition(db: Session, actor: Actor, data: RequisitionInput) -> uuid.UUID:
    """A requisition an agent drafted and the person confirmed (ADR 0041): raised as them
    and sent for approval."""
    return save_requisition(db, actor, None, data, submit=True)


def save_job_draft(db: Session, actor: Actor, data: JobInput) -> uuid.UUID:
    """A job post an agent drafted and the person confirmed: saved as a draft job for HR
    to finish and publish."""
    return save_job(db, actor, None, data)


def offer_candidate(db: Session, offer: Offer) -> tuple[str, str]:
    """The candidate's name and the job title, for an offer's inbox line."""
    from app.modules.recruitment.models import Application, Job  # noqa: PLC0415

    row = db.get(Application, offer.application_id)
    job = db.get(Job, row.job_id) if row else None
    name = f"{row.first_name} {row.last_name}" if row else "A candidate"
    return name, job.title if job else ""


__all__ = [
    "KIND_LABELS",
    "JobInput",
    "JobRow",
    "OfferView",
    "RequisitionInput",
    "RequisitionView",
    "decide_offer",
    "decide_requisition",
    "get_offer",
    "get_requisition",
    "job_rows",
    "offer_candidate",
    "offers_waiting",
    "raise_requisition",
    "raised_by_name",
    "requisitions_waiting",
    "save_job_draft",
]
