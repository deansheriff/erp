"""Stage 20b (ADR 0043): 13 weeks of cash, line by line."""

from datetime import date
from decimal import Decimal

import pytest

from app.modules.checks import outlook
from app.modules.checks.common import clock
from app.modules.expenses import service as expenses
from app.modules.expenses.models import ExpenseDocument
from app.modules.finance import bills
from app.modules.forecasts import cash, chart, common
from app.modules.payroll import service as payroll_service
from app.modules.pos import service as pos
from tests.expenses.conftest import Team
from tests.finance.conftest import Finance
from tests.finance.test_payables import _direct_bill, _supplier
from tests.finance.test_receivables import _customer, _invoice, _line, _receipt
from tests.forecasts.conftest import TODAY
from tests.payroll.conftest import Payroll
from tests.pos.conftest import Counter
from tests.pos.test_pos_selling import _open, _sale

pytestmark = pytest.mark.db
D = Decimal


def _cash(f: Finance, amount: str) -> None:
    f.posted(date(2026, 12, 1), [("1010", amount, ""), ("4100", "", amount)])


def test_what_is_owed_both_ways_lands_in_its_week(finance: Finance) -> None:
    db = finance.db
    _cash(finance, "500,000")
    who = _customer(finance, terms="10")
    # Paid 6 days late three times, so the next one is expected 6 days late too.
    for month in (8, 9, 10):
        paid = _invoice(finance, who, date(2026, month, 1), _line(finance, "Rice", "1", "1,000"))
        _receipt(finance, who, date(2026, month, 17), "1,075", allocations=[(paid, "1,075")])
    _invoice(finance, who, date(2026, 12, 5), _line(finance, "Rice", "1", "100,000"))  # due 15th
    slow = _customer(finance, "Slow Payer Ltd", terms="10")
    _invoice(finance, slow, date(2026, 8, 1), _line(finance, "Rice", "1", "40,000"))
    bill = _direct_bill(finance, _supplier(finance), "A-1", "200,000", date(2026, 10, 1))
    bills.approve(db, finance.hr.actor("Bola"), bill)

    f = cash.forecast(db)
    assert f.weeks[0].start == date(2026, 12, 7) and len(f.weeks) == 13
    assert f.today == D("503225.00")
    assert (f.not_counted, f.not_counted_invoices) == (D("43000.00"), 1)  # over 90 days late
    assert f.weeks[2].money_in[cash.CUSTOMERS] == D("107500.00")  # the 21st: 15th and 6 days
    assert f.weeks[0].money_out[cash.SUPPLIERS] == D("215000.00")  # past due: this week
    assert f.weeks[0].closing == f.today + f.weeks[0].total_in - f.weeks[0].total_out
    assert f.weeks[-1].closing == f.today + sum(w.total_in - w.total_out for w in f.weeks)
    assert all(cash.TILLS not in w.money_in for w in f.weeks) and f.till_weeks == 0
    assert f.low is None and outlook.cash(db, clock.now()) == []


def test_the_warning_and_the_lowest_balance_to_keep(finance: Finance) -> None:
    db = finance.db
    _cash(finance, "300,000")
    bill = _direct_bill(finance, _supplier(finance), "A-1", "200,000", date(2026, 12, 1))
    bills.approve(db, finance.hr.actor("Bola"), bill)
    assert cash.forecast(db).low is None
    common.settings(db).floor = D(100_000)
    db.flush()
    f = cash.forecast(db)
    assert f.low is not None and not f.negative
    (found,) = outlook.cash(db, clock.now())
    assert not found.high and "Falls below ₦100,000.00" in found.reason
    another = _direct_bill(finance, _supplier(finance, "B Ltd"), "B-1", "400,000", TODAY)
    bills.approve(db, finance.hr.actor("Bola"), another)
    (found,) = outlook.cash(db, clock.now())
    assert found.high and "Falls below zero" in found.reason
    assert found.reason.endswith("after suppliers.")


