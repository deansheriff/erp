"""Phase 15d (ADR 0037): the restaurant. Stations, tables, modifier groups and recipes; a
tab from the floor to the kitchen to the till, with rounds, the bill and the charges on
top; voids of what went to the kitchen with a supervisor's PIN; quick takeaway sales
that still reach the kitchen; recipe stock taken as far as it goes with the rest listed
short and resolved later; and refunds and the shift journal carrying the charges."""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.models import User
from app.modules.finance import service as finance
from app.modules.finance.models import JournalLine
from app.modules.hr.models import Employee
from app.modules.inventory.models import Item, ItemCategory, Unit
from app.modules.pos import (
    approvals,
    catalogue,
    common,
    kitchen,
    orders,
    pins,
    receipts,
    refunds,
    restaurant,
    selling,
    setup,
    shortfalls,
)
from app.modules.pos.catalogue import ProductInput
from app.modules.pos.models import (
    Approval,
    KitchenTicket,
    Modifier,
    Order,
    OrderLine,
    Sale,
    SaleLine,
    Shift,
    Shortfall,
    Station,
)
from app.modules.pos.refunds import LineBack, MoneyBack, RefundInput
from app.modules.pos.restaurant import GroupInput, MenuInput, ModifierInput, RecipeInput
from app.modules.pos.selling import LineInput, PaymentInput, SaleInput
from app.modules.pos.setup import BranchInput
from tests.pos.conftest import Counter

pytestmark = pytest.mark.db

D = Decimal
COUNT_ZERO = {str(n): "0" for n in (1000, 500, 200, 100, 50, 20, 10, 5)}


class Kitchen:
    """The Lekki counter as a restaurant: service charge 10% on dine-in, consumption tax 5%
    on dine-in and takeaway; Gbenga waits at Lekki and Hauwa cooks there; Jollof rice is a
    recipe (a quarter of rice a portion) with a Protein choice (chicken adds a piece of
    chicken) and Extras; Femi's shift is open."""

    def __init__(self, c: Counter) -> None:
        self.c = c
        self.items: dict[str, uuid.UUID] = {}
        self.kitchen = c.db.scalars(select(Station.id).where(Station.name == "Kitchen")).one()

    @property
    def db(self):  # type: ignore[no-untyped-def]
        return self.c.db

    def actor(self, who: str):  # type: ignore[no-untyped-def]
        return self.c.actor(who)

    def modifier(self, name: str) -> str:
        return str(self.db.scalars(select(Modifier.id).where(Modifier.name == name)).one())


def _give(c: Counter, who: str, template: str, branch: str | None = "Lekki") -> None:
    hr = c.shop.hr
    user = c.db.get(User, hr.org.users[who])
    assert user is not None
    hr.people.give(user, template)
    if branch:
        employee = c.db.get(Employee, hr.org.employees[who])
        employee.branch_id = c.shop.branches[branch]
        c.db.flush()


def _item(c: Counter, code: str, name: str) -> uuid.UUID:
    category = c.db.scalars(select(ItemCategory.id)).first()
    unit = c.db.scalars(select(Unit.id).where(Unit.code == "EA")).one()
    row = Item(code=code, name=name, category_id=category, unit_id=unit)
    c.db.add(row)
    c.db.flush()
    c.shop.items[name.split(maxsplit=1)[0]] = row.id
    return row.id


