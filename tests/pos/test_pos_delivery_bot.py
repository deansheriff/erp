"""Phase 15f (ADR 0037): delivery zones with a fee (VAT inside) and a minimum; delivery
and platform orders at the till; the restaurant bot's service account and key; its reads
and orders; and the till's incoming queue, where a cashier accepts (a transfer with its
reference, paid online with the Online tender, pay on collection as an open order) or
rejects with a reason the bot reads."""

import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity import service as identity
from app.identity.models import User
from app.modules.finance import service as finance
from app.modules.finance.models import JournalLine
from app.modules.pos import bot, delivery, orders, selling, setup
from app.modules.pos.models import BotOrder, Order, Payment, Sale, Shift, Tender
from app.modules.pos.refunds import LineBack, MoneyBack, RefundInput
from app.modules.pos.selling import LineInput, PaymentInput, SaleInput
from app.modules.pos.setup import BranchInput
from tests.pos.conftest import Counter

pytestmark = pytest.mark.db

D = Decimal
COUNT_ZERO = {str(n): "0" for n in (1000, 500, 200, 100, 50, 20, 10, 5)}


class Place:
    def __init__(self, c: Counter, zone: uuid.UUID, platform: uuid.UUID) -> None:
        self.c, self.zone, self.platform = c, zone, platform
        self.lekki = c.shop.branches["Lekki"]

    @property
    def db(self):  # type: ignore[no-untyped-def]
        return self.c.db

    def actor(self, who: str):  # type: ignore[no-untyped-def]
        return self.c.actor(who)

    def bot(self):  # type: ignore[no-untyped-def]
        user_id = bot.set_up(self.db, self.actor("Chi"))
        user = self.db.get(User, user_id)
        assert user is not None
        return self.c.shop.hr.people.actor(user)


def _lekki(c: Counter, *, hours: tuple[str, str] = ("00:01", "00:00")) -> None:
    setup.save_branch(
        c.db,
        c.actor("Chi"),
        c.shop.branches["Lekki"],
        BranchInput(
            True,
            str(c.shop.account("1030").id),
            [(True, *hours)] * 7,
            False,
            "10",
            ["dine_in"],
            True,
            "5",
            ["takeaway", "delivery"],
        ),
    )


@pytest.fixture()
def place(counter: Counter) -> Place:
    c = counter
    _lekki(c)  # open round the clock
    zone = delivery.save_zone(
        c.db,
        c.actor("Chi"),
        c.shop.branches["Lekki"],
        None,
        delivery.ZoneInput("Lekki Phase 1", "Admiralty Way", "1500", "2000", True),
    )
    platform = setup.save_tender(
        c.db,
        c.actor("Chi"),
        None,
        setup.TenderInput("Chowdeck", "platform", str(c.shop.account("1340").id), False, True),
    )
    selling.open_shift(c.db, c.actor("Femi"), c.till, opening_float="10000")
    return Place(c, zone, platform)


def _sell(p: Place, lines: list[LineInput], payments: list[PaymentInput], **extra: Any) -> Sale:
    done = selling.complete_sale(
        p.db,
        p.actor("Femi"),
        p.c.till,
        SaleInput(str(uuid.uuid4()), "", lines, payments, **extra),
    )
    sale = p.db.get(Sale, done.sale_id)
    assert sale is not None
    return sale


def _cash(p: Place, amount: str) -> list[PaymentInput]:
    return [PaymentInput(str(p.c.tender("cash")), amount)]


