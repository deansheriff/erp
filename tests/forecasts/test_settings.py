"""Stage 20b (ADR 0043): each area's settings are saved on their own, and who may review
which warnings."""

from decimal import Decimal

import pytest

from app.core.errors import PermissionDenied, ValidationFailed
from app.modules.checks import common, setup, sweep
from app.modules.finance import credit
from app.modules.forecasts import common as forecasts
from tests.checks.conftest import turn_on
from tests.finance.conftest import Finance
from tests.finance.test_receivables import _customer, _invoice, _line
from tests.forecasts.conftest import TODAY
from tests.inventory.conftest import Stock

pytestmark = pytest.mark.db
BASE = {"enabled": "on", "message_at": "08:00"}
STOCK = {
    **BASE,
    "stock_on": "on",
    "use_days": "60",
    "lead_days": "10",
    "spare_days": "0",
    "cover_days": "45",
}
CASH = {**BASE, "till_weeks": "4", "skip_days": "60", "remit_day": "14"}


def test_a_tab_saves_only_its_own_figures(finance: Finance) -> None:
    db, ada = finance.db, finance.hr.actor("Ada")
    row, figures = common.settings(db), forecasts.settings(db)
    assert setup.save(db, ada, STOCK, tab="stock") == "on"
    assert (figures.use_days, figures.lead_days, figures.spare_days) == (60, 10, 0)
    assert row.stock_on and row.cash_on and row.bill_on and figures.till_weeks == 8
    assert setup.save(db, ada, {**CASH, "floor": "1,000,000"}, tab="cash") == "saved"
    assert figures.floor == Decimal(1_000_000) and not row.cash_on and figures.use_days == 60
    assert setup.as_form(db, row)["floor"] == "1,000,000"
    setup.save(db, ada, {**CASH, "floor": ""}, tab="cash")  # empty: warn below zero
    assert figures.floor is None
    with pytest.raises(ValidationFailed) as exc:
        setup.save(db, ada, {**STOCK, "use_days": "7", "cover_days": "soon"}, tab="stock")
    assert set(exc.value.field_errors or {}) == {"use_days", "cover_days"}
    customers = {**BASE, "later_by": "7", "limit_times": "0", "halve_after": "14"}
    with pytest.raises(ValidationFailed) as exc:
        setup.save(db, ada, customers, tab="customers")
    assert set(exc.value.field_errors or {}) == {"limit_times"}
    with pytest.raises(PermissionDenied):
        setup.save(db, finance.hr.actor("Chi"), STOCK, tab="stock")


def test_stock_managers_review_stock_and_finance_the_rest(stock: Stock) -> None:
    db = stock.db
    assert common.reviewable(db, stock.actor("Bola")) == ["stock"]
    ada = common.reviewable(db, stock.actor("Ada"))  # also a Finance Manager
    assert {"stock", "cash", "late", "limit", "bill"} <= set(ada)
    assert common.reviewable(db, stock.actor("Hauwa")) == []


def test_a_quick_look_notices_a_limit_and_nothing_else(finance: Finance) -> None:
    db = finance.db
    who = _customer(finance)
    credit.set_limit(db, finance.hr.actor("Ada"), who, "1,000")
    _invoice(finance, who, TODAY, _line(finance, "Rice", "1", "5,000", "zero"))
    turn_on(db, forecasts=True)
    assert sweep.run(db) == 1
    (row,) = db.scalars(common.select(sweep.Warning)).all()
    assert row.check == "limit" and row.reason == "They owe ₦5,000.00. Their limit is ₦1,000.00."
    credit.set_limit(db, finance.hr.actor("Ada"), who, "9,000")
    sweep.run(db, full=True)
    db.refresh(row)
    assert row.status == "gone"