@pytest.fixture()
def place(counter: Counter) -> Kitchen:
    c = counter
    chi = c.actor("Chi")
    setup.save_branch(
        c.db,
        chi,
        c.shop.branches["Lekki"],
        BranchInput(
            True,
            str(c.shop.account("1030").id),
            [(True, "08:00", "22:00")] * 7,
            True,
            "10",
            ["dine_in"],
            True,
            "5",
            ["dine_in", "takeaway"],
        ),
    )
    _give(c, "Gbenga", "waiter")
    _give(c, "Hauwa", "kitchen_staff")
    k = Kitchen(c)
    k.items["Rice"] = _item(c, "ITM-RICE", "Rice (portion bag)")
    k.items["Chicken"] = _item(c, "ITM-CHKN", "Chicken piece")
    c.shop.receive("Rice", "10", "10000.00")  # ₦1,000 a bag; no chicken yet
    restaurant.save_group(
        c.db,
        chi,
        None,
        GroupInput(
            "Protein",
            "1",
            "1",
            True,
            [
                ModifierInput("", "Chicken", "800", str(k.items["Chicken"]), "1", True),
                ModifierInput("", "Beef", "600", "", "", True),
            ],
        ),
    )
    restaurant.save_group(
        c.db,
        chi,
        None,
        GroupInput("Extras", "0", "2", True, [ModifierInput("", "Plantain", "300", "", "", True)]),
    )
    groups = {g.group.name: str(g.group.id) for g in restaurant.groups(c.db)}
    catalogue.save_product(
        c.db,
        chi,
        None,
        ProductInput(
            "recipe",
            "",
            "Jollof rice",
            "",
            "",
            "2500",
            "standard",
            str(c.shop.account("4100").id),
            [],
            [],
            True,
            MenuInput(
                str(k.kitchen),
                [RecipeInput(str(k.items["Rice"]), "0.25")],
                [groups["Protein"], groups["Extras"]],
            ),
        ),
    )
    for t in ("T1", "T2"):
        restaurant.save_table(
            c.db,
            chi,
            c.shop.branches["Lekki"],
            None,
            restaurant.TableInput(t, "Main hall", "4", True),
        )
    pins.set_pin(c.db, c.actor("Dayo"), pin="2580", again="2580")
    pins.set_pin(c.db, c.actor("Efe"), pin="7391", again="7391")
    selling.open_shift(c.db, c.actor("Femi"), c.till, opening_float="10000")
    return k


def _jollof(k: Kitchen) -> uuid.UUID:
    return k.db.scalars(
        select(catalogue.Product.id).where(catalogue.Product.name == "Jollof rice")
    ).one()


def _table(k: Kitchen, name: str) -> uuid.UUID:
    return next(t.id for t in restaurant.tables(k.db, k.c.shop.branches["Lekki"]) if t.name == name)


def _pay(
    k: Kitchen, cash: str, *, order: uuid.UUID | None = None, lines=None, **extra: str
) -> Sale:  # type: ignore[no-untyped-def]
    done = selling.complete_sale(
        k.db,
        k.actor("Femi"),
        k.c.till,
        SaleInput(
            str(uuid.uuid4()),
            "",
            lines or [],
            [PaymentInput(str(k.c.tender("cash")), cash)],
            order_id=str(order) if order else "",
            **extra,
        ),
    )
    sale = k.db.get(Sale, done.sale_id)
    assert sale is not None
    return sale


def _journal(k: Kitchen, journal_id: uuid.UUID) -> dict[str, tuple[Decimal, Decimal]]:
    lines = k.db.scalars(select(JournalLine).where(JournalLine.journal_id == journal_id)).all()
    codes = {a.id: a.code for a in finance.all_accounts(k.db)}
    out: dict[str, tuple[Decimal, Decimal]] = {}
    for line in lines:
        debit, credit = out.get(codes[line.account_id], (D(0), D(0)))
        out[codes[line.account_id]] = (debit + line.debit, credit + line.credit)
    assert sum(d for d, _ in out.values()) == sum(cr for _, cr in out.values())
    return out


