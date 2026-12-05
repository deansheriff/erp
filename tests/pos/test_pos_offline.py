"""Phase 15e (ADR 0037): sales a till kept offline. They take the prices the till charged,
VAT at the rate on the day they were sold, and flag prices that differ from today's;
stock that wasn't there is listed short; a resend returns the same sale; one older than
the limit, or that doesn't add up, waits for a POS Manager, who accepts it onto the
till's open shift, marked late, or rejects it; and a sale whose shift has closed joins
the till's open shift."""

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.modules.pos import common, offline, selling, setup
from app.modules.pos.models import OfflineSale, Sale, SaleLine, Shift, Shortfall, Tender
from app.modules.pos.setup import SettingsInput
from tests.pos.conftest import Counter

pytestmark = pytest.mark.db

D = Decimal
COUNT_ZERO = {str(n): "0" for n in (1000, 500, 200, 100, 50, 20, 10, 5)}


@pytest.fixture()
def till(counter: Counter) -> Counter:
    selling.open_shift(counter.db, counter.actor("Femi"), counter.till, opening_float="10000")
    return counter


def _shift(c: Counter) -> uuid.UUID:
    shift = selling.my_shift(c.db, c.actor("Femi"))
    assert shift is not None
    return shift.id


def _payload(
    c: Counter, *, hours_ago: float = 1, lines: Any = None, cash: str = "2000", **extra: Any
) -> dict[str, Any]:
    return {
        "client_ref": str(uuid.uuid4()),
        "till_ref": "LAG-01-0001",
        "shift_id": str(_shift(c)),
        "sold_at": (clock.now() - timedelta(hours=hours_ago)).isoformat(),
        "order_type": "counter",
        "lines": lines
        if lines is not None
        else [{"product_id": str(c.coke), "quantity": "2", "price": "450.00"}],
        "service_charge": "0.00",
        "consumption_tax": "0.00",
        "payments": [{"tender_id": str(c.tender("cash")), "amount": cash, "reference": ""}],
        **extra,
    }


def test_an_offline_sale_takes_the_tills_prices(till: Counter) -> None:
    c = till
    body = _payload(c)
    got = offline.receive(c.db, c.actor("Femi"), c.till, body)
    assert got.held is None and got.number == "POS-000001" and not got.late
    sale = c.db.get(Sale, got.sale_id)
    assert sale is not None
    assert (sale.offline, sale.till_ref, sale.total, sale.change_given) == (
        True,
        "LAG-01-0001",
        D("900.00"),
        D("1100.00"),
    )
    assert sale.sold_at.isoformat()[:16] == body["sold_at"][:16]  # the till's clock
    [line] = c.db.scalars(select(SaleLine).where(SaleLine.sale_id == sale.id)).all()
    assert line.unit_price == D("450.00") and line.price_now == D("500.00")  # flagged
    assert sale.cost == D("800.00") and sale.shift_id == _shift(c)
    again = offline.receive(c.db, c.actor("Femi"), c.till, body)  # a resend
    assert again.sale_id == got.sale_id
    _, _, expected = selling.cash_figures(c.db, c.db.get(Shift, _shift(c)))
    assert expected == D("10000") + D("900.00")


def test_stock_that_wasnt_there_is_listed_short(till: Counter) -> None:
    c = till
    got = offline.receive(
        c.db,
        c.actor("Femi"),
        c.till,
        _payload(
            c,
            lines=[{"product_id": str(c.peak), "quantity": "3", "price": "3200.00"}],
            cash="9600",
        ),
    )
    assert got.number and got.held is None  # it happened, so it completes
    [short] = c.db.scalars(select(Shortfall).where(Shortfall.sale_id == got.sale_id)).all()
    assert short.quantity == D(1) and short.item_id == c.shop.items["Peak"]
    sale = c.db.get(Sale, got.sale_id)
    assert sale is not None and sale.cost == D("5000.00")  # the two tins there were


