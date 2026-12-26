"""What the cash forecast looks at in payroll (ADR 0043, 20b): each pay group's net pay and
deductions for the months ahead, from its last approved run. Totals only, never a person's
pay; no permission is checked here."""

import calendar
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import clock
from app.modules.payroll.models import COUNTED, PayGroup, PayrollRun, Payslip, PayslipLine

ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class PayDue:
    day: date
    amount: Decimal


def _index(year: int, month: int) -> int:
    return year * 12 + month - 1


def _day(index: int, day: int) -> date:
    year, month = index // 12, index % 12 + 1
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _amounts(db: Session, run_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[Decimal, Decimal]]:
    """By run: (net pay, deductions and the employer's contributions paid to others).
    Loan instalments stay with the organisation, so they aren't money out."""
    kept = dict(
        db.execute(
            select(Payslip.run_id, func.sum(PayslipLine.amount))
            .join(Payslip, Payslip.id == PayslipLine.payslip_id)
            .where(Payslip.run_id.in_(run_ids), PayslipLine.loan_id.is_not(None))
            .group_by(Payslip.run_id)
        ).all()
    )
    rows = db.execute(
        select(
            Payslip.run_id,
            func.sum(Payslip.net),
            func.sum(
                Payslip.paye
                + Payslip.pension_employee
                + Payslip.pension_employer
                + Payslip.nhf
                + Payslip.nhis
                + Payslip.nsitf
                + Payslip.other_deductions
            ),
        )
        .where(Payslip.run_id.in_(run_ids))
        .group_by(Payslip.run_id)
    ).all()
    return {run: (net, max(other - kept.get(run, ZERO), ZERO)) for run, net, other in rows}


def _usual_day(runs: list[PayrollRun]) -> tuple[int, int]:
    """(months after the run's own month, day) its last paid run was paid on; the month's
    last day when none has been."""
    for run in runs:
        if run.paid_at:
            paid = clock.local_date(run.paid_at)
            return _index(paid.year, paid.month) - _index(run.year, run.month), paid.day
    return 0, 31


def expected(db: Session, today: date, until: date, remit_day: int) -> list[PayDue]:
    """Net pay on each group's usual pay day, and deductions on `remit_day` of the month
    after. An approved run that's unpaid after its day is due now. Deductions whose day has
    passed are taken as paid, because payroll doesn't record when they are."""
    groups: dict[uuid.UUID, list[PayrollRun]] = defaultdict(list)
    for run in db.scalars(
        select(PayrollRun)
        .join(PayGroup, PayGroup.id == PayrollRun.pay_group_id)
        .where(PayGroup.is_active, PayrollRun.status.in_(COUNTED))
        .order_by(PayrollRun.year.desc(), PayrollRun.month.desc())
    ):
        groups[run.pay_group_id].append(run)
    amounts = _amounts(db, [r.id for runs in groups.values() for r in runs])
    this_month = _index(today.year, today.month)
    out = []
    for runs in groups.values():
        by_month = {_index(r.year, r.month): r for r in runs}
        newest = max(by_month)
        offset, day = _usual_day(runs)
        for month in range(this_month - 2, _index(until.year, until.month) + 2):
            known = by_month.get(month)
            if known is None and month < newest:
                continue  # a month they weren't paid
            net, others = amounts.get((known or by_month[newest]).id, (ZERO, ZERO))
            pay_day, remit = _day(month + offset, day), _day(month + 1, remit_day)
            if known is None and pay_day < today and month < this_month:
                continue
            if known is None or known.status != "paid":
                out.append(PayDue(max(pay_day, today), net))
            if remit >= today:
                out.append(PayDue(remit, others))
    return [d for d in out if d.amount > 0 and d.day <= until]
