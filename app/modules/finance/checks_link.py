"""What the checks look at in finance (ADR 0043): bills that look like copies of another,
suppliers whose bank details changed (from the audit log) with the payments near the
change, and journals posted by hand at odd hours. Facts only: the checks module decides
what is a warning and who sees it. No permission is checked here; nothing is shown."""

import re
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.queries import by_action
from app.core.config import get_settings
from app.modules.finance.models import Bill, Journal, JournalLine, Supplier, SupplierPayment

SUPPLIER_SAVED = "finance.supplier.save"
ZERO = Decimal("0.00")


# ------------------------------------------------------------------ bills


@dataclass(frozen=True, slots=True)
class BillFact:
    id: uuid.UUID
    number: str | None  # None until it's approved
    supplier_id: uuid.UUID
    supplier: str
    reference: str | None
    bill_date: object
    total: Decimal
    created_by: uuid.UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class BillCopy:
    bill: BillFact
    earlier: list[tuple[BillFact, bool]]  # (bill, whether the invoice number matches)


def _plain(reference: str | None) -> str:
    """An invoice number without case, spaces or punctuation: "INV-0012 " is "inv0012"."""
    return re.sub(r"[^a-z0-9]", "", (reference or "").casefold())


def bill_copies(db: Session, since: datetime, days: int) -> list[BillCopy]:
    """Bills recorded since then that look like an earlier one from the same supplier: the
    same total dated within `days`, or the same invoice number written differently. A bill
    cancelled in full by debit notes doesn't count."""
    recent = list(db.scalars(select(Bill).where(Bill.kind == "bill", Bill.created_at >= since)))
    if not recent:
        return []
    suppliers = {b.supplier_id for b in recent}
    every = list(
        db.scalars(select(Bill).where(Bill.kind == "bill", Bill.supplier_id.in_(suppliers)))
    )
    debited = dict(
        db.execute(
            select(Bill.bill_id, func.sum(Bill.total))
            .where(
                Bill.kind == "debit_note",
                Bill.status == "posted",
                Bill.bill_id.in_([b.id for b in every]),
            )
            .group_by(Bill.bill_id)
        ).all()
    )
    live = [b for b in every if not (b.total > 0 and debited.get(b.id, ZERO) >= b.total)]
    names = dict(
        db.execute(select(Supplier.id, Supplier.name).where(Supplier.id.in_(suppliers))).all()
    )

    def fact(b: Bill) -> BillFact:
        return BillFact(
            b.id,
            b.number,
            b.supplier_id,
            names[b.supplier_id],
            b.supplier_reference,
            b.bill_date,
            b.total,
            b.created_by,
            b.created_at,
        )

    by_supplier: dict[uuid.UUID, list[Bill]] = defaultdict(list)
    for b in sorted(live, key=lambda b: (b.created_at, b.id)):
        by_supplier[b.supplier_id].append(b)
    out = []
    for bills in by_supplier.values():
        for index, b in enumerate(bills):
            if b.created_at < since:
                continue
            found = []
            for other in bills[:index]:
                same_number = bool(_plain(b.supplier_reference)) and _plain(
                    b.supplier_reference
                ) == _plain(other.supplier_reference)
                same_total = (
                    b.total > 0
                    and b.total == other.total
                    and abs((b.bill_date - other.bill_date).days) <= days
                )
                if same_number or same_total:
                    found.append((fact(other), same_number))
            if found:
                out.append(BillCopy(fact(b), found))
    return out


# ------------------------------------------------------------------ suppliers' bank details


@dataclass(frozen=True, slots=True)
class PaymentFact:
    id: uuid.UUID
    number: str | None
    status: str
    cash: Decimal
    created_by: uuid.UUID | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class BankChange:
    id: uuid.UUID  # the audit entry
    supplier_id: uuid.UUID
    supplier: str
    at: datetime
    changed_by_id: uuid.UUID | None
    changed_by: str
    before: str  # "Zenith Bank, account ending 9023"
    now: str
    now_ending: str
    payments: list[PaymentFact]  # near the change, oldest first


@dataclass(slots=True)
class _Details:
    number: str | None = None
    code: str | None = None
    bank: str | None = None

    def differs(self, other: "_Details") -> bool:
        return self.number != other.number or (
            bool(self.code) and bool(other.code) and self.code != other.code
        )

    @property
    def shown(self) -> str:
        bank = self.bank or (f"Bank code {self.code}" if self.code else "Bank")
        return f"{bank}, account ending {(self.number or '')[-4:]}"