def test_menu_setup(place: Kitchen) -> None:
    k, chi = place, place.actor("Chi")
    assert [s.station.name for s in restaurant.stations(k.db)] == ["Kitchen", "Bar"]
    with pytest.raises(ValidationFailed) as exc:
        restaurant.save_station(k.db, chi, None, name="kitchen", is_active=True)
    assert "already a station" in exc.value.field_errors["station_name"]
    with pytest.raises(ValidationFailed) as exc:  # tables are unique per branch, 1-99 seats
        restaurant.save_table(
            k.db, chi, k.c.shop.branches["Lekki"], None, restaurant.TableInput("t1", "", "0", True)
        )
    assert set(exc.value.field_errors) == {"table_name", "table_seats"}
    restaurant.save_table(  # the same name at another branch is fine
        k.db, chi, k.c.shop.branches["Wuse"], None, restaurant.TableInput("T1", "", "2", True)
    )
    with pytest.raises(PermissionDenied):  # menus are the POS Manager's
        restaurant.save_station(k.db, k.actor("Gbenga"), None, name="Grill", is_active=True)

    with pytest.raises(ValidationFailed) as exc:  # the least can't be more than the most
        restaurant.save_group(
            k.db,
            chi,
            None,
            GroupInput("Size", "2", "1", True, [ModifierInput("", "Big", "", "", "", True)]),
        )
    assert "max_choices" in exc.value.field_errors
    with pytest.raises(ValidationFailed) as exc:  # nor more than there are choices
        restaurant.save_group(
            k.db,
            chi,
            None,
            GroupInput("Size", "2", "2", True, [ModifierInput("", "Big", "", "", "", True)]),
        )
    assert "only 1 choices" in exc.value.field_errors["min_choices"]
    extras = next(g for g in restaurant.groups(k.db) if g.group.name == "Extras")
    restaurant.save_group(  # a choice taken out of the list is switched off, not deleted
        k.db,
        chi,
        extras.group.id,
        GroupInput("Extras", "0", "2", True, [ModifierInput("", "Dodo", "250", "", "", True)]),
    )
    shown = next(g for g in restaurant.groups(k.db, active_only=True) if g.group.name == "Extras")
    assert [m.name for m in shown.modifiers] == ["Dodo"]
    assert (
        k.db.scalars(select(Modifier.is_active).where(Modifier.name == "Plantain")).one() is False
    )

    view = catalogue.get_product(k.db, chi, _jollof(k))
    assert view.product.kind == "recipe" and view.product.item_id is None
    assert view.product.station_id == k.kitchen
    assert view.recipe == [(k.items["Rice"], D("0.250"))]
    assert len(view.group_ids) == 2
    with pytest.raises(ValidationFailed) as exc:  # a recipe needs ingredients, each once
        catalogue.save_product(
            k.db,
            chi,
            None,
            ProductInput(
                "recipe",
                "",
                "Fried rice",
                "",
                "",
                "2500",
                "standard",
                str(k.c.shop.account("4100").id),
                [],
                [],
                True,
                MenuInput(
                    "",
                    [
                        RecipeInput(str(k.items["Rice"]), "0.2"),
                        RecipeInput(str(k.items["Rice"]), "0"),
                    ],
                ),
            ),
        )
    assert "twice" in exc.value.field_errors["recipe_1_item"]

    jollof = k.db.get(catalogue.Product, _jollof(k))
    with pytest.raises(ValidationFailed) as exc:  # Protein is required
        restaurant.choose(k.db, jollof, [])
    assert "Choose 1 from Protein" in exc.value.field_errors["modifiers"]
    with pytest.raises(ValidationFailed):  # only one protein
        restaurant.choose(k.db, jollof, [k.modifier("Chicken"), k.modifier("Beef")])
    chosen = restaurant.choose(k.db, jollof, [k.modifier("Dodo"), k.modifier("Beef")])
    assert chosen.label == "Beef, Dodo" and chosen.price == D("850.00")  # in the groups' order