def test_late_and_broken_sales_wait_for_a_pos_manager(till: Counter) -> None:
    c = till
    late = offline.receive(c.db, c.actor("Femi"), c.till, _payload(c, hours_ago=30))
    assert late.sale_id is None and "30 hours, longer than 24" in (late.held or "")
    short_paid = offline.receive(c.db, c.actor("Femi"), c.till, _payload(c, cash="500"))
    assert "still to pay" in (short_paid.held or "")
    card = c.db.scalars(select(Tender).where(Tender.kind == "card")).one()
    setup.save_tender(
        c.db,
        c.actor("Chi"),
        card.id,
        setup.TenderInput("Card", "card", str(card.account_id), False, True),
    )
    not_offline = offline.receive(
        c.db,
        c.actor("Femi"),
        c.till,
        _payload(c, payments=[{"tender_id": str(card.id), "amount": "900", "reference": "T1"}]),
    )
    assert "isn't allowed offline" in (not_offline.held or "")

    rows, summary = offline.held(c.db, c.actor("Chi"))
    assert summary.waiting == 3 and summary.changed == 3  # all charged ₦450 a coke
    row = next(r for r in rows if r.held.id and "30 hours" in r.held.why)
    assert row.lines[0].till_price == D("450.00") and row.lines[0].price_now == D("500.00")
    assert row.joins and "marked late" in row.joins
    with pytest.raises(PermissionDenied):
        offline.held(c.db, c.actor("Femi"))
    with pytest.raises(ValidationFailed):
        offline.accept(c.db, c.actor("Chi"), row.held.id, reason="ok")
    sale = offline.accept(c.db, c.actor("Chi"), row.held.id, reason="Network was down all weekend")
    assert sale.late and sale.offline and sale.shift_id == _shift(c)
    assert sale.cashier_id == c.actor("Femi").user_id
    with pytest.raises(Conflict):
        offline.reject(c.db, c.actor("Chi"), row.held.id, reason="Too late now")
    again = offline.receive(c.db, c.actor("Femi"), c.till, row.held.payload)  # the till resends
    assert again.sale_id == sale.id

    broken = next(r for r in rows if "still to pay" in r.held.why)
    with pytest.raises(ValidationFailed):  # it still doesn't add up
        offline.accept(c.db, c.actor("Chi"), broken.held.id, reason="Try to record it")
    offline.reject(c.db, c.actor("Chi"), broken.held.id, reason="Customer paid the rest by hand")
    assert c.db.get(OfflineSale, broken.held.id).status == "rejected"
    _, summary = offline.held(c.db, c.actor("Chi"))
    assert summary.waiting == 1


def test_a_sale_whose_shift_closed_joins_the_open_one(till: Counter) -> None:
    c = till
    first = _shift(c)
    body = _payload(c)  # made offline on the first shift
    _, _, expected = selling.cash_figures(c.db, c.db.get(Shift, first))
    selling.submit_count(c.db, c.actor("Femi"), first, {**COUNT_ZERO, "1000": "10"})
    assert c.db.get(Shift, first).status == "posted"
    with pytest.raises(Conflict):  # the queue waits for an open shift
        offline.receive(c.db, c.actor("Femi"), c.till, body)
    selling.open_shift(c.db, c.actor("Femi"), c.till, opening_float="5000")
    got = offline.receive(c.db, c.actor("Femi"), c.till, body)
    sale = c.db.get(Sale, got.sale_id)
    assert got.late and sale is not None and sale.shift_id == _shift(c) != first
    assert expected == D("10000")


def test_only_the_cashier_sends_their_sales(till: Counter) -> None:
    c = till
    with pytest.raises(PermissionDenied):
        offline.receive(c.db, c.actor("Dayo"), c.till, _payload(c))
    with pytest.raises(NotFound):
        offline.receive(
            c.db, c.actor("Femi"), c.till, {**_payload(c), "shift_id": str(uuid.uuid4())}
        )
    with pytest.raises(ValidationFailed):
        offline.receive(c.db, c.actor("Femi"), c.till, {**_payload(c), "sold_at": "yesterday"})


def test_the_late_limit_is_a_setting(till: Counter) -> None:
    c = till
    row = common.settings(c.db)

    def save(hours: str) -> None:
        setup.save_settings(
            c.db,
            c.actor("Chi"),
            SettingsInput(
                str(row.service_charge_account_id),
                str(row.consumption_tax_account_id),
                str(row.delivery_fee_account_id),
                str(row.over_short_account_id),
                "",
                "5",
                "15",
                hours,
            ),
        )

    with pytest.raises(ValidationFailed):
        save("73")
    save("2")
    held = offline.receive(c.db, c.actor("Femi"), c.till, _payload(c, hours_ago=3))
    assert "longer than 2" in (held.held or "")