_KEYS = {"account_number": "number", "bank_code": "code", "bank_name": "bank"}


def bank_changes(db: Session, since: datetime, days: int) -> list[BankChange]:
    """Changes since then to bank details a supplier already had. Adding the first ones
    isn't a change, but removing them and adding others is. Each comes with the payments
    prepared within `days` after it, or still waiting for approval when it was made."""
    changed = {
        e.entity_id
        for e in by_action(db, SUPPLIER_SAVED, since=since)
        if {"account_number", "bank_code"} & set(e.changes or {})
    }
    if not changed:
        return []
    ids = {uuid.UUID(i) for i in changed if i}
    names = dict(db.execute(select(Supplier.id, Supplier.name).where(Supplier.id.in_(ids))).all())
    state: dict[uuid.UUID, _Details] = defaultdict(_Details)
    last: dict[uuid.UUID, _Details] = {}
    out = []
    for event in by_action(db, SUPPLIER_SAVED, entity_ids=[str(i) for i in ids]):
        supplier_id = uuid.UUID(event.entity_id or "")
        changes = {k: v for k, v in (event.changes or {}).items() if k in _KEYS}
        if supplier_id not in names or not changes:
            continue
        before = state[supplier_id]
        after = _Details(before.number, before.code, before.bank)
        for key, value in changes.items():
            setattr(before, _KEYS[key], value.get("from"))
            setattr(after, _KEYS[key], value.get("to"))
        if before.number:
            last[supplier_id] = before
        state[supplier_id] = after
        known = last.get(supplier_id)
        if not after.number:
            continue
        if known is not None and after.differs(known) and event.occurred_at >= since:
            out.append(
                BankChange(
                    event.id,
                    supplier_id,
                    names[supplier_id],
                    event.occurred_at,
                    event.actor_id,
                    (event.actor_label or "The system").split(" <")[0],  # the name, not the email
                    known.shown,
                    after.shown,
                    after.number[-4:],
                    _payments_near(db, supplier_id, event.occurred_at, days),
                )
            )
        last[supplier_id] = after
    return out


def _payments_near(
    db: Session, supplier_id: uuid.UUID, at: datetime, days: int
) -> list[PaymentFact]:
    rows = db.scalars(
        select(SupplierPayment)
        .where(
            SupplierPayment.supplier_id == supplier_id,
            SupplierPayment.status != "reversed",
            SupplierPayment.created_at <= at + timedelta(days=days),
            (SupplierPayment.created_at >= at)
            | SupplierPayment.approved_at.is_(None)
            | (SupplierPayment.approved_at > at),
        )
        .order_by(SupplierPayment.created_at, SupplierPayment.id)
    )
    return [PaymentFact(p.id, p.number, p.status, p.cash, p.created_by, p.created_at) for p in rows]


# ------------------------------------------------------------------ journals


@dataclass(frozen=True, slots=True)
class JournalFact:
    id: uuid.UUID
    number: str
    memo: str
    total: Decimal
    created_by: uuid.UUID | None
    posted_by: uuid.UUID | None
    posted_at: datetime


def odd_hour_journals(db: Session, since: datetime, start: time, end: time) -> list[JournalFact]:
    """Manual journals posted since then between `start` and `end` on the organisation's
    clock (`end` itself isn't included). The times may run past midnight."""
    zone = ZoneInfo(get_settings().timezone)
    rows = list(
        db.scalars(
            select(Journal).where(
                Journal.source == "manual",
                Journal.status == "posted",
                Journal.reverses_id.is_(None),
                Journal.posted_at >= since,
            )
        )
    )
    odd = []
    for j in rows:
        assert j.posted_at is not None  # noqa: S101  (the query asked for it)
        clock_time = j.posted_at.astimezone(zone).time()
        inside = (
            start <= clock_time < end if start < end else clock_time >= start or clock_time < end
        )
        if inside:
            odd.append(j)
    totals = dict(
        db.execute(
            select(JournalLine.journal_id, func.sum(JournalLine.debit))
            .where(JournalLine.journal_id.in_([j.id for j in odd]))
            .group_by(JournalLine.journal_id)
        ).all()
    )
    return [
        JournalFact(
            j.id,
            j.number or "",
            j.memo,
            totals.get(j.id, ZERO),
            j.created_by,
            j.posted_by,
            j.posted_at,
        )
        for j in odd
        if j.posted_at is not None
    ]
