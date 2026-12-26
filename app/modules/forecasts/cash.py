"""Thirteen weeks of cash (ADR 0043, 20b): what's owed to the organisation, what it owes and
what usually happens, on top of today's cash and bank balances. Fixed sums; no AI."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core import clock
from app.modules.expenses import service as expenses
from app.modules.finance import service as finance
from app.modules.forecasts import common
from app.modules.forecasts.common import ZERO
from app.modules.forecasts.customers import Usuals
from app.modules.payroll import service as payroll
from app.modules.pos import service as pos

WEEKS = 13
WEEK = timedelta(days=7)
CUSTOMERS = "Customers"
TILLS = "Till sales, estimate"
SUPPLIERS = "Suppliers"
ORDERS = "Orders not billed yet"
RESTOCK = "Restocking the tills, estimate"
PAYROLL = "Payroll"
CLAIMS = "Expense claims"
TAX = "Tax"
RECURRING = "Recurring journals"


@dataclass(slots=True)
class Week:
    start: date
    money_in: dict[str, Decimal] = field(default_factory=dict)
    money_out: dict[str, Decimal] = field(default_factory=dict)
    closing: Decimal = ZERO

    @property
    def total_in(self) -> Decimal:
        return sum(self.money_in.values(), ZERO)

    @property
    def total_out(self) -> Decimal:
        return sum(self.money_out.values(), ZERO)

    @property
    def biggest_out(self) -> str | None:
        """The largest thing paid that week, for "after payroll"."""
        if not self.money_out:
            return None
        return max(self.money_out, key=lambda k: self.money_out[k])


@dataclass(frozen=True, slots=True)
class Forecast:
    today: Decimal
    weeks: list[Week]
    floor: Decimal | None
    not_counted: Decimal
    not_counted_invoices: int
    skip_days: int
    till_weeks: int  # full weeks the till estimate is averaged over; 0 without sales
    tills: bool

    @property
    def lowest(self) -> Week:
        return min(self.weeks, key=lambda w: w.closing)

    @property
    def low(self) -> Week | None:
        """The first week below zero, or else the first below the lowest balance to keep."""
        below = next((w for w in self.weeks if w.closing < 0), None)
        if below is None and self.floor is not None:
            floor = self.floor
            below = next((w for w in self.weeks if w.closing < floor), None)
        return below

    @property
    def negative(self) -> bool:
        return self.lowest.closing < 0


class _Plan:
    def __init__(self, today: date) -> None:
        self.today = today
        first = today - timedelta(days=today.weekday())
        self.weeks = [Week(first + WEEK * n) for n in range(WEEKS)]
        self.until = self.weeks[-1].start + timedelta(days=6)

    def index(self, day: date) -> int | None:
        """The week a day falls in; this week when it has passed, None after the last."""
        at = (max(day, self.today) - self.weeks[0].start).days // 7
        return at if at < WEEKS else None

    def add(self, day: date, label: str, amount: Decimal, *, out: bool) -> None:
        at = self.index(day)
        if at is None or not amount:
            return
        side = self.weeks[at].money_out if out else self.weeks[at].money_in
        side[label] = side.get(label, ZERO) + amount


def _customers(db: Session, plan: _Plan, skip_days: int) -> tuple[Decimal, int]:
    usuals = Usuals(db, plan.today)
    left_out, count = Decimal("0.00"), 0
    for o in finance.forecasts.owed(db, plan.today):
        if o.days_late(plan.today) > skip_days:
            left_out, count = left_out + o.balance, count + 1
            continue
        expected = o.due + timedelta(days=usuals.of(o.customer_id).days)
        plan.add(expected, CUSTOMERS, o.balance, out=False)
    return left_out, count


def _tills(db: Session, plan: _Plan, weeks: int, stock_orders: list[Decimal]) -> int:
    """Average weekly sales, and what restocking them costs beyond the stock already on
    order that week. This week counts only the days left, today included, because earlier
    sales are already in the balance. Returns the weeks averaged."""
    end = plan.weeks[0].start
    found = pos.forecasts.totals(db, end - WEEK * weeks, end)
    if found.first_day is None or found.first_day >= end:
        return 0
    counted = min(weeks, max(1, (end - found.first_day).days // 7))
    for n, week in enumerate(plan.weeks):
        share = Decimal((week.start + WEEK - plan.today).days) / 7 if n == 0 else Decimal(1)
        sales = common.cents(found.sales / counted * share)
        restock = common.cents(max(found.cost / counted * share - stock_orders[n], ZERO))
        if sales:
            week.money_in[TILLS] = sales
        if restock:
            week.money_out[RESTOCK] = restock
    return counted


def _out(plan: _Plan, label: str, dues: Iterable[tuple[date, Decimal]]) -> None:
    for day, amount in dues:
        plan.add(day, label, amount, out=True)


def forecast(db: Session, *, tills: bool = True) -> Forecast:
    """Checks no permission."""
    s, today = common.settings(db), clock.today()
    plan = _Plan(today)
    facts = finance.forecasts
    left_out, count = _customers(db, plan, s.skip_days)
    _out(plan, SUPPLIERS, ((d.day, d.amount) for d in facts.bills_due(db, today)))
    stock_orders = [ZERO] * WEEKS
    for due in facts.orders_not_billed(db, today, s.lead_days):
        plan.add(due.day, ORDERS, due.amount, out=True)
        at = plan.index(due.day)
        if due.stock and at is not None:
            stock_orders[at] += due.amount
    averaged = _tills(db, plan, s.till_weeks, stock_orders) if tills else 0
    pay = payroll.forecasts.expected(db, today, plan.until, s.remit_day)
    _out(plan, PAYROLL, ((d.day, d.amount) for d in pay))
    plan.add(today + WEEK, CLAIMS, expenses.unpaid_total(db), out=True)
    _out(plan, TAX, ((d.day, d.amount) for d in facts.tax_due(db, today)))
    for due in facts.recurring_cash(db, plan.until):
        plan.add(due.day, RECURRING, abs(due.amount), out=due.amount > 0)
    opening = balance = facts.cash_today(db, today)
    for week in plan.weeks:
        balance += week.total_in - week.total_out
        week.closing = balance
    return Forecast(opening, plan.weeks, s.floor, left_out, count, s.skip_days, averaged, tills)
