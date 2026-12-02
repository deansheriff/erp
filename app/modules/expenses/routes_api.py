"""Expenses for the phone app (Phase 14e, ADR 0036): my claims and advances, the
categories, and a claim made in one step from a receipt photo. The expense services do the
work, as on the web."""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.authz.declarations import requires, requires_login
from app.core.db import get_db
from app.core.errors import NotFound, ValidationFailed
from app.files import service as files
from app.files.web import ReceivedUpload, upload_body
from app.identity.schemas import Actor
from app.modules.expenses import service, settings
from app.modules.expenses.files import EXPENSE_RECEIPT
from app.modules.expenses.schemas import DocumentView
from app.modules.hr import service as people
from app.web.access import require_actor

api = APIRouter(prefix="/api/v1/expenses", tags=["expenses"])

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
ReceiptUpload = Annotated[ReceivedUpload, Depends(upload_body(EXPENSE_RECEIPT.max_bytes))]


def _money(value: Any) -> str | None:
    return f"{value:.2f}" if value is not None else None


def document_json(d: DocumentView, *, full: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": str(d.id),
        "number": d.number,
        "kind": d.kind,
        "title": d.title,
        "total": _money(d.total),
        "status": d.status,
        "current_step": d.current_step,
        "created_at": d.created_at.isoformat(),
        "submitted_at": d.submitted_at.isoformat() if d.submitted_at else None,
        "paid_at": d.paid_at.isoformat() if d.paid_at else None,
        "paid_amount": _money(d.paid_amount),
        "outstanding": _money(d.outstanding),
        "can_cancel": d.can_cancel,
    }
    if full:
        out["person"] = d.employee_name
        out["flags"] = d.flags
        out["lines"] = [
            {
                "id": str(line.id),
                "date": line.day.isoformat(),
                "category": line.category,
                "description": line.description,
                "amount": _money(line.amount),
                "original_amount": _money(line.original_amount),
                "receipt_url": f"/files/{line.receipt_file_id}" if line.receipt_file_id else None,
                "receipt_name": line.receipt_name,
                "no_receipt_reason": line.no_receipt_reason,
            }
            for line in d.lines
        ]
        out["steps"] = [
            {
                "kind": s.kind,
                "approver": s.approver,
                "status": s.status,
                "decided_by": s.decided_by,
                "decided_at": s.decided_at.isoformat() if s.decided_at else None,
                "note": s.note,
            }
            for s in d.steps
        ]
    return out


@api.get("")
@requires("expenses.claim.read")
def mine(db: Db, actor: CurrentActor) -> dict[str, Any]:
    employee_id = people.employee_of_user(db, actor.user_id)
    if employee_id is None:
        raise NotFound()
    return {"documents": [document_json(d) for d in service.mine(db, actor, employee_id)]}


@api.get("/categories")
@requires("expenses.claim.create")
def categories(db: Db, actor: CurrentActor) -> dict[str, Any]:
    """What a claim line can be for, and above what amount it needs a receipt."""
    return {
        "categories": [
            {
                "id": str(c.id),
                "name": c.name,
                "receipt_above": _money(c.receipt_above),
                "claim_limit": _money(c.claim_limit),
            }
            for c in settings.list_categories(db, active_only=True)
        ]
    }


def _uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


def _day(value: str) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


@api.post("/claims")
@requires("expenses.claim.create")
def new_claim(db: Db, actor: CurrentActor, upload: ReceiptUpload) -> dict[str, Any]:
    """Multipart: `date`, `category_id`, `description`, `amount`, an optional `title`, and
    the `receipt` photo (or `no_receipt_reason`). Creates the claim with one line, attaches
    the receipt and sends it for approval, all or nothing."""
    form = upload.fields
    if upload.errors:
        raise ValidationFailed(field_errors={"receipt": next(iter(upload.errors.values()))})
    description = form.get("description", "").strip()
    document_id = service.create(
        db, actor, kind="claim", title=form.get("title", "").strip() or description or "Expense"
    )
    line_id = service.save_line(
        db,
        actor,
        document_id,
        None,
        day=_day(form.get("date", "")),
        category_id=_uuid(form.get("category_id", "")),
        description=description,
        cost_centre_id=None,
        amount=form.get("amount", ""),
        no_receipt_reason=form.get("no_receipt_reason", ""),
    )
    if upload.data:
        service.attach_receipt(
            db,
            actor,
            line_id,
            filename=upload.filename,
            declared_mime=upload.content_type,
            data=upload.data,
        )
    service.submit(db, actor, document_id)
    if upload.data:
        files.request_scan()
    return document_json(service.get(db, actor, document_id), full=True)


@api.get("/{document_id}")
@requires_login
def detail(db: Db, actor: CurrentActor, document_id: uuid.UUID) -> dict[str, Any]:
    return document_json(service.get(db, actor, document_id), full=True)


@api.post("/{document_id}/cancel")
@requires_login
def cancel(db: Db, actor: CurrentActor, document_id: uuid.UUID) -> dict[str, str]:
    service.cancel(db, actor, document_id)
    return {"status": "cancelled"}
