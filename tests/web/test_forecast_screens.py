"""Forecasts through the browser's eyes (stage 20b, ADR 0043): the reorder page and the
requisition it starts, the cash forecast, customers' credit, the cards on other pages, and
each settings tab. Dates count back from today, so the two years they span are opened."""

import html
import re
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import clock
from app.core.db import session_scope
from app.identity.models import User
from app.identity.schemas import Actor
from app.modules.checks import tasks
from app.modules.finance import bills, customers, periods, receipts, sales, suppliers
from app.modules.finance import service as finance_service
from app.modules.finance.customers import CustomerInput
from app.modules.finance.models import Account, Bill, Customer, SalesDocument, WhtType
from app.modules.finance.sales import DocumentInput, LineInput
from app.modules.finance.suppliers import SupplierInput
from app.modules.hr.models import Employee
from app.modules.inventory import items
from app.modules.inventory.items import ItemInput
from app.modules.inventory.models import Item, ItemCategory, Unit, Warehouse
from app.modules.procurement.models import Requisition, RequisitionLine
from app.modules.projects import projects
from app.modules.projects.models import Project
from app.modules.projects.projects import ProjectInput, TaskInput
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)
from tests.web.test_hr_screens import _add_and_invite, _post

pytestmark = pytest.mark.db


def _page(client: TestClient, url: str, status: int = 200) -> str:
    r = client.get(url)
    assert r.status_code == status, url
    return html.unescape(r.text)


def _ago(days: int) -> date:
    return clock.today() - timedelta(days=days)


def _actor(db: Any) -> Actor:
    user = db.scalars(select(User).where(User.full_name == "Fatima Bello")).one()
    return Actor(user.id, user.email, user.full_name, True, True, True, "session")


def _account(db: Any, code: str) -> str:
    return str(db.scalars(select(Account.id).where(Account.code == code)).one())


def _invoice(db: Any, who: uuid.UUID, days_ago: int, amount: str, *, issue: bool = True) -> Any:
    line = LineInput("Rice, 50kg bags", _account(db, "4100"), "", "1", amount, "zero")
    data = DocumentInput("invoice", str(who), _ago(days_ago), None, None, "", "", "", [line])
    doc = sales.save_draft(db, _actor(db), None, data)
    if issue:
        sales.issue(db, _actor(db), doc)
    return doc


def _customer(db: Any, name: str, *paid: tuple[int, int, str], terms: int = 30) -> uuid.UUID:
    """Each `paid` is (days ago, days late, amount)."""
    actor = _actor(db)
    who = customers.save(
        db,
        actor,
        None,
        CustomerInput(name, "accounts@customer.example", "", "", "", str(terms), True, True),
    )
    wht = str(db.scalars(select(WhtType.id).where(WhtType.key == "supply_of_goods")).one())
    for days_ago, late, amount in paid:
        doc = _invoice(db, who, days_ago, amount)
        data = receipts.ReceiptInput(
            str(who),
            _ago(days_ago - terms - late),
            _account(db, "1010"),
            "TRF",
            amount,
            "",
            wht,
            [(str(doc), amount)],
        )
        receipts.record(db, actor, data)
    return who


def _item(db: Any, name: str, *moves: tuple[str, int, str], place: str = "MAIN") -> uuid.UUID:
    """Each move is (kind, days ago, quantity)."""
    general = db.scalars(select(ItemCategory)).first()
    each = db.scalars(select(Unit).where(Unit.code == "EA")).one()
    data = ItemInput(
        code="",
        name=name,
        category_id=str(general.id),
        unit_id=str(each.id),
        valuation="average",
        tracking="none",
    )
    item = items.save_item(db, _actor(db), None, data)
    where = db.scalars(select(Warehouse.id).where(Warehouse.code == place)).one()
    link = finance_service.link()
    for kind, days_ago, quantity in moves:
        source = finance_service.StockSource(kind, "test", uuid.uuid4(), "T", _ago(days_ago), None)
        line = finance_service.StockLine("line_0", item, where, Decimal(quantity))
        if kind == "receipt":
            link.move_in(db, source, line, Decimal(quantity) * 1500)
        else:
            link.move_out(db, source, line)
    return item


