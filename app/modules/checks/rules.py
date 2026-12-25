"""The checks themselves (ADR 0043): turn the facts finance and expenses find into
warnings in plain words. Fixed rules, so the same records always give the same result;
no AI is involved."""

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.core.formatting import format_money
from app.modules.checks import common
from app.modules.checks.models import CheckSettings
from app.modules.expenses import service as expenses
from app.modules.finance import service as finance


@dataclass(frozen=True, slots=True)
class Record:
    type: str
    id: uuid.UUID
    label: str


@dataclass(frozen=True, slots=True)
class Found:
    check: str
    key: str
    signature: str
    subject: str
    reason: str
    record_at: datetime
    records: list[Record]
    amount: Decimal | None = None
    high: bool = False
    facts: tuple[tuple[str, str], ...] = ()
    brief: tuple[str, ...] = ()  # what Explain may send
    involved: frozenset[uuid.UUID] = frozenset()


def _signature(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()


def _people(*ids: uuid.UUID | None) -> frozenset[uuid.UUID]:
    return frozenset(i for i in ids if i is not None)


def _days(count: int) -> str:
    return "the same day" if count == 0 else f"{count} day{'s' if count != 1 else ''}"


def _day(value: Any) -> str:
    assert isinstance(value, date)  # noqa: S101
    return f"{value.day} {value:%b %Y}"


# ------------------------------------------------------------------ bills


def _bill_fact(b: Any) -> str:
    invoice = f"invoice {b.reference}" if b.reference else "no invoice number"
    return f"{format_money(b.total)}, dated {_day(b.bill_date)}, {invoice}"


def duplicate_bills(db: Session, s: CheckSettings, since: datetime) -> list[Found]:
    out = []
    for copy in finance.checks.bill_copies(db, since, s.bill_days):
        b, amount = copy.bill, format_money(copy.bill.total)
        first, same_number = copy.earlier[-1]  # the newest of the earlier ones
        name = first.number or "a draft bill"
        gap = abs((b.bill_date - first.bill_date).days)  # type: ignore[operator]
        apart = "dated the same day" if gap == 0 else f"{_days(gap)} apart"
        if same_number and first.total == b.total:
            reason = f"Same supplier, total and invoice number as {name}, {apart}."
        elif same_number:
            reason = f"Same supplier and invoice number as {name}, for a different total."
        else:
            reason = f"Same supplier and total as {name}, {apart}."
        more = len(copy.earlier) - 1
        if more:
            reason += (
                f" {more} earlier bill{'s' if more != 1 else ''} also match{'es' * (more == 1)}."
            )
        bills = [b, *(x for x, _ in reversed(copy.earlier))]
        records = [
            Record(
                "bill",
                x.id,
                f"{x.number or 'Draft bill'}, {format_money(x.total)}, {_day(x.bill_date)}",
            )
            for x in bills
        ]
        out.append(
            Found(
                common.BILL,
                f"bill:{b.id}",
                _signature(
                    b.supplier_id,
                    str(b.total),
                    b.reference,
                    b.bill_date,
                    [(x.id, str(x.total), x.reference, x.bill_date) for x, _ in copy.earlier],
                ),
                b.number or f"Draft bill, {b.supplier}",
                reason,
                b.created_at,
                [*records, Record("supplier", b.supplier_id, f"{b.supplier}, supplier")],
                amount=b.total,
                facts=(
                    ("Supplier", b.supplier),
                    ("This bill", _bill_fact(b)),
                    ("Earlier bill", _bill_fact(first)),
                ),
                brief=(
                    f"Supplier: {b.supplier}.",
                    f"This bill: {b.number or 'a draft'}, {amount}, dated {_day(b.bill_date)}, "
                    f"supplier's invoice number {b.reference or 'not entered'}.",
                    *(
                        f"Earlier bill: {x.number or 'a draft'}, {format_money(x.total)}, dated "
                        f"{_day(x.bill_date)}, invoice number {x.reference or 'not entered'}."
                        for x, _ in reversed(copy.earlier)
                    ),
                ),
                involved=_people(b.created_by),
            )
        )
    return out


# ------------------------------------------------------------------ suppliers' bank details


def _payment_label(p: Any, supplier: str) -> str:
    """A payment has no number until it's approved."""
    name = p.number or f"Draft payment to {supplier}"
    return f"{name}, {format_money(p.cash)}"


def bank_changes(db: Session, s: CheckSettings, since: datetime) -> list[Found]:
    out = []
    for c in finance.checks.bank_changes(db, since, s.bank_days):
        payments = c.payments
        timing = f"Changed on {common.day(c.at)}."
        if payments:
            after = [p for p in payments if p.created_at >= c.at]
            if after:
                gap = (common.local(after[0].created_at).date() - common.local(c.at).date()).days
                name = after[0].number or "a payment"
                when = (
                    f"the same day {name} was prepared"
                    if gap == 0
                    else f"{_days(gap)} before {name} was prepared"
                )
                timing = f"Changed {when}."
            else:
                name = payments[0].number or "a payment"
                timing = f"Changed while {name} was waiting for approval."
        cash = sum((p.cash for p in payments), Decimal("0.00")) if payments else None
        out.append(
            Found(
                common.BANK,
                f"bank:{c.id}",
                _signature(c.before, c.now),
                c.supplier,
                f"{timing} The new account ends {c.now_ending}.",
                c.at,
                [
                    Record("supplier", c.supplier_id, f"{c.supplier}, supplier"),
                    *(
                        Record(
                            "payment",
                            p.id,
                            _payment_label(p, c.supplier),
                        )
                        for p in payments
                    ),
                ],
                amount=cash,
                high=bool(payments),
                facts=(
                    ("Before", c.before),
                    ("Now", c.now),
                    ("Changed by", f"{c.changed_by}, {common.when_exact(c.at)}"),
                ),
                brief=(
                    f"Supplier: {c.supplier}.",
                    f"The supplier's bank details were changed on {common.day(c.at)}.",
                    *(
                        f"Payment {p.number or '(a draft)'} of {format_money(p.cash)} was prepared "
                        f"on {common.day(p.created_at)}."
                        for p in payments
                    ),
                ),
                involved=_people(c.changed_by_id, *(p.created_by for p in payments)),
            )
        )
    return out


# ------------------------------------------------------------------ expenses


def round_expenses(db: Session, s: CheckSettings, since: datetime) -> list[Found]:
    out = []
    for found in expenses.checks.round_claims(db, since, s.round_from, s.round_step):
        claim, lines = found.claim, found.lines
        first, more = lines[0], len(lines) - 1
        reason = f"Exactly {format_money(first.amount)} for {first.category}."
        if more:
            reason += f" {more} more round amount{'s' if more != 1 else ''} on the claim."
        out.append(
            Found(
                common.ROUND,
                f"round:{claim.id}",
                _signature([(x.id, str(x.amount)) for x in lines]),
                claim.number,
                reason,
                claim.submitted_at,
                [Record("claim", claim.id, f"{claim.number}, expense claim")],
                amount=sum((x.amount for x in lines), Decimal("0.00")),
                facts=tuple(
                    (x.category, f"{format_money(x.amount)} on {_day(x.day)}") for x in lines
                ),
                brief=tuple(
                    f"Claim {claim.number}: exactly {format_money(x.amount)} for {x.category} on "
                    f"{_day(x.day)}, {'with' if x.receipt else 'without'} a receipt."
                    for x in lines
                ),
                involved=_people(claim.user_id),
            )
        )
    return out


def _repeat_brief(claim: Any, r: Any) -> str:
    who = "the same person" if r.claim.employee_id == claim.employee_id else "different people"
    share = "the same receipt file" if r.same_receipt else "the amount and the day"
    return (
        f"{claim.number} has {format_money(r.line.amount)} for {r.line.category} on "
        f"{_day(r.line.day)}. {r.claim.number} has {format_money(r.other.amount)} for "
        f"{r.other.category} on {_day(r.other.day)}. They share {share}; {who} claimed them."
    )


def repeated_expenses(db: Session, s: CheckSettings, since: datetime) -> list[Found]:
    out = []
    for found in expenses.checks.repeated_claims(db, since):
        claim, repeats = found.claim, found.repeats
        best = next((r for r in repeats if r.same_receipt), repeats[0])
        if best.same_receipt:
            reason = f"The same receipt is also on {best.claim.number}."
        elif best.claim.id == claim.id:
            reason = (
                f"Two lines of {format_money(best.line.amount)} for the same day, "
                f"{_day(best.line.day)}."
            )
        else:
            reason = (
                f"{best.claim.number} already has {format_money(best.line.amount)} for the "
                f"same day, {_day(best.line.day)}."
            )
        others = {r.claim.id: r.claim for r in repeats if r.claim.id != claim.id}
        lines = {r.line.id: r.line for r in repeats}
        out.append(
            Found(
                common.REPEAT,
                f"repeat:{claim.id}",
                _signature(
                    sorted(
                        (str(r.line.id), str(r.other.id), str(r.line.amount), r.same_receipt)
                        for r in repeats
                    )
                ),
                claim.number,
                reason,
                claim.submitted_at,
                [
                    Record("claim", c.id, f"{c.number}, expense claim")
                    for c in (claim, *others.values())
                ],
                amount=sum((x.amount for x in lines.values()), Decimal("0.00")),
                facts=tuple(
                    (
                        "Same receipt" if r.same_receipt else "Same amount and day",
                        f"{format_money(r.line.amount)}, {r.line.category}, {_day(r.line.day)}; "
                        f"also on {r.claim.number}: {format_money(r.other.amount)}, "
                        f"{r.other.category}, {_day(r.other.day)}",
                    )
                    for r in repeats[:10]
                ),
                brief=tuple(_repeat_brief(claim, r) for r in repeats[:10]),
                involved=_people(claim.user_id, *(c.user_id for c in others.values())),
            )
        )
    return out


# ------------------------------------------------------------------ journals


def odd_hours(db: Session, s: CheckSettings, since: datetime) -> list[Found]:
    out = []
    for j in finance.checks.odd_hour_journals(db, since, s.hours_from, s.hours_to):
        at = common.local(j.posted_at)
        out.append(
            Found(
                common.HOURS,
                f"hours:{j.id}",
                _signature(j.posted_at),
                j.number,
                f"Posted by hand at {at:%H:%M}.",
                j.posted_at,
                [Record("journal", j.id, f"{j.number}: {j.memo}")],
                amount=j.total,
                facts=(
                    ("Posted", f"{common.day(j.posted_at)}, {at:%H:%M}"),
                    ("Description", j.memo),
                ),
                brief=(
                    f"Journal {j.number} of {format_money(j.total)} was posted by hand on "
                    f"{common.day(j.posted_at)} at {at:%H:%M}.",
                    f"Hours counted as odd: {s.hours_from:%H:%M} to {s.hours_to:%H:%M}.",
                ),
                involved=_people(j.created_by, j.posted_by),
            )
        )
    return out


Rule = Callable[[Session, CheckSettings, datetime], list[Found]]
RULES: dict[str, Rule] = {
    common.BILL: duplicate_bills,
    common.BANK: bank_changes,
    common.ROUND: round_expenses,
    common.REPEAT: repeated_expenses,
    common.HOURS: odd_hours,
}


def look(db: Session, s: CheckSettings, since: datetime, *, now: datetime) -> list[Found]:
    """Everything the checks that are on find in records made since then. Bank changes
    look back further on a quick run, so a payment prepared days later is noticed."""
    on = common.switched_on(s)
    out: list[Found] = []
    for check, rule in RULES.items():
        if check not in on:
            continue
        start = since
        if check == common.BANK:
            start = min(since, now - timedelta(days=s.bank_days + 1))
        out.extend(rule(db, s, start))
    return out
