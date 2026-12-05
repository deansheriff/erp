"""Phase 15c (ADR 0037): supervisors' PIN approvals at the till (never their own, only at
their branch, wrong PINs logged); discounts, price overrides and sale discounts with VAT
worked out on what is charged; loyalty points earned, redeemed oldest first and expired;
refunds by the original tenders with stock and points coming back and the shift journal
reversing them; and text receipts through the SMS outbox."""

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.errors import Conflict, PermissionDenied, ValidationFailed
from app.modules.finance import service as finance
from app.modules.pos import approvals, loyalty, pins, receipts, refunds, selling
from app.modules.pos.approvals import Ask
from app.modules.pos.models import Approval, LoyaltyEntry, Sale, SaleLine, Shift
from app.modules.pos.refunds import LineBack, MoneyBack, RefundInput
from app.modules.pos.selling import LineInput, PaymentInput, SaleInput
from app.sms import service as sms
from app.sms.models import SmsOutbox
from tests.pos.conftest import Counter

pytestmark = pytest.mark.db

D = Decimal


@pytest.fixture()
def till(counter: Counter) -> Counter:
    """The counter with Femi's shift open (float ₦10,000) and PINs for Dayo and Efe."""
    pins.set_pin(counter.db, counter.actor("Dayo"), pin="2580", again="2580")
    pins.set_pin(counter.db, counter.actor("Efe"), pin="7391", again="7391")
    selling.open_shift(counter.db, counter.actor("Femi"), counter.till, opening_float="10000")
    return counter


def _ask(
    c: Counter, kind: str, *, who: str = "Dayo", pin: str = "2580", **spec: str
) -> approvals.Answer:
    return approvals.request(
        c.db,
        c.actor("Femi"),
        c.till,
        Ask(kind, str(c.actor(who).user_id), pin, **spec),
    )


def _sell(c: Counter, lines: list[LineInput], cash: str, **extra: str) -> Sale:
    done = selling.complete_sale(
        c.db,
        c.actor("Femi"),
        c.till,
        SaleInput(
            str(uuid.uuid4()),
            extra.pop("customer", ""),
            lines,
            [PaymentInput(str(c.tender("cash")), cash)],
            **extra,
        ),
    )
    sale = c.db.get(Sale, done.sale_id)
    assert sale is not None
    return sale


def _lines(c: Counter, sale: Sale) -> list[SaleLine]:
    return list(
        c.db.scalars(
            select(SaleLine).where(SaleLine.sale_id == sale.id).order_by(SaleLine.position)
        )
    )


def test_asking_a_supervisor(till: Counter) -> None:
    c = till
    with pytest.raises(ValidationFailed):  # a discount needs its size
        _ask(c, "line_discount", product_id=str(c.coke))
    assert _ask(
        c, "line_discount", who="Femi", product_id=str(c.coke), basis="percent", value="10"
    ).message == ("Another supervisor approves this, not you.")
    assert _ask(
        c,
        "line_discount",
        who="Efe",
        pin="7391",
        product_id=str(c.coke),
        basis="percent",
        value="10",
    ).message == ("That supervisor approves at another branch.")
    wrong = _ask(
        c, "line_discount", pin="0000", product_id=str(c.coke), basis="percent", value="10"
    )
    assert wrong.message == "Wrong PIN." and not wrong.ok
    logged = c.db.scalars(select(Approval).where(Approval.kind == "wrong_pin")).one()
    assert logged.approved_by == c.actor("Dayo").user_id
    ok = _ask(c, "line_discount", product_id=str(c.coke), basis="percent", value="10")
    assert ok.ok
    names = [
        n
        for _, n in approvals.supervisors(
            c.db, c.shop.branches["Lekki"], not_user=c.actor("Femi").user_id
        )
    ]
    assert names == ["Dayo Test"]  # Efe works at Wuse


