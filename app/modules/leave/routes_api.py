"""Leave for the phone app (Phase 14e, ADR 0036): my balances and requests, checking how
many days a request uses, requesting, cancelling, and a sick note from the camera. The
leave services do the work, as on the web."""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.authz.declarations import requires, requires_login
from app.core import clock
from app.core.db import get_db
from app.core.errors import NotFound, ValidationFailed
from app.files import service as files
from app.files.web import ReceivedUpload, upload_body
from app.identity.schemas import Actor
from app.modules.hr import service as people
from app.modules.leave import balances, days, service
from app.modules.leave.files import LEAVE_CERTIFICATE
from app.modules.leave.models import LeaveType
from app.modules.leave.schemas import RequestView
from app.org import service as org
from app.web.access import require_actor

api = APIRouter(prefix="/api/v1/leave", tags=["leave"])

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
CertificateUpload = Annotated[ReceivedUpload, Depends(upload_body(LEAVE_CERTIFICATE.max_bytes))]


def _me(db: Session, actor: Actor) -> uuid.UUID:
    employee_id = people.employee_of_user(db, actor.user_id)
    if employee_id is None:
        raise NotFound()
    return employee_id


def _number(value: Any) -> str:
    return f"{value.normalize():f}" if value is not None else "0"


def request_json(r: RequestView) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "type": r.type_name,
        "type_id": str(r.leave_type_id),
        "start": r.start_date.isoformat(),
        "end": r.end_date.isoformat(),
        "start_half": r.start_half,
        "end_half": r.end_half,
        "days": _number(r.days),
        "reason": r.reason,
        "status": r.status,
        "step": r.step,
        "manager": r.manager_name,
        "certificate_needed": r.certificate_needed,
        "waiting_for_certificate": r.waiting_for_certificate,
        "created_at": r.created_at.isoformat(),
        "decisions": [
            {
                "step": d.step,
                "decision": d.decision,
                "by": d.by,
                "at": d.at.isoformat(),
                "note": d.note,
            }
            for d in r.decisions
        ],
        "can_cancel": r.can_cancel,
    }


@api.get("")
@requires("leave.request.read")
def my_leave(db: Db, actor: CurrentActor) -> dict[str, Any]:
    """What the Leave screen shows: this year's balances, the types I can request, and my
    requests (upcoming first, then the rest)."""
    employee_id = _me(db, actor)
    today = clock.today()
    mine = service.my_requests(db, actor, employee_id)
    upcoming = [r for r in mine if r.end_date >= today and r.status in {"pending", "approved"}]
    manager = org.manager_of(db, employee_id, today)
    return {
        "year": today.year,
        "balances": [
            {
                "type_id": str(b.leave_type_id),
                "type": b.type_name,
                "has_balance": b.has_balance,
                "entitlement": _number(b.entitlement),
                "carried_over": _number(b.carried_over),
                "adjustments": _number(b.adjustments),
                "taken": _number(b.taken),
                "pending": _number(b.pending),
                "available": _number(b.available),
            }
            for b in balances.balances(db, [employee_id], today.year)[employee_id]
        ],
        "types": [
            {
                "id": str(t.id),
                "name": t.name,
                "paid": t.paid,
                "counting": t.counting,
                "has_balance": t.has_balance,
                "certificate_after_days": _number(t.certificate_after_days)
                if t.certificate_after_days is not None
                else None,
            }
            for t in service.active_types(db)
        ],
        "manager": people.names(db, {manager}).get(manager) if manager else None,
        "upcoming": [request_json(r) for r in upcoming],
        "history": [request_json(r) for r in mine if r not in upcoming],
    }


class Dates(BaseModel):
    leave_type_id: uuid.UUID
    start: date
    end: date
    start_half: bool = False
    end_half: bool = False


class NewRequest(Dates):
    reason: str = Field(default="", max_length=2000)


@api.post("/preview")
@requires("leave.request.create")
def preview(db: Db, actor: CurrentActor, body: Dates) -> dict[str, Any]:
    """How many days a request would use, what's left, and the holidays it skips."""
    employee_id = _me(db, actor)
    leave_type = db.get(LeaveType, body.leave_type_id)
    if leave_type is None or not leave_type.is_active:
        raise ValidationFailed(field_errors={"leave_type_id": "Choose a type of leave."})
    if body.end < body.start:
        raise ValidationFailed(field_errors={"end": "The last day is before the first."})
    used, balance = service.preview(
        db,
        employee_id,
        leave_type,
        body.start,
        body.end,
        start_half=body.start_half,
        end_half=body.end_half,
    )
    return {
        "days": _number(used),
        "has_balance": balance.has_balance,
        "available": _number(balance.available),
        "after": _number(balance.available - used),
        "holidays": [
            {"date": d.isoformat(), "name": n}
            for d, n in sorted(days.holidays_between(db, body.start, body.end).items())
        ],
        "certificate_needed": service.needs_certificate(leave_type, used),
    }


@api.post("")
@requires("leave.request.create")
def request_leave(db: Db, actor: CurrentActor, body: NewRequest) -> dict[str, Any]:
    request_id = service.request_leave(
        db,
        actor,
        _me(db, actor),
        leave_type_id=body.leave_type_id,
        start=body.start,
        end=body.end,
        start_half=body.start_half,
        end_half=body.end_half,
        reason=body.reason,
    )
    return request_json(service.get_request(db, actor, request_id))


@api.post("/{request_id}/cancel")
@requires_login
def cancel(db: Db, actor: CurrentActor, request_id: uuid.UUID) -> dict[str, str]:
    service.cancel(db, actor, request_id)
    return {"status": "cancelled"}


@api.post("/{request_id}/certificate")
@requires("leave.request.create")
def certificate(
    db: Db, actor: CurrentActor, request_id: uuid.UUID, upload: CertificateUpload
) -> dict[str, str]:
    """Multipart with one `file`: the sick note, usually a photo."""
    if upload.errors:
        raise ValidationFailed(field_errors=upload.errors)
    service.attach_certificate(
        db,
        actor,
        request_id,
        filename=upload.filename,
        declared_mime=upload.content_type,
        data=upload.data,
    )
    files.request_scan()
    return {"status": "uploaded"}
