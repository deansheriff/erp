"""What other modules may use from recruitment (ADR 0040): requisitions waiting for this
person's decision, one requisition, and deciding it, for the inbox's approvals."""

from sqlalchemy.orm import Session

from app.modules.recruitment.common import KIND_LABELS, user_names
from app.modules.recruitment.models import JobRequisition
from app.modules.recruitment.requisitions import View as RequisitionView
from app.modules.recruitment.requisitions import decide as decide_requisition
from app.modules.recruitment.requisitions import get as get_requisition
from app.modules.recruitment.requisitions import waiting as requisitions_waiting


def raised_by_name(db: Session, requisition: JobRequisition) -> str:
    return user_names(db, {requisition.raised_by}).get(requisition.raised_by, "Someone")


__all__ = [
    "KIND_LABELS",
    "RequisitionView",
    "decide_requisition",
    "get_requisition",
    "raised_by_name",
    "requisitions_waiting",
]