def seed(client: TestClient) -> None:
    """A business with stock running low, customers who pay late, bills due and a project
    behind its plan. The administrator is on the staff list."""
    employee, _ = _add_and_invite(client)
    with session_scope() as db:
        actor = _actor(db)
        row = db.get(Employee, employee)
        assert row is not None
        row.user_id = actor.user_id
        this_year = clock.today().year
        periods.open_year(db, actor, this_year - 1)
        periods.open_year(db, actor, this_year)
    with session_scope() as db:
        _item(db, "Golden Penny flour, 50kg", ("receipt", 100, "400"), ("sale", 20, "372"))
        _item(db, "Peak milk, 400g", ("receipt", 100, "900"), ("sale", 10, "720"))
        _item(db, "Mama Gold rice, 50kg", ("receipt", 100, "300"), ("sale", 10, "250"))
        slow = ((190, 6, "900000"), (150, 7, "1100000"), (110, 5, "1000000"))
        adebayo = _customer(db, "Adebayo Foods Ltd", *slow)
        _customer(db, "Bright Stores", *((d, 21, "400000") for d in (190, 150, 110)))
        _customer(db, "Chinedu Okeke")
        _invoice(db, adebayo, 60, "1200000")
        _invoice(db, adebayo, 5, "900000")
        _invoice(db, adebayo, 0, "350000", issue=False)
        actor = _actor(db)
        wht = db.scalars(select(WhtType).where(WhtType.key == "supply_of_goods")).one()
        supplier = suppliers.save(
            db,
            actor,
            None,
            SupplierInput(
                "Bello Mills Ltd", "company", "", "", "", "", "30", str(wht.id), *[""] * 4, True
            ),
        )
        for reference, days_ago, amount in (("BM-1", 20, "3500000"), ("BM-2", 2, "4200000")):
            line = bills.BillLineInput(
                "", "Flour", _account(db, "6400"), "", "1", amount, "standard"
            )
            bill = bills.save_bill(
                db,
                actor,
                None,
                bills.BillInput(
                    "bill", str(supplier), reference, _ago(days_ago), None, "", "", [line]
                ),
            )
            entered = db.get(Bill, bill)
            assert entered is not None
            entered.created_by = None  # so the same person may approve it here
            db.flush()
            bills.approve(db, actor, bill)
        project = projects.save(
            db,
            actor,
            None,
            ProjectInput(
                "Ikeja warehouse fit-out",
                "",
                str(employee),
                _ago(60),
                _ago(-20),
                "",
                "",
                {"labour": "100,000", "materials": "250,000"},
                [],
                [("Design sign-off", _ago(4))],
            ),
        )
        projects.move(db, actor, project, "active")
        for n in range(5):
            status = "done" if n < 2 else "todo"
            projects.save_task(
                db, actor, project, None, TaskInput(f"Task {n + 1}", "", "", None, status, "")
            )


def _id(model: Any, **where: object) -> str:
    with session_scope() as db:
        query = select(model.id)
        for key, value in where.items():
            query = query.where(getattr(model, key) == value)
        return str(db.scalars(query).first())


def test_empty_pages(admin: TestClient) -> None:  # noqa: F811
    assert "Nothing to reorder" in _page(admin, "/inventory/reorder")
    cash = _page(admin, "/finance/cash-forecast")
    assert "Cash forecast" in cash and "is forecast to fall below" not in cash
    assert "Nobody here" in _page(admin, "/finance/credit")
    nav = _page(admin, "/checks")
    for href in ("/inventory/reorder", "/finance/cash-forecast", "/finance/credit"):
        assert href.split("/")[1] in nav