def test_a_tab_from_the_floor_to_the_till(place: Kitchen) -> None:  # noqa: PLR0915  (one story)
    k = place
    gbenga, hauwa, femi = k.actor("Gbenga"), k.actor("Hauwa"), k.actor("Femi")
    lekki = k.c.shop.branches["Lekki"]
    with pytest.raises(ValidationFailed):
        orders.open_tab(k.db, gbenga, _table(k, "T1"), covers="0")
    tab = orders.open_tab(k.db, gbenga, _table(k, "T1"), covers="2")
    with pytest.raises(Conflict):  # one tab a table
        orders.open_tab(k.db, gbenga, _table(k, "T1"), covers="2")
    other = orders.open_tab(k.db, gbenga, _table(k, "T2"), covers="3")
    assert [k.db.get(Order, o).display_no for o in (tab, other)] == [1, 2]

    jollof = str(_jollof(k))
    orders.add_line(
        k.db,
        gbenga,
        tab,
        product_id=jollof,
        modifier_ids=[k.modifier("Chicken"), k.modifier("Plantain")],
        note="  extra  pepper ",
    )
    orders.add_line(k.db, gbenga, tab, product_id=str(k.c.coke))
    coke_line = orders.add_line(k.db, gbenga, tab, product_id=str(k.c.coke))  # adds to the line
    assert k.db.get(OrderLine, coke_line).quantity == D(2)
    with pytest.raises(ValidationFailed):  # the Protein choice is required on the tab too
        orders.add_line(k.db, gbenga, tab, product_id=jollof)
    packaging = orders.add_line(k.db, gbenga, tab, product_id=str(k.c.packaging))
    orders.change_pending(k.db, gbenga, packaging, by=-1)  # unsent lines go freely
    assert k.db.get(OrderLine, packaging) is None

    assert orders.send(k.db, gbenga, tab) == 1  # one ticket: the Kitchen; the coke has no station
    with pytest.raises(Conflict):
        orders.send(k.db, gbenga, tab)
    sent = orders.tab_view(k.db, gbenga, tab)
    assert {(x.name, x.line.status, x.line.round) for x in sent.lines} == {
        ("Jollof rice", "sent", 1),
        ("Coca-Cola 50cl", "sent", 1),
    }
    assert sent.goods == D("3600.00") + D("1000.00")
    with pytest.raises(Conflict):  # sent lines need a supervisor to come off
        orders.change_pending(k.db, gbenga, coke_line, by=-1)

    orders.add_line(k.db, gbenga, tab, product_id=jollof, modifier_ids=[k.modifier("Beef")])
    bill = orders.print_bill(k.db, gbenga, tab)
    assert bill.goods == D("7700.00")
    assert bill.charges.service_charge == D("770.00") and bill.charges.consumption_tax == D(
        "385.00"
    )
    assert bill.total == D("8855.00")
    assert k.db.get(Order, tab).status == "bill_printed"

    floor = orders.floor(k.db, gbenga, lekki)
    cards = {c.table.name: c for c in floor.areas["Main hall"]}
    assert cards["T1"].state == "bill_printed" and cards["T1"].total == D("7700.00")
    assert floor.open == 2 and floor.free == 0 and floor.covers == 5

    board = kitchen.board(k.db, hauwa, lekki, None)
    [ticket] = board.columns["new"]
    assert ticket.where == "Table T1" and ticket.label == "#1"
    assert [(x.name, x.modifiers, x.note) for x in ticket.lines] == [
        ("Jollof rice", ["Chicken", "Plantain"], "extra pepper")
    ]
    assert kitchen.advance(k.db, hauwa, ticket.ticket.id, current="new") == "preparing"
    assert kitchen.advance(k.db, hauwa, ticket.ticket.id, current="new") == "preparing"  # stale
    assert kitchen.advance(k.db, hauwa, ticket.ticket.id, current="preparing") == "ready"
    assert [r.order.id for r in orders.floor(k.db, gbenga, lekki).ready] == [tab]
    kitchen.serve(k.db, gbenga, ticket.ticket.id)
    assert k.db.get(KitchenTicket, ticket.ticket.id).status == "done"
    with pytest.raises(PermissionDenied):  # waiters don't work the kitchen screen
        kitchen.advance(k.db, gbenga, ticket.ticket.id, current="done")

    with pytest.raises(ValidationFailed):  # a tab is paid as it is: add to it first
        _pay(k, "9000", order=tab, lines=[LineInput(str(k.c.coke), "1")])
    extras = next(g for g in restaurant.groups(k.db) if g.group.name == "Extras")
    restaurant.save_group(  # Plantain comes off the menu after it was ordered
        k.db,
        k.actor("Chi"),
        extras.group.id,
        GroupInput("Extras", "0", "2", True, [ModifierInput("", "Dodo", "250", "", "", True)]),
    )
    sale = _pay(k, "9000", order=tab)  # the tab still pays with what it was ordered with
    assert sale.order_type == "dine_in" and sale.order_id == tab
    assert (sale.service_charge, sale.consumption_tax, sale.total) == (
        D("770.00"),
        D("385.00"),
        D("8855.00"),
    )
    rate = finance.vat_rate_on(k.db, clock.today())
    assert rate is not None
    goods_vat = sum(
        (x.vat for x in k.db.scalars(select(SaleLine).where(SaleLine.sale_id == sale.id))), D(0)
    )
    assert sale.service_charge_vat == common.vat_in(D("770.00"), rate)
    assert sale.vat == goods_vat + sale.service_charge_vat
    assert sale.net + sale.vat == sale.total
    assert k.db.get(Order, tab).status == "paid"
    second = k.db.scalars(
        select(KitchenTicket).where(KitchenTicket.order_id == tab, KitchenTicket.round == 2)
    ).one()  # the unsent round went to the kitchen with the payment
    assert second.status == "new"
    assert orders.till_tabs(k.db, lekki) == []  # T2 has nothing to pay yet

    lines = {
        x.description: x for x in k.db.scalars(select(SaleLine).where(SaleLine.sale_id == sale.id))
    }
    assert {x["name"] for x in lines["Jollof rice"].modifiers} <= {"Chicken", "Plantain", "Beef"}
    # Rice: two portions at a quarter each, ₦1,000 a bag; the chicken wasn't there.
    [short] = k.db.scalars(select(Shortfall).where(Shortfall.sale_id == sale.id)).all()
    assert short.item_id == k.items["Chicken"] and short.quantity == D(1) and short.status == "open"
    assert sale.cost == D("500.00") + D("800.00")  # rice, and two cokes at ₦400
    with pytest.raises(Conflict):  # paid tabs are closed
        orders.add_line(k.db, gbenga, tab, product_id=str(k.c.coke))
    with pytest.raises(PermissionDenied):  # the cashier's till, not the waiter's
        selling.complete_sale(
            k.db, gbenga, k.c.till, SaleInput(str(uuid.uuid4()), "", [], [], order_id=str(other))
        )
    assert femi.user_id == sale.cashier_id


