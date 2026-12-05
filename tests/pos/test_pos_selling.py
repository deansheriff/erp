"""Phase 15b (ADR 0037): shifts on tills at your own branch; a paid sale priced with VAT
inside, its stock taken out at cost, tenders checked (references, change only from
cash) and a resend returning the same sale; the blind count; a shift with no difference
posting at once and one with a difference waiting for another supervisor at the branch;
the shift's journal; and who sees which sales and shifts."""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.modules.finance import periods
from app.modules.finance import service as finance
from app.modules.finance.models import FiscalPeriod, Journal, JournalLine
from app.modules.inventory.models import StockMove
from app.modules.pos import selling
from app.modules.pos.models import Sale, Shift
from app.modules.pos.selling import LineInput, PaymentInput, SaleInput
from tests.pos.conftest import Counter

pytestmark = pytest.mark.db

D = Decimal
COUNT_ZERO = {str(n): "0" for n in (1000, 500, 200, 100, 50, 20, 10, 5)}


def _open(c: Counter, who: str = "Femi", amount: str = "10000") -> uuid.UUID:
    return selling.open_shift(c.db, c.actor(who), c.till, opening_float=amount)


def _sale(
    c: Counter,
    lines: list[tuple[uuid.UUID, str]],
    payments: list[tuple[str, str, str]],
    *,
    who: str = "Femi",
    ref: str | None = None,
    customer: str = "",
) -> selling.Completed:
    return selling.complete_sale(
        c.db,
        c.actor(who),
        c.till,
        SaleInput(
            ref or str(uuid.uuid4()),
            customer,
            [LineInput(str(p), q) for p, q in lines],
            [
                PaymentInput(str(c.tender(kind)), amount, reference)
                for kind, amount, reference in payments
            ],
        ),
    )


def _count(cash: dict[int, int], coins: str = "0") -> dict[str, str]:
    return {**COUNT_ZERO, **{str(k): str(v) for k, v in cash.items()}, "coins": coins}


def _journal(c: Counter, shift: uuid.UUID) -> dict[str, tuple[Decimal, Decimal]]:
    row = c.db.get(Shift, shift)
    assert row is not None and row.journal_id
    lines = c.db.scalars(select(JournalLine).where(JournalLine.journal_id == row.journal_id)).all()
    codes = {a.id: a.code for a in finance.all_accounts(c.db)}
    out: dict[str, tuple[Decimal, Decimal]] = {}
    for line in lines:
        debit, credit = out.get(codes[line.account_id], (D(0), D(0)))
        out[codes[line.account_id]] = (debit + line.debit, credit + line.credit)
    assert sum(d for d, _ in out.values()) == sum(cr for _, cr in out.values())
    return out


def test_opening_a_shift(counter: Counter) -> None:
    c = counter
    with pytest.raises(ValidationFailed):
        _open(c, amount="lots")
    with pytest.raises(PermissionDenied):  # Efe works at Wuse
        _open(c, "Efe")
    with pytest.raises(PermissionDenied):  # Hauwa doesn't sell
        _open(c, "Hauwa")
    shift = _open(c)
    row = c.db.get(Shift, shift)
    assert row is not None and (row.status, row.opening_float) == ("open", D("10000.00"))
    assert row.business_day == clock.today()
    with pytest.raises(Conflict):  # one shift per till
        _open(c, "Dayo")
    other = c.shop.till("LAG-02")
    with pytest.raises(Conflict):  # and one per cashier
        selling.open_shift(c.db, c.actor("Femi"), other, opening_float="0")
    cards = selling.tills(c.db, c.actor("Femi"))
    assert [(t.register.code, t.mine) for t in cards] == [("LAG-01", True), ("LAG-02", False)]
    assert selling.tills(c.db, c.actor("Efe")) == []  # nothing at Wuse