def test_till_sales_are_a_weekly_average_and_can_be_left_out(
    finance: Finance, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = []

    def totals(db: object, start: date, end: date) -> pos.forecasts.TillTotals:
        asked.append((start, end))
        return pos.forecasts.TillTotals(date(2026, 11, 10), D(280_000), D(140_000))

    monkeypatch.setattr(pos.forecasts, "totals", totals)
    f = cash.forecast(finance.db)
    assert asked == [(date(2026, 10, 12), date(2026, 12, 7))]
    assert f.till_weeks == 3  # there's only been 3 full weeks of sales
    assert f.weeks[1].money_in[cash.TILLS] == D("93333.33")
    assert f.weeks[1].money_out[cash.RESTOCK] == D("46666.67")
    assert f.weeks[0].money_in[cash.TILLS] == D("66666.67")  # Wednesday to Sunday: 5 of 7
    without = cash.forecast(finance.db, tills=False)
    assert without.weeks[1].total_in == 0 and without.weeks[1].total_out == 0


def test_till_totals_come_from_sales(counter: Counter) -> None:
    db = counter.db
    _open(counter)
    done = _sale(counter, [(counter.coke, "2")], [("cash", "5000", "")])
    total = db.get(pos.forecasts.Sale, done.sale_id)
    found = pos.forecasts.totals(db, date(2020, 1, 1), date(2100, 1, 1))
    assert total is not None and found.sales == total.total and found.cost == total.cost
    assert found.first_day is not None
    assert pos.forecasts.totals(db, date(2020, 1, 1), date(2020, 1, 8)).sales == 0


def test_payroll_repeats_its_last_run(payroll: Payroll) -> None:
    db = payroll.hr.db
    assert payroll_service.forecasts.expected(db, TODAY, date(2027, 3, 7), 10) == []
    run = payroll.run(11)
    payroll.through(run, "approved")
    due = payroll_service.forecasts.expected(db, TODAY, date(2027, 1, 31), 10)
    days = sorted({d.day for d in due})
    # November is unpaid after its day, so now; its deductions tomorrow. Then month ends
    # with their deductions on the 10th.
    assert days == [
        TODAY,
        date(2026, 12, 10),
        date(2026, 12, 31),
        date(2027, 1, 10),
        date(2027, 1, 31),
    ]
    net = {d.amount for d in due if d.day in (TODAY, date(2026, 12, 31), date(2027, 1, 31))}
    assert len(net) == 1  # the same each month
    payroll.through(run, "paid")  # on the 9th of the month after: so are the next ones
    due = payroll_service.forecasts.expected(db, TODAY, date(2027, 1, 31), 10)
    assert sorted({d.day for d in due}) == [date(2026, 12, 10), date(2027, 1, 9), date(2027, 1, 10)]


def test_approved_claims_are_paid_next_week(team: Team, monkeypatch: pytest.MonkeyPatch) -> None:
    db = team.hr.db
    assert expenses.unpaid_total(db) == 0
    doc = db.get(ExpenseDocument, team.claim("Efe", "5,000", "2,500"))
    assert doc is not None and expenses.unpaid_total(db) == 0  # a draft isn't owed
    doc.status = "approved"
    db.flush()
    assert expenses.unpaid_total(db) == D(7_500)
    monkeypatch.setattr(expenses, "unpaid_total", lambda _: D("12500.00"))
    f = cash.forecast(db)
    assert f.weeks[1].money_out == {cash.CLAIMS: D("12500.00")}


def test_the_chart_fits_its_figures(finance: Finance) -> None:
    _cash(finance, "3,200,000")
    common.settings(finance.db).floor = D(1_000_000)
    drawn = chart.draw(cash.forecast(finance.db))
    assert len(drawn.points) == 13 and drawn.unit == "₦ millions" and drawn.floor is not None
    assert [label for _, label, _ in drawn.ticks] == ["0", "1", "2", "3", "4"]
    assert all(chart.TOP <= p.y <= chart.BOTTOM for p in drawn.points)
