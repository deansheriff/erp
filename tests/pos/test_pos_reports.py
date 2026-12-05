"""Phase 15g (ADR 0037): reports. Sales grouped by product, tender and branch with
refunds taken off and the margin worked out; VAT and charges by branch; shift history
with cash differences; today's figures; CSV; and who sees which branch."""

import uuid
from decimal import Decimal

import pytest

from app.core import clock
from app.core.errors import PermissionDenied
from app.modules.pos import approvals, pins, refunds, reports, selling, setup
from app.modules.pos.refunds import LineBack, MoneyBack, RefundInput
from app.modules.pos.reports import Filters
from app.modules.pos.selling import LineInput, PaymentInput, SaleInput
from app.modules.pos.setup import BranchInput
from tests.pos.conftest import Counter

pytestmark = pytest.mark.db

D = Decimal
COUNT_ZERO = {str(n): "0" for n in (1000, 500, 200, 100, 50, 20, 10, 5)}


def _sell(
    c: Counter, who: str, till: uuid.UUID, lines: list[LineInput], payments: list[PaymentInput]
) -> uuid.UUID:
    return selling.complete_sale(
        c.db, c.actor(who), till, SaleInput(str(uuid.uuid4()), "", lines, payments)
    ).sale_id


@pytest.fixture()
def sold(counter: Counter) -> Counter:
    """At Lekki, Femi sells two Cokes for cash (one comes back) and packaging by card; at
    Wuse, Chi sells a Coke."""
    c = counter
    pins.set_pin(c.db, c.actor("Dayo"), pin="2580", again="2580")
    selling.open_shift(c.db, c.actor("Femi"), c.till, opening_float="10000")
    cash, card = str(c.tender("cash")), str(c.tender("card"))
    cokes = _sell(c, "Femi", c.till, [LineInput(str(c.coke), "2")], [PaymentInput(cash, "2000")])
    _sell(c, "Femi", c.till, [LineInput(str(c.packaging), "1")], [PaymentInput(card, "200", "T1")])
    line = selling.sale_view(c.db, c.actor("Femi"), cokes).lines[0]
    ok = approvals.request(
        c.db,
        c.actor("Femi"),
        c.till,
        approvals.Ask("refund", str(c.actor("Dayo").user_id), "2580", reason="Flat drink"),
    )
    refunds.refund(
        c.db,
        c.actor("Femi"),
        cokes,
        RefundInput(
            [LineBack(str(line.id), "1", restock=True)],
            [MoneyBack(cash, "500")],
            str(ok.approval_id),
        ),
    )
    setup.save_branch(
        c.db,
        c.actor("Chi"),
        c.shop.branches["Wuse"],
        BranchInput(
            False,
            str(c.shop.account("1030").id),
            [(True, "08:00", "22:00")] * 7,
            False,
            "10",
            ["dine_in"],
            False,
            "5",
            ["dine_in"],
        ),
    )
    wuse = c.shop.till("ABJ-01", "Wuse")
    selling.open_shift(c.db, c.actor("Chi"), wuse, opening_float="0")
    _sell(c, "Chi", wuse, [LineInput(str(c.coke), "1")], [PaymentInput(cash, "500")])
    return c


def _today() -> Filters:
    day = clock.today()
    return Filters(day, day, group="product")


def test_sales_by_product_tender_and_branch(sold: Counter) -> None:
    c = sold
    bola = c.actor("Bola")  # a Finance Manager reads every branch
    by_product = reports.sales_report(c.db, bola, _today())
    rows = {r.label: r for r in by_product.rows}
    coke = rows["Coca-Cola 50cl"]
    assert (coke.sales, coke.quantity, coke.gross, coke.refunds, coke.net) == (
        2,
        D(2),
        D("1500.00"),
        D("500.00"),
        D("1000.00"),
    )
    assert coke.cost == D("800.00")  # three out at ₦400, one back
    assert coke.margin is not None and coke.margin > 0
    assert by_product.total.sales == 3 and by_product.total.net == D("1200.00")

    tenders = {
        r.label: r
        for r in reports.sales_report(
            c.db, bola, Filters(_today().start, _today().end, group="tender")
        ).rows
    }
    assert tenders["Cash"].gross == D("1500.00")  # 2,000 less 1,000 change, plus Wuse's 500
    assert tenders["Cash"].refunds == D("500.00") and tenders["Card"].net == D("200.00")

    branches = {
        r.label: r.net
        for r in reports.sales_report(
            c.db, bola, Filters(_today().start, _today().end, group="branch")
        ).rows
    }
    assert branches == {"Lagos Lekki": D("700.00"), "Abuja Wuse": D("500.00")}

    dayo = c.actor("Dayo")  # a supervisor sees their own branch, whatever they ask for
    own = reports.sales_report(
        c.db, dayo, Filters(_today().start, _today().end, c.shop.branches["Wuse"], group="branch")
    )
    assert [r.label for r in own.rows] == ["Lagos Lekki"]
    with pytest.raises(PermissionDenied):
        reports.sales_report(c.db, c.actor("Femi"), _today())

    csv = reports.sales_csv(by_product).decode("utf-8-sig").splitlines()
    assert csv[0].startswith("Product,Detail,Sales,Quantity") and csv[-1].startswith("Total,")


def test_tax_and_shifts(sold: Counter) -> None:
    c = sold
    bola = c.actor("Bola")
    tax = reports.tax_report(c.db, bola, _today())
    lekki = next(r for r in tax.rows if r.branch == "Lagos Lekki")
    assert lekki.goods == D("1200.00") and lekki.refunded_vat > 0
    assert lekki.vat_output == lekki.goods_vat - lekki.refunded_vat
    assert tax.total.vat_output == sum((r.vat_output for r in tax.rows), D(0))

    shift = selling.my_shift(c.db, c.actor("Femi"))
    assert shift is not None
    selling.submit_count(c.db, c.actor("Femi"), shift.id, {**COUNT_ZERO, "1000": "10"})  # short
    history = reports.shift_report(c.db, bola, _today())
    femi = next(r for r in history.rows if r.shift.id == shift.id)
    assert femi.expected == D("10500.00") and femi.difference == D("-500.00")
    assert history.short == D("500.00") and history.over == 0
    assert "LAG-01" in reports.shifts_csv(history).decode("utf-8-sig")

    view = reports.today(c.db, bola, None)
    assert view.sales == 3 and view.net == D("1200.00") and view.refunds == D("500.00")
    assert view.cash_difference == D("-500.00")
    assert any("shift count to approve" in text for text, _, _ in view.attention)
    assert [t.label for t in view.tenders][:1] == ["Cash"]
    assert sum((t for _, t in view.hours), D(0)) == D("1700.00")  # the sales, before refunds