def test_a_sale_with_vat_inside_stock_out_and_change(counter: Counter) -> None:
    c = counter
    _open(c)
    with pytest.raises(PermissionDenied):  # only the shift's cashier sells on it
        _sale(c, [(c.coke, "1")], [("cash", "500", "")], who="Dayo")
    done = _sale(
        c,
        [(c.coke, "2"), (c.packaging, "1"), (c.peak, "1")],
        [("card", "3000", "TRM 482913"), ("cash", "2000", "")],
    )
    assert done.number == "POS-000001" and done.change == D("600.00")
    sale = c.db.get(Sale, done.sale_id)
    assert sale is not None
    # 1,000 + 200 standard (VAT 7.5% inside: 83.72) and 3,200 exempt.
    assert (sale.total, sale.vat, sale.net, sale.paid) == (
        D("4400.00"),
        D("83.72"),
        D("4316.28"),
        D("5000.00"),
    )
    assert sale.cost == D("800.00") + D("2500.00")  # 2 Cokes at 400, 1 Peak at 2,500
    moves = c.db.scalars(select(StockMove).where(StockMove.source_id == sale.id)).all()
    assert sorted(m.quantity for m in moves) == [D("-2"), D("-1")]
    assert finance.link().on_hand(c.db, c.shop.items["Coca-Cola"]) == D(22)
    # Sent again (the till lost the answer): the same sale, nothing taken twice.
    again = _sale(c, [(c.coke, "2")], [("cash", "1000", "")], ref=str(sale.client_ref))
    assert again.repeated and again.sale_id == sale.id
    assert finance.link().on_hand(c.db, c.shop.items["Coca-Cola"]) == D(22)


def test_tenders_are_checked(counter: Counter) -> None:
    c = counter
    _open(c)
    cases = [
        ([("card", "500", "")], "reference"),
        ([("cash", "400", "")], "still to pay"),
        ([("card", "600", "TRM 1")], "Only cash gives change"),
        ([], "Take a payment first."),
    ]
    for payments, message in cases:
        with pytest.raises(ValidationFailed) as exc:
            _sale(c, [(c.coke, "1")], payments)
        assert message in " ".join((exc.value.field_errors or {}).values()), payments
    with pytest.raises(ValidationFailed):
        _sale(c, [(c.coke, "0")], [("cash", "500", "")])
    with pytest.raises(Conflict) as short, c.db.begin_nested():  # 24 on hand
        _sale(c, [(c.coke, "30")], [("cash", "15000", "")])
    assert "Not enough Coca-Cola 50cl in stock: 24 on hand" in short.value.message
    assert c.db.scalar(select(Sale.id)) is None


def test_customers_at_the_till(counter: Counter) -> None:
    c = counter
    _open(c)
    femi = c.actor("Femi")
    with pytest.raises(ValidationFailed) as exc:
        finance.quick_add_customer(c.db, femi, name="Amaka Okafor", phone="", email="")
    assert "customer_phone" in (exc.value.field_errors or {})
    amaka = finance.quick_add_customer(
        c.db, femi, name="Amaka  Okafor", phone="0803 123 4567", email="Amaka@Example.com"
    )
    assert (amaka.name, amaka.email) == ("Amaka Okafor", "amaka@example.com")
    assert [m.id for m in finance.search_customers(c.db, "0803")] == [amaka.id]
    done = _sale(c, [(c.packaging, "1")], [("cash", "200", "")], customer=str(amaka.id))
    assert selling.sale_view(c.db, femi, done.sale_id).customer == amaka


def test_a_count_with_no_difference_posts_at_once(counter: Counter) -> None:
    c = counter
    shift = _open(c)
    view = selling.shift_view(c.db, c.actor("Femi"), shift)
    assert view.can_count and not view.show_expected  # the count is blind
    _sale(c, [(c.coke, "2")], [("cash", "1000", "")])
    _sale(c, [(c.packaging, "1")], [("card", "200", "TRM 9")])
    # Float 10,000 + cash 1,000: 11 x 1,000.
    status = selling.submit_count(c.db, c.actor("Femi"), shift, _count({1000: 11}))
    assert status == "posted"
    row = c.db.get(Shift, shift)
    assert row is not None and (row.expected_cash, row.counted_cash) == (D("11000.00"),) * 2
    assert _journal(c, shift) == {
        "1030": (D("1000.00"), D(0)),  # counted less the float
        "1330": (D("200.00"), D(0)),
        "5100": (D("800.00"), D(0)),
        "1200": (D(0), D("800.00")),
        "4100": (D(0), D("1116.28")),
        "2200": (D(0), D("83.72")),  # 69.77 inside 1,000 and 13.95 inside 200
    }
    journal = c.db.get(Journal, row.journal_id)
    assert journal is not None and journal.source == "pos" and journal.status == "posted"
    assert journal.journal_date == row.business_day
    moves = c.db.scalars(select(StockMove).where(StockMove.source == "pos_order")).all()
    assert moves and all(m.journal_id == journal.id for m in moves)
    with pytest.raises(Conflict):
        _sale(c, [(c.coke, "1")], [("cash", "500", "")])  # the shift is over