def test_discounts_and_overrides_change_the_vat(till: Counter) -> None:
    c = till
    line = _ask(c, "line_discount", product_id=str(c.coke), basis="percent", value="10")
    override = _ask(c, "price_override", product_id=str(c.packaging), value="150")
    sale = _sell(
        c,
        [
            LineInput(str(c.coke), "2", discount_approval=str(line.approval_id)),
            LineInput(str(c.packaging), "1", override_approval=str(override.approval_id)),
        ],
        "1100",
    )
    coke, packaging = _lines(c, sale)
    assert (coke.list_price, coke.amount, coke.discount) == (D("500.00"), D("900.00"), D("100.00"))
    assert (packaging.unit_price, packaging.amount, packaging.discount) == (
        D("150.00"),
        D("150.00"),
        D("50.00"),
    )
    assert coke.vat == D("62.79") and sale.total == D("1050.00") and sale.discount == D("150.00")
    used = c.db.get(Approval, line.approval_id)
    assert used is not None and used.sale_id == sale.id and used.amount == D("100.00")
    with pytest.raises(PermissionDenied):  # an approval is used once
        _sell(c, [LineInput(str(c.coke), "1", discount_approval=str(line.approval_id))], "500")
    whole = _ask(c, "sale_discount", basis="amount", value="300")
    sale = _sell(
        c,
        [LineInput(str(c.coke), "1"), LineInput(str(c.packaging), "1")],
        "400",
        sale_discount_approval=str(whole.approval_id),
    )
    coke, packaging = _lines(c, sale)
    # ₦300 off ₦700, in proportion: 214.29 off the Coke, 85.71 off the packaging.
    assert (coke.amount, packaging.amount, sale.total) == (D("285.71"), D("114.29"), D("400.00"))


def test_loyalty_points_earned_redeemed_and_expired(till: Counter) -> None:
    c = till
    amaka = finance.quick_add_customer(
        c.db, c.actor("Femi"), name="Amaka Okafor", phone="08031234567", email=""
    )
    first = _sell(c, [LineInput(str(c.peak), "1")], "3200", customer=str(amaka.id))
    assert first.points_earned == 32 and loyalty.balance(c.db, amaka.id) == 32
    with pytest.raises(ValidationFailed):
        _sell(c, [LineInput(str(c.coke), "1")], "500", customer=str(amaka.id), redeem_points="40")
    second = _sell(
        c, [LineInput(str(c.coke), "1")], "480", customer=str(amaka.id), redeem_points="20"
    )
    assert (second.total, second.points_redeemed, second.points_earned) == (D("480.00"), 20, 4)
    assert loyalty.balance(c.db, amaka.id) == 16  # 32 - 20 + 4
    log = c.db.scalars(select(Approval).where(Approval.kind == "loyalty")).one()
    assert (log.amount, log.approved_by) == (D("20.00"), None)
    standing = loyalty.standing(c.db, amaka.id)
    assert standing.next_expiry is not None and standing.next_expiry[0] == 16  # both earned today
    expired = loyalty.expire(c.db, standing.next_expiry[1] + timedelta(days=1))
    assert expired == 16 and loyalty.balance(c.db, amaka.id) == 0
    kinds = c.db.scalars(
        select(LoyaltyEntry.kind).where(LoyaltyEntry.customer_id == amaka.id)
    ).all()
    assert sorted(kinds) == ["earn", "earn", "expire", "expire", "redeem"]