def test_voids_need_a_supervisor_once_sent(place: Kitchen) -> None:
    k = place
    gbenga = k.actor("Gbenga")
    tab = orders.open_tab(k.db, gbenga, _table(k, "T1"), covers="2")
    jollof = str(_jollof(k))
    orders.add_line(k.db, gbenga, tab, product_id=jollof, modifier_ids=[k.modifier("Beef")])
    orders.add_line(k.db, gbenga, tab, product_id=str(k.c.coke))
    orders.send(k.db, gbenga, tab)
    line = k.db.scalars(
        select(OrderLine).where(OrderLine.order_id == tab, OrderLine.product_id == _jollof(k))
    ).one()
    with pytest.raises(ValidationFailed):  # a reason is required
        orders.check_void(k.db, gbenga, tab, line.id, "")
    check = orders.check_void(k.db, gbenga, tab, line.id, "Customer changed their mind")
    assert check.needs_pin and check.amount == D("3100.00")
    with pytest.raises(PermissionDenied):
        orders.void(k.db, gbenga, check, None)

    def ask(who: str, pin: str):  # type: ignore[no-untyped-def]
        return approvals.request_void(
            k.db,
            gbenga,
            order=check.order,
            product_id=line.product_id,
            whole_order=False,
            reason=check.reason,
            supervisor_id=str(k.actor(who).user_id),
            pin=pin,
        )

    answer, _ = ask("Dayo", "1111")
    assert not answer.ok and "Wrong PIN" in (answer.message or "")
    assert k.db.scalars(select(Approval.kind).where(Approval.order_id == tab)).all() == [
        "wrong_pin"
    ]
    answer, _ = ask("Efe", "7391")  # Efe supervises Wuse
    assert answer.message == "That supervisor approves at another branch."
    answer, row = ask("Dayo", "2580")
    assert answer.ok and row is not None
    orders.void(k.db, gbenga, check, row)
    assert k.db.get(OrderLine, line.id).status == "voided"
    assert (row.kind, row.amount, row.used_at is not None) == ("void_line", D("3100.00"), True)
    assert k.db.get(KitchenTicket, line.ticket_id).status == "done"  # nothing left to cook
    rows, summary = approvals.log(k.db, k.actor("Chi"), approvals.LogFilters())
    assert summary.voids == D("3100.00")
    voided = next(r for r in rows if r.approval.kind == "void_line")
    assert voided.till == "Table T1" and "Jollof rice" in voided.what

    whole = orders.check_void(k.db, gbenga, tab, None, "Walked out")
    assert whole.needs_pin and whole.amount == D("500.00")  # the coke is still there
    _, row = approvals.request_void(
        k.db,
        gbenga,
        order=whole.order,
        product_id=None,
        whole_order=True,
        reason=whole.reason,
        supervisor_id=str(k.actor("Dayo").user_id),
        pin="2580",
    )
    orders.void(k.db, gbenga, whole, row)
    assert k.db.get(Order, tab).status == "voided"
    assert row is not None and row.kind == "void_order"

    quiet = orders.open_tab(k.db, gbenga, _table(k, "T1"), covers="1")  # the table is free again
    orders.add_line(k.db, gbenga, quiet, product_id=str(k.c.coke))
    nothing_sent = orders.check_void(k.db, gbenga, quiet, None, "Wrong table")
    assert not nothing_sent.needs_pin
    orders.void(k.db, gbenga, nothing_sent, None)
    assert k.db.get(Order, quiet).status == "voided"
    assert k.db.scalars(select(KitchenTicket).where(KitchenTicket.order_id == quiet)).all() == []


