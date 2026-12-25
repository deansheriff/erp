"""What the checks look at in expenses (ADR 0043): round amounts, and the same expense
claimed twice, on claims that have been submitted (not drafts, returned, rejected or
cancelled ones). Facts only: the checks module decides what is a warning."""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.files import service as files
from app.modules.expenses.models import ExpenseCategory, ExpenseDocument, ExpenseLine
from app.modules.hr import service as people

LIVE = ("submitted", "approved", "reimbursed")


@dataclass(frozen=True, slots=True)
class LineFact:
    id: uuid.UUID
    day: date
    amount: Decimal
    category: str
    receipt: str | None  # what's in the receipt file, as its hash


@dataclass(slots=True)
class ClaimFact:
    id: uuid.UUID
    number: str
    employee_id: uuid.UUID
    user_id: uuid.UUID | None
    submitted_at: datetime
    lines: list[LineFact] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class RoundClaim:
    claim: ClaimFact
    lines: list[LineFact]


@dataclass(frozen=True, slots=True)
class Repeat:
    line: LineFact
    other: LineFact
    claim: ClaimFact  # the claim `other` is on: an earlier one, or the same one
    same_receipt: bool


@dataclass(frozen=True, slots=True)
class RepeatedClaim:
    claim: ClaimFact
    repeats: list[Repeat]


def _claims(db: Session, *where: object) -> list[ClaimFact]:
    rows = db.execute(
        select(ExpenseDocument, ExpenseLine, ExpenseCategory.name)
        .join(ExpenseLine, ExpenseLine.document_id == ExpenseDocument.id)
        .join(ExpenseCategory, ExpenseCategory.id == ExpenseLine.category_id)
        .where(
            ExpenseDocument.kind == "claim",
            ExpenseDocument.status.in_(LIVE),
            ExpenseDocument.submitted_at.is_not(None),
            *where,  # type: ignore[arg-type]
        )
        .order_by(ExpenseDocument.submitted_at, ExpenseDocument.id, ExpenseLine.sort_order)
    ).all()
    accounts = people.accounts_of(db, {d.employee_id for d, _, _ in rows})
    hashes = files.hashes_of(db, {line.receipt_file_id for _, line, _ in rows})
    out: dict[uuid.UUID, ClaimFact] = {}
    for doc, line, category in rows:
        assert doc.submitted_at is not None  # noqa: S101  (the query asked for it)
        claim = out.get(doc.id)
        if claim is None:
            claim = out[doc.id] = ClaimFact(
                doc.id,
                doc.number,
                doc.employee_id,
                accounts.get(doc.employee_id),
                doc.submitted_at,
            )
        receipt = hashes.get(line.receipt_file_id) if line.receipt_file_id else None
        claim.lines.append(LineFact(line.id, line.day, line.amount, category, receipt))
    return list(out.values())


def round_claims(db: Session, since: datetime, minimum: Decimal, step: Decimal) -> list[RoundClaim]:
    """Claims submitted since then with a line of at least `minimum` that is an exact
    multiple of `step`."""
    out = []
    for claim in _claims(db, ExpenseDocument.submitted_at >= since):
        lines = [x for x in claim.lines if x.amount >= minimum and x.amount % step == 0]
        if lines:
            out.append(RoundClaim(claim, lines))
    return out


def repeated_claims(db: Session, since: datetime) -> list[RepeatedClaim]:
    """Claims submitted since then with an expense already claimed: a receipt that's also
    on an earlier claim (anyone's), or the same person, amount and day."""
    recent = _claims(db, ExpenseDocument.submitted_at >= since)
    if not recent:
        return []
    mine = _claims(db, ExpenseDocument.employee_id.in_({c.employee_id for c in recent}))
    receipts = {x.receipt for c in recent for x in c.lines if x.receipt}
    holders = files.ids_with_hashes(db, receipts)
    shared = _claims(
        db,
        ExpenseDocument.id.in_(
            select(ExpenseLine.document_id).where(ExpenseLine.receipt_file_id.in_(holders))
        ),
    )
    everyone = {c.id: c for c in (*mine, *shared)}
    by_receipt: dict[str, list[tuple[ClaimFact, LineFact]]] = defaultdict(list)
    by_amount: dict[tuple[uuid.UUID, date, Decimal], list[tuple[ClaimFact, LineFact]]] = (
        defaultdict(list)
    )
    starts = {c.id: c.submitted_at for c in recent}
    out = []
    for claim in sorted(everyone.values(), key=lambda c: (c.submitted_at, c.id)):
        found = []
        for line in claim.lines:
            seen: set[uuid.UUID] = set()
            for other_claim, other in by_receipt[line.receipt] if line.receipt else []:
                if other_claim.id != claim.id:  # one receipt can cover two lines of a claim
                    seen.add(other.id)
                    found.append(Repeat(line, other, other_claim, True))
            key = (claim.employee_id, line.day, line.amount)
            for other_claim, other in by_amount[key]:
                if other.id not in seen:
                    found.append(Repeat(line, other, other_claim, False))
            by_amount[key].append((claim, line))
            if line.receipt:
                by_receipt[line.receipt].append((claim, line))
        if found and claim.id in starts:
            out.append(RepeatedClaim(claim, found))
    return out