def test_a_difference_waits_for_another_supervisor_at_the_branch(counter: Counter) -> None:
    c = counter
    shift = _open(c, "Dayo")  # a supervisor can sell too
    _sale(c, [(c.coke, "1")], [("cash", "500", "")], who="Dayo")
    with pytest.raises(PermissionDenied):
        selling.submit_count(c.db, c.actor("Femi"), shift, _count({1000: 10}))
    with pytest.raises(ValidationFailed):
        selling.submit_count(c.db, c.actor("Dayo"), shift, {**_count({}), "500": "two"})
    assert selling.submit_count(c.db, c.actor("Dayo"), shift, _count({1000: 10})) == "counted"
    row = c.db.get(Shift, shift)
    assert row is not None and (row.expected_cash, row.counted_cash) == (
        D("10500.00"),
        D("10000.00"),
    )
    with pytest.raises(PermissionDenied):  # not your own
        selling.approve(c.db, c.actor("Dayo"), shift, note="Cash went missing")
    with pytest.raises(PermissionDenied):  # Efe supervises Wuse
        selling.approve(c.db, c.actor("Efe"), shift, note="Cash went missing")
    assert not selling.shift_view(c.db, c.actor("Dayo"), shift).can_decide
    # Chi (POS Manager) works anywhere: sends it back once.
    selling.ask_recount(c.db, c.actor("Chi"), shift, note="Count the 500s again")
    assert selling.shift_view(c.db, c.actor("Dayo"), shift).can_count
    selling.submit_count(c.db, c.actor("Dayo"), shift, _count({1000: 10}, coins="100"))
    with pytest.raises(Conflict):
        selling.ask_recount(c.db, c.actor("Chi"), shift, note="Again")
    with pytest.raises(ValidationFailed):  # a difference needs a reason
        selling.approve(c.db, c.actor("Chi"), shift, note="")
    selling.approve(c.db, c.actor("Chi"), shift, note="₦400 short; Dayo to explain")
    lines = _journal(c, shift)
    assert lines["6920"] == (D("400.00"), D(0))  # short
    assert lines["1030"] == (D("100.00"), D(0))  # 10,100 counted less the 10,000 float
    row = c.db.get(Shift, shift)
    assert row is not None and row.status == "posted" and row.decided_by == c.actor("Chi").user_id


def test_a_closed_month_holds_the_shift(counter: Counter) -> None:
    c = counter
    shift = _open(c)
    _sale(c, [(c.packaging, "1")], [("cash", "200", "")])
    today = clock.today()
    period = c.db.scalars(
        select(FiscalPeriod).where(FiscalPeriod.start_date <= today, FiscalPeriod.end_date >= today)
    ).one()
    periods.close_period(c.db, c.actor("Bola"), period.id)
    assert (
        selling.submit_count(c.db, c.actor("Femi"), shift, _count({1000: 10}, "200")) == "counted"
    )
    with pytest.raises(Conflict):
        selling.approve(c.db, c.actor("Dayo"), shift, note="")
    row = c.db.get(Shift, shift)
    assert row is not None and row.status == "counted" and row.journal_id is None


def test_who_sees_sales_and_shifts(counter: Counter) -> None:
    c = counter
    shift = _open(c)
    done = _sale(c, [(c.packaging, "1")], [("cash", "200", "")])
    filters = selling.SaleFilters()
    assert [r.sale.number for r in selling.sales(c.db, c.actor("Femi"), filters)] == ["POS-000001"]
    assert [r.sale.number for r in selling.sales(c.db, c.actor("Dayo"), filters)] == ["POS-000001"]
    assert selling.sales(c.db, c.actor("Efe"), filters) == []  # Wuse's supervisor
    assert [r.sale.number for r in selling.sales(c.db, c.actor("Bola"), filters)] == ["POS-000001"]
    with pytest.raises(NotFound):
        selling.sale_view(c.db, c.actor("Efe"), done.sale_id)
    with pytest.raises(PermissionDenied):
        selling.sales(c.db, c.actor("Hauwa"), filters)
    rows = selling.shifts(c.db, c.actor("Dayo"))
    assert [(r.register, r.cashier, r.sales, r.takings) for r in rows] == [
        ("LAG-01", "Femi Test", 1, D("200.00"))
    ]
    assert selling.shift_view(c.db, c.actor("Dayo"), shift).show_expected
