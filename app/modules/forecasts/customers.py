"""How customers pay, and how much credit to give them (ADR 0043, 20b). Fixed sums from
invoices and receipts; no AI."""

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core import clock
from app.modules.finance import service as finance
from app.modules.forecasts import common
from app.modules.forecasts.common import ZERO

YEAR = timedelta(days=365)
MIN_PAID = 3  # paid invoices before a customer has a usual of their own
MONTHS = 6
STEP = Decimal(10_000)  # suggestions are rounded down to this


@dataclass(frozen=True, slots=True)
class Usual:
    days: int  # late; 0 is on time
    paid: int  # their own paid invoices
    own: bool  # from their own invoices, not everyone's average
    known: bool  # false when nobody has paid an invoice yet

    @property
    def label(self) -> str:
        if not self.known:
            return "Not known yet"
        return f"{common.days(self.days)} late" if self.days else "On time"

    @property
    def basis(self) -> str:
        if self.own:
            return f"from {self.paid} invoices paid in the last 12 months"
        if self.known:
            return "the average of all customers, until they've paid 3 invoices"
        return "no invoices paid in the last 12 months"


class Usuals:
    """Every customer's usual days late."""

    def __init__(self, db: Session, today: date) -> None:
        self._own = finance.forecasts.days_late(db, today - YEAR)
        every = [d for days in self._own.values() for d in days]
        self._all = common.average_days(every) if every else None

    def of(self, customer_id: uuid.UUID) -> Usual:
        own = self._own.get(customer_id, [])
        if len(own) >= MIN_PAID:
            return Usual(common.average_days(own), len(own), True, True)
        return Usual(self._all or 0, len(own), False, self._all is not None)


def months_before(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 - months
    return date(index // 12, index % 12 + 1, min(day.day, 28))


@dataclass(frozen=True, slots=True)
class LateInvoice:
    id: uuid.UUID
    number: str
    due: date
    balance: Decimal
    days_late: int


@dataclass(frozen=True, slots=True)
class Row:
    id: uuid.UUID
    code: str
    name: str
    usual: Usual
    balance: Decimal
    limit: Decimal | None
    suggested: Decimal | None
    late: LateInvoice | None  # the latest-paying one that's later than usual

    @property
    def over(self) -> Decimal | None:
        """How far over the limit they are; None when they aren't."""
        if self.limit is None or self.balance <= self.limit:
            return None
        return self.balance - self.limit

    @property
    def used(self) -> int | None:
        """The share of the limit in use, up to 100."""
        if self.limit is None:
            return None
        if not self.limit:
            return 100 if self.balance > 0 else 0
        return min(100, max(0, int(self.balance * 100 / self.limit)))


def _suggest(usual: Usual, invoiced: Decimal, terms: int, times: Decimal, halve: int) -> Decimal:
    """Average monthly invoicing, times the terms in months, times the setting; halved for
    late payers and rounded down."""
    amount = invoiced / MONTHS * max(Decimal(terms) / 30, Decimal(1)) * times
    if usual.days > halve:
        amount /= 2
    return (common.settle(amount) // STEP) * STEP


def _late(db: Session, today: date, by: int, usuals: Usuals) -> dict[uuid.UUID, list[LateInvoice]]:
    out: dict[uuid.UUID, list[LateInvoice]] = defaultdict(list)
    for o in finance.forecasts.owed(db, today):
        late = o.days_late(today)
        if late >= usuals.of(o.customer_id).days + by:
            out[o.customer_id].append(LateInvoice(o.invoice_id, o.number, o.due, o.balance, late))
    return dict(out)


def rows(db: Session, *, ids: set[uuid.UUID] | None = None) -> list[Row]:
    """Customers' credit, by name: active ones, and any others who still owe something.
    Checks no permission."""
    s, today = common.settings(db), clock.today()
    usuals = Usuals(db, today)
    late = _late(db, today, s.later_by, usuals)
    invoiced = finance.forecasts.invoiced(db, months_before(today, MONTHS), today)
    out = []
    for c in finance.forecasts.credit_facts(db, today, ids=ids):
        if ids is None and not c.is_active and c.balance <= 0:
            continue
        usual = usuals.of(c.id)
        suggested = None
        if usual.own:
            suggested = _suggest(
                usual, invoiced.get(c.id, ZERO), c.terms, s.limit_times, s.halve_after
            )
        out.append(
            Row(
                c.id,
                c.code,
                c.name,
                usual,
                c.balance,
                c.limit,
                suggested or None if suggested and suggested > 0 else None,
                max(late.get(c.id, []), key=lambda i: i.days_late, default=None),
            )
        )
    return out


def one(db: Session, customer_id: uuid.UUID) -> Row | None:
    return next(iter(rows(db, ids={customer_id})), None)


@dataclass(frozen=True, slots=True)
class LatePayment:
    customer_id: uuid.UUID
    customer: str
    invoice: LateInvoice
    usual: Usual


def later_than_usual(db: Session) -> list[LatePayment]:
    """Every invoice that's later than its customer usually pays by the days in settings."""
    s, today = common.settings(db), clock.today()
    usuals = Usuals(db, today)
    late = _late(db, today, s.later_by, usuals)
    names = {c.id: c.name for c in finance.forecasts.credit_facts(db, today, ids=set(late))}
    return [
        LatePayment(customer_id, names[customer_id], invoice, usuals.of(customer_id))
        for customer_id, invoices in late.items()
        for invoice in invoices
    ]


@dataclass(frozen=True, slots=True)
class OverLimit:
    customer_id: uuid.UUID
    customer: str
    balance: Decimal
    limit: Decimal
    invoice_id: uuid.UUID | None  # the newest one
    invoice: str | None
    people: tuple[uuid.UUID | None, ...]


def over_limit(db: Session) -> list[OverLimit]:
    today = clock.today()
    over = [
        c
        for c in finance.forecasts.credit_facts(db, today, limited=True)
        if c.limit is not None and c.balance > c.limit
    ]
    last = finance.forecasts.last_invoices(db, {c.id for c in over})
    out = []
    for c in over:
        newest = last.get(c.id)
        out.append(
            OverLimit(
                c.id,
                c.name,
                c.balance,
                c.limit or ZERO,
                newest.id if newest else None,
                newest.number if newest else None,
                newest.people if newest else (),
            )
        )
    return out


@dataclass(frozen=True, slots=True)
class DraftOver:
    customer: str
    balance: Decimal  # with this invoice
    limit: Decimal


def draft_over(db: Session, customer_id: uuid.UUID, total: Decimal) -> DraftOver | None:
    """Whether issuing an invoice of `total` takes the customer over their limit."""
    found = finance.forecasts.credit_facts(db, clock.today(), ids={customer_id}, limited=True)
    if not found or found[0].limit is None:
        return None
    c = found[0]
    after = c.balance + total
    return DraftOver(c.name, after, c.limit) if c.limit is not None and after > c.limit else None
