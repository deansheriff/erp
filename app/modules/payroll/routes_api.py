"""Payslips for the phone app (Phase 14e, ADR 0036): my payslips from paid runs, each with
its earnings, deductions and PDF, and my tax certificates by year."""

import uuid
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.authz.declarations import requires
from app.core.db import get_db
from app.core.errors import NotFound
from app.identity.schemas import Actor
from app.modules.payroll import certificates, service
from app.web.access import require_actor

api = APIRouter(prefix="/api/v1/payslips", tags=["payroll"])

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def _summary(s: service.PayslipView) -> dict[str, Any]:
    return {
        "id": str(s.id),
        "period": s.period,
        "paid_at": s.paid_at.isoformat() if s.paid_at else None,
        "gross": _money(s.gross),
        "net": _money(s.net),
        "pdf_url": f"/files/{s.file_id}" if s.file_id else None,
    }


@api.get("")
@requires("payroll.payslip.read")
def my_payslips(db: Db, actor: CurrentActor) -> dict[str, Any]:
    return {
        "payslips": [_summary(s) for s in service.my_payslips(db, actor)],
        "certificate_years": [
            {"year": y, "pdf_url": f"/payslips/certificates/{y}/pdf"}
            for y in certificates.my_years(db, actor)
        ],
    }


@api.get("/{payslip_id}")
@requires("payroll.payslip.read")
def payslip(db: Db, actor: CurrentActor, payslip_id: uuid.UUID) -> dict[str, Any]:
    """One payslip: earnings and deductions as printed on the PDF, and the year so far."""
    slip = next((s for s in service.my_payslips(db, actor) if s.id == payslip_id), None)
    if slip is None:
        raise NotFound()
    lines = sorted(slip.lines, key=lambda line: line.position)
    return {
        **_summary(slip),
        "days_paid": slip.days_paid,
        "days_in_month": slip.days_in_month,
        "earnings": [
            {"name": line.name, "amount": _money(line.amount), "detail": line.detail}
            for line in lines
            if line.kind == "earning"
        ],
        "deductions": [
            {"name": line.name, "amount": _money(line.amount), "detail": line.detail}
            for line in lines
            if line.kind == "deduction"
        ],
        "ytd": {"taxable": _money(slip.ytd_taxable), "paye": _money(slip.ytd_paye)},
    }