def test_quick_sales_reach_the_kitchen(place: Kitchen) -> None:
    k = place
    jollof = str(_jollof(k))
    beef = [k.modifier("Beef")]
    takeaway = _pay(
        k,
        "5000",
        lines=[LineInput(jollof, "1", modifiers=beef, note="no pepper")],
        order_type="takeaway",
    )
    assert takeaway.service_charge == 0 and takeaway.consumption_tax == D("155.00")  # 5% of 3,100
    assert takeaway.total == D("3255.00")
    order = k.db.get(Order, takeaway.order_id)
    assert order is not None and (order.status, order.order_type, order.display_no) == (
        "paid",
        "takeaway",
        1,
    )
    [ticket] = kitchen.board(k.db, k.actor("Hauwa"), k.c.shop.branches["Lekki"], k.kitchen).columns[
        "new"
    ]
    assert ticket.where == "Takeaway" and ticket.lines[0].note == "no pepper"

    counter = _pay(k, "600", lines=[LineInput(str(k.c.coke), "1")])  # no kitchen item, no order
    assert counter.order_id is None and counter.total == D("500.00")
    with pytest.raises(ValidationFailed):  # tabs are dine-in; delivery comes with 15f
        _pay(k, "600", lines=[LineInput(str(k.c.coke), "1")], order_type="delivery")
    with pytest.raises(ValidationFailed):
        _pay(k, "5000", lines=[LineInput(jollof, "1")])  # the protein is required
    assert _receipt_shows_the_order(k, takeaway)


