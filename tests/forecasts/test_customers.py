"""Stage 20b (ADR 0043): how customers pay, suggested limits, and going over one."""

from datetime import date
from decimal import Decimal

import pytest

from app.core.errors import PermissionDenied, ValidationFailed
from app.modules.checks import outlook
from app.modules.checks.common import clock
from app.modules.finance import credit, receipts, sales
from app.modules.forecasts import customers
from tests.finance.conftest import Finance
from tests.finance.test_receivables import _customer, _draft, _invoice, _line, _receipt

pytestmark = pytest.mark.db
D = Decimal


def _history(f: Finance, who, day: int, amount: str = "100,000") -> None:  # type: ignore[no-untyped-def]
    """Three invoices due on the 11th, each paid on the day given."""
    for month in (8, 9, 10):
        doc = _invoice(f, who, date(2026, month, 1), _line(f, "Rice", "1", amount, "zero"))
        _receipt(f, who, date(2026, month, day), amount, allocations=[(doc, amount)])


def test_usual_days_late_and_the_suggested_limit(finance: Finance) -> None:
    db = finance.db
    new = _customer(finance, "New Ltd", terms="10")
    good, slow = _customer(finance, "Good Ltd", terms="10"), _customer(finance, "Slow", terms="10")
    assert customers.one(db, new).usual.label == "Not known yet"  # type: ignore[union-attr]
    _history(finance, good, 9)
    _history(finance, slow, 28)
    rows = {r.id: r for r in customers.rows(db)}
    assert rows[good].usual.label == "On time" and rows[slow].usual.label == "17 days late"
    assert rows[new].usual.days == 9 and not rows[new].usual.own  # everyone's average: 8.5
    # ₦300,000 over 6 months is ₦50,000 a month, times 1.5, rounded down to ₦10,000.
    assert rows[good].suggested == D(70_000)
    assert rows[slow].suggested == D(30_000)  # halved: usually over 14 days late
    assert rows[new].suggested is None
    # ₦200,000 is ₦33,333.33 a month: times 1.5 that's ₦50,000, not a kobo under it.
    usual = rows[good].usual
    assert customers._suggest(usual, D(200_000), 10, D("1.5"), 14) == D(50_000)


def test_a_reversed_receipt_is_not_a_payment(finance: Finance) -> None:
    db = finance.db
    who = _customer(finance, terms="10")
    doc = _invoice(finance, who, date(2026, 11, 1), _line(finance, "Rice", "1", "1,000", "zero"))
    paid = _receipt(finance, who, date(2026, 11, 20), "1,000", allocations=[(doc, "1,000")])
    assert customers.finance.forecasts.days_late(db, date(2026, 1, 1)) == {who: [9]}
    receipts.reverse(
        db, finance.hr.actor("Ada"), paid, on=date(2026, 11, 25), reason="Bounced cheque"
    )
    assert customers.finance.forecasts.days_late(db, date(2026, 1, 1)) == {}


def test_later_than_usual_compares_with_their_own_habit(finance: Finance) -> None:
    db = finance.db
    slow, good = _customer(finance, "Slow", terms="10"), _customer(finance, "Good", terms="10")
    _history(finance, slow, 28)
    _history(finance, good, 9)
    for who in (slow, good):  # due 21 November: 18 days late
        _invoice(finance, who, date(2026, 11, 11), _line(finance, "Rice", "1", "5,000", "zero"))
    (late,) = customers.later_than_usual(db)
    assert late.customer == "Good" and late.invoice.days_late == 18
    (found,) = outlook.paying_late(db, clock.now())
    assert found.reason == "18 days late. They usually pay on time."
    assert not any("Good" in line for line in found.brief)  # the assistant isn't told who


def test_a_limit_warns_and_never_blocks(finance: Finance) -> None:
    db, a = finance.db, finance.hr.actor
    who = _customer(finance)
    with pytest.raises(PermissionDenied):
        credit.set_limit(db, a("Chi"), who, "50,000")
    with pytest.raises(ValidationFailed) as exc:
        credit.set_limit(db, a("Ada"), who, "lots")
    assert "limit" in (exc.value.field_errors or {})
    credit.set_limit(db, a("Ada"), who, "50,000")
    line = _line(finance, "Rice", "1", "40,000", "zero")
    _invoice(finance, who, date(2026, 12, 1), line)
    assert customers.over_limit(db) == []
    draft = _draft(finance, "Chi", "invoice", who, date(2026, 12, 2), [line])
    notice = customers.draft_over(db, who, D(40_000))
    assert notice is not None and (notice.balance, notice.limit) == (D(80_000), D(50_000))
    assert customers.draft_over(db, who, D(10_000)) is None  # exactly at it
    sales.issue(db, a("Chi"), draft)
    (over,) = customers.over_limit(db)
    assert over.invoice_id == draft and over.balance == D(80_000)
    (found,) = outlook.over_limit(db, clock.now())
    assert a("Chi").user_id in found.involved and a("Ada").user_id not in found.involved
    row = customers.one(db, who)
    assert row is not None and row.over == D(30_000) and row.used == 100
    credit.set_limit(db, a("Ada"), who, "")
    assert customers.over_limit(db) == []