def test_the_forecasts_from_page_to_action(admin: TestClient) -> None:  # noqa: F811
    seed(admin)

    # Reorder: tick, change a quantity, start a draft requisition.
    page = _page(admin, "/inventory/reorder")
    assert "Golden Penny flour" in page and "Mama Gold rice" in page
    key = re.search(r'name="pick-([^"]+)"', page)
    assert key
    r: Any = _post(admin, "/inventory/reorder")
    assert r.status_code == 422 and "Tick at least one item." in r.text
    r = _post(
        admin,
        "/inventory/reorder",
        **{f"pick-{key.group(1)}": "on", f"quantity-{key.group(1)}": "x"},
    )
    assert r.status_code == 422 and "Enter how many" in r.text
    r = _post(
        admin,
        "/inventory/reorder",
        **{f"pick-{key.group(1)}": "on", f"quantity-{key.group(1)}": "120"},
    )
    assert r.status_code == 200 and "/procurement/requisitions/" in str(r.url)
    with session_scope() as db:
        line = db.scalars(select(RequisitionLine)).one()
        req = db.scalars(select(Requisition)).one()
        assert line.quantity == 120 and req.status == "draft"
    assert "120 already asked for" in _page(admin, "/inventory/reorder")
    assert "Nothing matches" in _page(admin, "/inventory/reorder?q=nothing")

    # Cash: below zero, red, with the week it happens open.
    page = _page(admin, "/finance/cash-forecast")
    assert "Cash is forecast to fall below zero" in page and "after suppliers" in page
    assert page.count("<details") == 13 and page.count("<circle") == 13
    assert "Include till sales" in page
    assert "left out here" in _page(admin, "/finance/cash-forecast?tills=off")

    # Credit: use a suggestion, then type one that's wrong, then one that's too low.
    who = _id(Customer, name="Adebayo Foods Ltd")
    page = _page(admin, "/finance/credit")
    assert "6 days late" in page and "Later than usual" in page and "Not enough history" in page
    r = _post(admin, f"/finance/credit/{who}", limit="abc", tab="none")
    assert r.status_code == 422 and "Cancel" in r.text
    r = _post(admin, f"/finance/credit/{who}", limit="500000", tab="all")
    assert "Limit saved." in r.text and "Over the limit" in r.text
    assert "Chinedu Okeke" not in _page(admin, "/finance/credit?tab=over")

    # Its cards on the customer and the draft invoice.
    page = _page(admin, f"/finance/customers/{who}")
    assert "₦1,600,000.00 over" in page and "Change limit" in page
    draft = _id(SalesDocument, status="draft")
    page = _page(admin, f"/finance/sales/{draft}")
    assert "Over the credit limit" in page and "You can still issue it." in page
    r = _post(admin, f"/finance/credit/{who}", limit="250000", back="customer")
    assert f"/finance/customers/{who}" in str(r.url)

    # And on the project.
    page = _page(admin, f"/projects/{_id(Project)}")
    assert "At this pace it will finish later than planned." in page
    assert "Tasks done, 2 of 5" in page

    # Every area's settings, then a full look finds them all.
    for tab, text in (
        ("money", "Likely duplicate bill"),
        ("stock", "Spare days to allow"),
        ("customers", "Suggested limits"),
        ("projects", "Heading over budget"),
        ("cash", "Lowest balance to keep"),
    ):
        page = _page(admin, f"/checks/settings?tab={tab}")
        assert text in page and "Send the morning message at" in page
    r = _post(
        admin,
        "/checks/settings",
        tab="cash",
        enabled="on",
        cash_on="on",
        message_at="08:00",
        floor="1,000,000",
        till_weeks="8",
        skip_days="90",
        remit_day="10",
    )
    assert "Checks are on." in r.text and 'value="1,000,000"' in r.text
    tasks.full_look()
    page = _page(admin, "/checks")
    for label in (
        "Stock about to run out",
        "Cash running low",
        "Paying later than usual",
        "Over the credit limit",
        "Heading late",
    ):
        assert label in page, label
    warning = re.search(r'href="(/checks/[0-9a-f-]{36})"', page)
    assert warning and "What was found" in _page(admin, warning.group(1))


def test_a_suggested_transfer_opens_filled_in(admin: TestClient) -> None:  # noqa: F811
    _post(admin, "/finance/periods/years", year=str(clock.today().year))
    with session_scope() as db:
        actor = _actor(db)
        ikeja = items.save_warehouse(
            db, actor, None, code="IKJ", name="Ikeja", address="", active=True
        )
        main = db.scalars(select(Warehouse.id).where(Warehouse.code == "MAIN")).one()
        rice = _item(db, "Rice")
        row = db.get(Item, rice)
        assert row is not None
        row.reorder_level, row.reorder_quantity = Decimal(10), Decimal(40)
        link, source = finance_service.link(), uuid.uuid4()
        for kind, place, quantity in (
            ("receipt", main, "200"),
            ("transfer_out", main, "5"),
            ("transfer_in", ikeja, "5"),
        ):
            src = finance_service.StockSource(kind, "test", source, "T", _ago(0), None)
            line = finance_service.StockLine("line_0", rice, place, Decimal(quantity))
            if kind == "transfer_out":
                link.move_out(db, src, line)
            else:
                link.move_in(db, src, line, Decimal(quantity) * 1000)
    page = _page(admin, "/inventory/reorder")
    assert "Restocked by transfer" in page
    href = re.search(r'href="(/inventory/movements/new[^"]+)"', page)
    assert href
    form = _page(admin, href.group(1))
    for value in (str(main), str(ikeja), str(rice)):
        assert re.search(rf'<option value="{value}"[^>]*selected', form), value
    assert 'value="40"' in form


def test_people_without_the_permissions_are_refused(admin: TestClient) -> None:  # noqa: F811
    _, amaka = _add_and_invite(admin)
    for url in ("/inventory/reorder", "/finance/cash-forecast", "/finance/credit", "/checks"):
        assert amaka.get(url).status_code == 403, url