def _receipt_shows_the_order(k: Kitchen, sale: Sale) -> bool:
    r = receipts.receipt(k.db, k.actor("Femi"), sale.id)
    assert r.order == "Order #1, Takeaway"
    assert r.consumption_tax == D("155.00")
    assert [(x.label, x.note) for x in r.lines] == [("Jollof rice (Beef)", "no pepper")]
    name, data = receipts.pdf(k.db, k.actor("Femi"), sale.id)
    return name.endswith(".pdf") and data.startswith(b"%PDF")


def test_refunds_and_the_shift_journal_carry_the_charges(place: Kitchen) -> None:
    k = place
    gbenga = k.actor("Gbenga")
    tab = orders.open_tab(k.db, gbenga, _table(k, "T1"), covers="2")
    orders.add_line(
        k.db, gbenga, tab, product_id=str(_jollof(k)), modifier_ids=[k.modifier("Beef")]
    )
    orders.add_line(k.db, gbenga, tab, product_id=str(k.c.coke))
    orders.add_line(k.db, gbenga, tab, product_id=str(k.c.coke))
    sale = _pay(k, "4715.00", order=tab)  # goods 4,100; +410 service; +205 consumption
    assert sale.total == D("4100.00") + D("410.00") + D("205.00")
    coke = k.db.scalars(
        select(SaleLine).where(SaleLine.sale_id == sale.id, SaleLine.product_id == k.c.coke)
    ).one()
    cash = str(k.c.tender("cash"))
    lines = [LineBack(str(coke.id), "1", restock=True)]
    total = refunds.check(k.db, k.actor("Femi"), sale.id, lines, [MoneyBack(cash, "575.00")])
    assert total == D("575.00")  # 500 + 50 service + 25 consumption
    answer = approvals.request(
        k.db,
        k.actor("Femi"),
        k.c.till,
        approvals.Ask("refund", str(k.actor("Dayo").user_id), "2580", reason="Flat drink"),
    )
    first = refunds.refund(
        k.db,
        k.actor("Femi"),
        sale.id,
        RefundInput(lines, [MoneyBack(cash, "575.00")], str(answer.approval_id)),
    )
    assert (first.service_charge, first.consumption_tax) == (D("50.00"), D("25.00"))
    assert first.cost_back == D("400.00")  # the coke's own cost, back to stock

    shift = selling.my_shift(k.db, k.actor("Femi"))
    assert shift is not None
    _, _, expected = selling.cash_figures(k.db, shift)
    notes = int(expected // 5) * 5
    selling.submit_count(
        k.db,
        k.actor("Femi"),
        shift.id,
        {**COUNT_ZERO, "5": str(notes // 5), "coins": f"{expected - notes:.2f}"},
    )
    posted = k.db.get(Shift, shift.id)
    assert posted is not None and posted.status == "posted" and posted.journal_id
    j = _journal(k, posted.journal_id)
    service_net = (sale.service_charge - sale.service_charge_vat) - (
        first.service_charge - first.service_charge_vat
    )
    assert j["4300"] == (D(0), service_net)
    assert j["2230"] == (D(0), D("205.00") - D("25.00"))
    rice = finance.link().item(k.db, k.items["Rice"])
    assert rice is not None
    # Rice for one portion (₦250) and two cokes (₦800) out, one coke (₦400) back.
    cogs = {a.id: a.code for a in finance.all_accounts(k.db)}[rice.cogs_account_id]
    assert j[cogs][0] - j[cogs][1] == D("250.00") + D("800.00") - D("400.00")


def test_short_stock_is_taken_out_or_dismissed(place: Kitchen) -> None:
    k = place
    chi = k.actor("Chi")
    for _ in range(2):
        _pay(
            k,
            "4000",
            lines=[LineInput(str(_jollof(k)), "1", modifiers=[k.modifier("Chicken")])],
            order_type="takeaway",
        )
    rows, summary = shortfalls.listing(k.db, chi, shortfalls.Filters())
    assert (summary.open, summary.items) == (2, 1)
    assert all(r.item and r.item.name == "Chicken piece" and not r.can_take for r in rows)
    with pytest.raises(Conflict):  # not on hand yet
        shortfalls.take_out(k.db, chi, rows[0].shortfall.id)
    with pytest.raises(PermissionDenied):
        shortfalls.listing(k.db, k.actor("Gbenga"), shortfalls.Filters())

    k.c.shop.receive("Chicken", "5", "7500.00")
    shortfalls.take_out(k.db, chi, rows[0].shortfall.id)
    taken = k.db.get(Shortfall, rows[0].shortfall.id)
    assert taken is not None and (taken.status, taken.cost) == ("taken", D("1500.00"))
    assert taken.journal_id is not None
    item = finance.link().item(k.db, k.items["Chicken"])
    assert item is not None
    codes = {a.id: a.code for a in finance.all_accounts(k.db)}
    j = _journal(k, taken.journal_id)
    assert j[codes[item.cogs_account_id]] == (D("1500.00"), D(0))
    assert j[codes[item.inventory_account_id]] == (D(0), D("1500.00"))
    assert finance.link().on_hand(k.db, k.items["Chicken"]) == D(4)

    with pytest.raises(ValidationFailed):
        shortfalls.dismiss(k.db, chi, rows[1].shortfall.id, reason="no")
    shortfalls.dismiss(k.db, chi, rows[1].shortfall.id, reason="Counted and corrected on Friday")
    with pytest.raises(Conflict):
        shortfalls.dismiss(k.db, chi, rows[1].shortfall.id, reason="Counted and corrected again")
    _, summary = shortfalls.listing(k.db, chi, shortfalls.Filters())
    assert summary.open == 0


def test_staff_work_their_own_branch(place: Kitchen) -> None:
    k = place
    _give(k.c, "Bola", "waiter", "Wuse")
    with pytest.raises(PermissionDenied):
        orders.open_tab(k.db, k.actor("Bola"), _table(k, "T1"), covers="2")
    tab = orders.open_tab(k.db, k.actor("Gbenga"), _table(k, "T1"), covers="2")
    orders.add_line(k.db, k.actor("Gbenga"), tab, product_id=str(k.c.coke))
    with pytest.raises(PermissionDenied):
        orders.tab_view(k.db, k.actor("Bola"), tab)
    with pytest.raises(PermissionDenied):  # kitchen staff can't take orders
        orders.add_line(k.db, k.actor("Hauwa"), tab, product_id=str(k.c.coke))
    wuse_till = k.c.shop.till("ABJ-01", "Wuse")
    setup.save_branch(
        k.db,
        k.actor("Chi"),
        k.c.shop.branches["Wuse"],
        BranchInput(
            False,
            str(k.c.shop.account("1030").id),
            [(True, "08:00", "22:00")] * 7,
            False,
            "10",
            ["dine_in"],
            False,
            "5",
            ["dine_in"],
        ),
    )
    selling.open_shift(k.db, k.actor("Chi"), wuse_till, opening_float="0")
    with pytest.raises(Conflict):  # a tab is paid at its own branch
        selling.complete_sale(
            k.db,
            k.actor("Chi"),
            wuse_till,
            SaleInput(
                str(uuid.uuid4()),
                "",
                [],
                [PaymentInput(str(k.c.tender("cash")), "500")],
                order_id=str(tab),
            ),
        )
    with pytest.raises(NotFound):
        orders.tab_view(k.db, k.actor("Gbenga"), uuid.uuid4())