def test_zones_and_delivery_at_the_till(place: Place) -> None:
    p = place
    with pytest.raises(ValidationFailed) as exc:
        delivery.save_zone(
            p.db,
            p.actor("Chi"),
            p.lekki,
            None,
            delivery.ZoneInput("lekki phase 1", "", "-1", "", True),
        )
    assert set(exc.value.field_errors) == {"zone_name", "zone_fee"}
    with pytest.raises(PermissionDenied):
        delivery.save_zone(
            p.db, p.actor("Femi"), p.lekki, None, delivery.ZoneInput("VI", "", "1", "", True)
        )

    coke = [LineInput(str(p.c.coke), "5")]
    where = {"zone_id": str(p.zone), "delivery_address": "12 Admiralty Way"}
    with pytest.raises(ValidationFailed) as exc:  # below the minimum
        _sell(p, [LineInput(str(p.c.coke), "2")], _cash(p, "5000"), order_type="delivery", **where)
    assert "at least ₦2,000.00" in exc.value.field_errors["zone_id"]
    with pytest.raises(ValidationFailed):  # no address
        _sell(p, coke, _cash(p, "5000"), order_type="delivery", zone_id=str(p.zone))

    amaka = finance.quick_add_customer(
        p.db, p.actor("Femi"), name="Amaka Okafor", phone="0803 555 0142", email=""
    )
    sale = _sell(
        p, coke, _cash(p, "5000"), order_type="delivery", contact_phone="+234 803 555 0142", **where
    )
    rate = finance.vat_rate_on(p.db, clock.today())
    assert rate is not None
    assert (sale.delivery_fee, sale.consumption_tax, sale.total) == (
        D("1500.00"),
        D("125.00"),
        D("4125.00"),
    )
    assert sale.delivery_fee_vat == selling.common.vat_in(D("1500.00"), rate)
    assert sale.net + sale.vat == sale.total
    assert sale.customer_id == amaka.id  # matched by phone, not created
    assert sale.zone_id == p.zone and sale.delivery_address == "12 Admiralty Way"

    from app.modules.pos import refunds

    line = selling.sale_view(p.db, p.actor("Femi"), sale.id).lines[0]
    back = refunds.check(
        p.db,
        p.actor("Femi"),
        sale.id,
        [LineBack(str(line.id), "1", restock=True)],
        [MoneyBack(str(p.c.tender("cash")), "825.00")],
    )
    assert back == D("825.00")  # 500 + 300 of the fee + 25 consumption tax

    shift = selling.my_shift(p.db, p.actor("Femi"))
    assert shift is not None
    _, _, expected = selling.cash_figures(p.db, shift)
    notes = int(expected // 5) * 5
    selling.submit_count(
        p.db,
        p.actor("Femi"),
        shift.id,
        {**COUNT_ZERO, "5": str(notes // 5), "coins": f"{expected - notes:.2f}"},
    )
    posted = p.db.get(Shift, shift.id)
    assert posted is not None and posted.journal_id
    codes = {a.id: a.code for a in finance.all_accounts(p.db)}
    credit = sum(
        (
            x.credit - x.debit
            for x in p.db.scalars(
                select(JournalLine).where(JournalLine.journal_id == posted.journal_id)
            )
            if codes[x.account_id] == "4310"
        ),
        D(0),
    )
    assert credit == D("1500.00") - sale.delivery_fee_vat


def test_platform_orders(place: Place) -> None:
    p = place
    chowdeck = [PaymentInput(str(p.platform), "1000.00", "CHW-77812")]
    with pytest.raises(ValidationFailed):  # the platform's order number
        _sell(p, [LineInput(str(p.c.coke), "2")], chowdeck, order_type="platform")
    with pytest.raises(ValidationFailed) as exc:  # paid by the platform, not cash
        _sell(
            p,
            [LineInput(str(p.c.coke), "2")],
            _cash(p, "1000"),
            order_type="platform",
            platform_ref="CHW-77812",
        )
    assert "platform's tender" in exc.value.field_errors["payments"]
    with pytest.raises(ValidationFailed):  # and a platform tender only for platform orders
        _sell(p, [LineInput(str(p.c.coke), "2")], chowdeck)
    sale = _sell(
        p,
        [LineInput(str(p.c.coke), "2")],
        chowdeck,
        order_type="platform",
        platform_ref="CHW-77812",
    )
    assert (
        sale.platform_ref == "CHW-77812"
        and sale.consumption_tax == 0
        and sale.total == D("1000.00")
    )


def test_the_bot_reads_and_sends(place: Place) -> None:
    p = place
    robot = p.bot()
    assert bot.set_up(p.db, p.actor("Chi")) == robot.user_id  # once
    service_user = p.db.get(User, robot.user_id)
    assert service_user is not None and identity.is_service_account(service_user)
    raw = bot.new_key(p.db, p.actor("Chi"))
    resolved = identity.resolve_api_key(p.db, raw)
    assert resolved is not None and resolved.user_id == robot.user_id and resolved.via == "api_key"
    with pytest.raises(PermissionDenied):
        bot.new_key(p.db, p.actor("Femi"))

    [lekki] = [b for b in bot.branches(p.db, robot) if b["id"] == str(p.lekki)]
    assert lekki["open_now"] and lekki["restaurant"]
    menu = bot.menu(p.db, robot, p.lekki)
    assert {x["name"]: x["available"] for x in menu["products"]}["Coca-Cola 50cl"] is True
    assert bot.zones(p.db, robot, p.lekki)[0]["fee"] == "1500.00"
    with pytest.raises(PermissionDenied):
        bot.menu(p.db, p.actor("Femi"), p.lekki)

    body: dict[str, Any] = {
        "id": "chat-1",
        "branch_id": str(p.lekki),
        "type": "delivery",
        "zone_id": str(p.zone),
        "address": "12 Admiralty Way",
        "customer_name": "Ngozi Okafor",
        "phone": "0803 555 0199",
        "lines": [{"product_id": str(p.c.coke), "quantity": "5"}],
        "payment": "collection",
    }
    with pytest.raises(ValidationFailed) as exc:  # delivery is paid first
        bot.send(p.db, robot, body)
    assert "transfer or online" in exc.value.field_errors["payment"]
    with pytest.raises(ValidationFailed):  # below the zone's minimum
        bot.send(
            p.db,
            robot,
            {
                **body,
                "payment": "transfer",
                "lines": [{"product_id": str(p.c.coke), "quantity": "1"}],
            },
        )
    with pytest.raises(ValidationFailed):  # online needs its reference
        bot.send(p.db, robot, {**body, "payment": "online"})
    sent = bot.send(p.db, robot, {**body, "payment": "transfer"})
    assert sent.order.number == "BOT-00001" and sent.quote.total == D("4125.00")
    assert sent.order.customer_id is None  # nobody has that phone, and none is created
    again = bot.send(p.db, robot, {**body, "payment": "transfer"})
    assert again.repeated and again.order.id == sent.order.id
    assert bot.order_status(p.db, robot, "chat-1")["status"] == "incoming"

    _lekki(p.c, hours=("06:00", "06:01"))  # closed now (almost always)
    if not delivery.is_open(p.db, p.lekki):
        with pytest.raises(Conflict):
            bot.send(p.db, robot, {**body, "id": "chat-2", "payment": "transfer"})


def test_the_incoming_queue(place: Place) -> None:
    p = place
    robot = p.bot()
    base: dict[str, Any] = {
        "branch_id": str(p.lekki),
        "customer_name": "Ngozi Okafor",
        "phone": "0803 555 0199",
        "lines": [{"product_id": str(p.c.coke), "quantity": "4", "note": "cold"}],
    }
    transfer = bot.send(
        p.db,
        robot,
        {
            **base,
            "id": "t",
            "type": "delivery",
            "zone_id": str(p.zone),
            "address": "12 Admiralty Way",
            "payment": "transfer",
        },
    ).order
    online = bot.send(
        p.db,
        robot,
        {**base, "id": "o", "type": "takeaway", "payment": "online", "payment_ref": "PSK_8812"},
    ).order
    collect = bot.send(
        p.db, robot, {**base, "id": "c", "type": "takeaway", "payment": "collection"}
    ).order
    rejected = bot.send(
        p.db, robot, {**base, "id": "r", "type": "takeaway", "payment": "collection"}
    ).order

    rows, accepted = bot.queue(p.db, p.actor("Femi"), p.c.till)
    assert {r.order.number for r in rows} == {
        transfer.number,
        online.number,
        collect.number,
        rejected.number,
    }
    assert accepted == []
    with pytest.raises(Conflict):  # a cashier on an open shift on this till
        bot.queue(p.db, p.actor("Chi"), p.c.till)

    with pytest.raises(ValidationFailed):
        bot.accept(p.db, p.actor("Femi"), p.c.till, transfer.id)  # the transfer's reference
    bot.accept(p.db, p.actor("Femi"), p.c.till, transfer.id, reference="NIP/20261205/004819")
    sale = p.db.get(Sale, transfer.sale_id)
    assert sale is not None and sale.total == D("3600.00")  # 2,000 + 1,500 fee + 100 tax
    [paid] = p.db.scalars(select(Payment).where(Payment.sale_id == sale.id)).all()
    assert paid.kind == "transfer" and paid.reference == "NIP/20261205/004819"
    assert bot.order_status(p.db, robot, "t")["status"] == "completed"  # nothing to cook
    with pytest.raises(Conflict):
        bot.accept(p.db, p.actor("Femi"), p.c.till, transfer.id, reference="again")

    bot.accept(p.db, p.actor("Femi"), p.c.till, online.id)
    online_sale = p.db.get(Sale, online.sale_id)
    assert online_sale is not None
    tender = p.db.scalars(
        select(Tender)
        .join(Payment, Payment.tender_id == Tender.id)
        .where(Payment.sale_id == online_sale.id)
    ).one()
    assert tender.kind == "online" and tender.name == "Online payment"

    bot.accept(p.db, p.actor("Femi"), p.c.till, collect.id)  # paid when collected
    assert collect.sale_id is None and collect.order_id
    [tab] = orders.till_tabs(p.db, p.lekki)
    assert tab.order.id == collect.order_id and tab.order.name == "Ngozi Okafor"
    assert bot.order_status(p.db, robot, "c")["status"] == "accepted"
    selling.complete_sale(
        p.db,
        p.actor("Femi"),
        p.c.till,
        SaleInput(str(uuid.uuid4()), "", [], _cash(p, "3000"), order_id=str(collect.order_id)),
    )
    assert p.db.get(Order, collect.order_id).status == "paid"
    assert bot.order_status(p.db, robot, "c")["status"] == "completed"

    with pytest.raises(ValidationFailed):
        bot.reject(p.db, p.actor("Femi"), p.c.till, rejected.id, reason="")
    bot.reject(p.db, p.actor("Femi"), p.c.till, rejected.id, reason="We've run out of Coke")
    status = bot.order_status(p.db, robot, "r")
    assert status["status"] == "rejected" and status["reason"] == "We've run out of Coke"
    _, accepted = bot.queue(p.db, p.actor("Femi"), p.c.till)
    assert len(accepted) == 3
    with pytest.raises(PermissionDenied):  # only the bot reads its orders
        bot.order_status(p.db, p.actor("Chi"), "r")
    with pytest.raises(NotFound):
        bot.order_status(p.db, robot, "no-such-order")
    assert p.db.get(BotOrder, rejected.id).decided_by == p.actor("Femi").user_id


def test_refunds_of_a_partial_delivery(place: Place) -> None:
    p = place
    sale = _sell(
        p,
        [LineInput(str(p.c.coke), "4")],
        _cash(p, "4000"),
        order_type="delivery",
        zone_id=str(p.zone),
        delivery_address="12 Admiralty Way",
    )
    lines = selling.sale_view(p.db, p.actor("Femi"), sale.id).lines
    from app.modules.pos import approvals, pins, refunds

    pins.set_pin(p.db, p.actor("Dayo"), pin="2580", again="2580")
    answer = approvals.request(
        p.db,
        p.actor("Femi"),
        p.c.till,
        approvals.Ask("refund", str(p.actor("Dayo").user_id), "2580", reason="Wrong order"),
    )
    whole = refunds.refund(
        p.db,
        p.actor("Femi"),
        sale.id,
        RefundInput(
            [LineBack(str(lines[0].id), "4", restock=True)],
            [MoneyBack(str(p.c.tender("cash")), f"{sale.total:.2f}")],
            str(answer.approval_id),
        ),
    )
    assert (whole.delivery_fee, whole.total) == (D("1500.00"), sale.total)