def test_refunds_go_back_by_the_tenders_with_stock_and_points(till: Counter) -> None:
    c = till
    amaka = finance.quick_add_customer(
        c.db, c.actor("Femi"), name="Amaka Okafor", phone="08031234567", email=""
    )
    done = selling.complete_sale(
        c.db,
        c.actor("Femi"),
        c.till,
        SaleInput(
            str(uuid.uuid4()),
            str(amaka.id),
            [LineInput(str(c.coke), "2"), LineInput(str(c.packaging), "1")],
            [
                PaymentInput(str(c.tender("card")), "1000", "TRM 1"),
                PaymentInput(str(c.tender("cash")), "500"),
            ],
        ),
    )
    sale = c.db.get(Sale, done.sale_id)
    assert sale is not None and sale.change_given == D("300.00") and sale.points_earned == 12
    coke, packaging = _lines(c, sale)
    held = finance.link().on_hand(c.db, c.shop.items["Coca-Cola"])
    can = refunds.refundable(c.db, sale)
    assert [(t.tender.kind, t.left) for t in can.tenders] == [
        ("cash", D("200.00")),
        ("card", D("1000.00")),
    ]

    with pytest.raises(ValidationFailed):  # a refund needs a reason
        _ask(c, "refund")
    ok = _ask(c, "refund", reason="One Coke was flat")
    data = RefundInput(
        [LineBack(str(coke.id), "1", restock=True)],
        [MoneyBack(str(c.tender("card")), "500", "")],
        str(ok.approval_id),
    )
    with pytest.raises(ValidationFailed) as exc:  # card needs its reference
        refunds.refund(c.db, c.actor("Femi"), sale.id, data)
    assert "reference" in " ".join((exc.value.field_errors or {}).values())
    data = RefundInput(
        data.lines, [MoneyBack(str(c.tender("card")), "500", "TRM R1")], data.approval_id
    )
    first = refunds.refund(c.db, c.actor("Femi"), sale.id, data)
    assert (first.number, first.total, first.cost_back, first.points_back) == (
        "RF-00001",
        D("500.00"),
        D("400.00"),
        5,
    )
    assert finance.link().on_hand(c.db, c.shop.items["Coca-Cola"]) == held + 1
    assert sale.status == "part_refunded" and loyalty.balance(c.db, amaka.id) == 7

    again = _ask(c, "refund", reason="The rest came back")
    with pytest.raises(ValidationFailed):  # cash can't give back more than was kept
        refunds.refund(
            c.db,
            c.actor("Femi"),
            sale.id,
            RefundInput(
                [LineBack(str(coke.id), "1", restock=False), LineBack(str(packaging.id), "1")],
                [MoneyBack(str(c.tender("cash")), "700")],
                str(again.approval_id),
            ),
        )
    refunds.refund(
        c.db,
        c.actor("Femi"),
        sale.id,
        RefundInput(
            [LineBack(str(coke.id), "1", restock=False), LineBack(str(packaging.id), "1")],
            [
                MoneyBack(str(c.tender("cash")), "200"),
                MoneyBack(str(c.tender("card")), "500", "TRM R2"),
            ],
            str(again.approval_id),
        ),
    )
    assert sale.status == "refunded" and sale.refunded == D("1200.00")
    with pytest.raises(Conflict):
        refunds.refund(c.db, c.actor("Femi"), sale.id, data)

    shift = selling.my_shift(c.db, c.actor("Femi"))
    assert shift is not None
    # Float 10,000 + cash 500 - change 300 - cash refunded 200.
    assert selling.cash_figures(c.db, shift)[2] == D("10000.00")
    assert selling.submit_count(c.db, c.actor("Femi"), shift.id, {"1000": "10"}) == "posted"
    lines = {
        x.code: (x.debit, x.credit) for x in selling.journal_lines(c.db, c.db.get(Shift, shift.id))
    }
    assert "4100" not in lines and "2200" not in lines  # sold and refunded in full
    assert lines == {
        "5100": (D("400.00"), D(0)),
        "1200": (D(0), D("400.00")),
    }  # one Coke not restocked


def test_text_receipts_go_through_the_outbox(till: Counter) -> None:
    c = till
    sale = _sell(c, [LineInput(str(c.packaging), "1")], "200")
    assert sms.normalise("0803 123 4567") == "+2348031234567"
    assert sms.normalise("+234 805 987 6543") == "+2348059876543"
    assert sms.normalise("12345") is None
    with pytest.raises(ValidationFailed):
        receipts.text(c.db, c.actor("Femi"), sale.id, to="12345")
    assert receipts.text(c.db, c.actor("Femi"), sale.id, to="0803 123 4567") == "+2348031234567"
    row = c.db.scalars(select(SmsOutbox)).one()
    assert row.status == "queued" and row.reference == sale.number and "NGN 200.00" in row.body
    assert sms.send_queued(c.db) == 1 and row.status == "logged"
