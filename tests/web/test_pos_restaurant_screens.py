"""The restaurant through the browser's eyes (Phase 15d): the administrator makes Lekki a
restaurant with a table, sets up modifier groups and a recipe, opens a tab on the floor,
adds to it with options, sends it to the kitchen, prints the bill, the kitchen moves the
ticket on, and the till pays the tab with the charges on top; short stock and the empty
pages render too."""

import html
import uuid

import pytest
from fastapi.testclient import TestClient

from app.modules.finance.models import Account
from app.modules.inventory.models import Item
from app.modules.pos.models import DiningTable, KitchenTicket, Modifier, Order, Product, Station
from app.org.models import Branch
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)
from tests.web.test_pos_screens import _id, _post
from tests.web.test_pos_till_screens import _json, _ready, _tender

pytestmark = pytest.mark.db


def _restaurant(admin: TestClient) -> tuple[str, str]:  # noqa: F811
    """Lekki as a restaurant (service charge 10% dine-in, consumption tax 5% dine-in and
    takeaway) with table T1, a Protein group and a Jollof rice recipe. Returns (till, jollof)."""
    till, _ = _ready(admin)
    branch = _id(Branch, code="LKK")
    hours = {f"opens_{d}": "08:00" for d in range(7)} | {f"closes_{d}": "22:00" for d in range(7)}
    r = admin.post(
        f"/pos/setup/branches/{branch}",
        data={
            "csrf_token": _csrf(admin),
            "is_restaurant": "1",
            "cash_account_id": _id(Account, code="1030"),
            "service_charge_on": "1",
            "service_charge_pct": "10",
            "service_charge_types": "dine_in",
            "consumption_tax_on": "1",
            "consumption_tax_pct": "5",
            "consumption_tax_types": ["dine_in", "takeaway"],
            **hours,
        },
    )
    assert r.status_code == 200 and "Tables" in r.text
    r = _post(
        admin,
        f"/pos/setup/branches/{branch}/tables",
        {"table_name": "T1", "table_area": "Terrace", "table_seats": "4", "is_active": "1"},
    )
    assert "Table saved." in r.text and 'value="Terrace"' in r.text
    r = _post(
        admin, f"/pos/setup/branches/{branch}/tables", {"table_name": "t1", "table_seats": "4"}
    )
    assert r.status_code == 422 and "already a table t1 here" in html.unescape(r.text)

    r = _post(
        admin,
        "/pos/modifiers",
        {
            "group_name": "Protein",
            "min_choices": "1",
            "max_choices": "1",
            "is_active": "1",
            "modifier_0_name": "Beef",
            "modifier_0_price": "600",
            "modifier_0_item": "",
            "modifier_0_quantity": "",
            "modifier_0_active": "1",
        },
    )
    assert "Modifier group saved." in r.text and "Choose 1" in r.text
    r = _post(
        admin,
        "/pos/modifiers",
        {
            "group_name": "Size",
            "min_choices": "2",
            "max_choices": "1",
            "modifier_0_name": "",
            "modifier_0_price": "",
        },
    )
    assert r.status_code == 422 and "Add at least one active choice" in r.text
    station = _id(Station, name="Kitchen")
    r = _post(
        admin,
        "/pos/products/new",
        {
            "kind": "recipe",
            "name": "Jollof rice",
            "price": "2500",
            "vat_code": "standard",
            "income_account_id": _id(Account, code="4100"),
            "station_id": station,
            "recipe_item_0": _id(Item, code="ITM-COKE"),  # any item does for the page
            "recipe_quantity_0": "0.25",
            "group_id": _group_id("Protein"),
            "is_active": "1",
        },
    )
    assert "Product saved." in r.text, r.text[:400]
    return till, _id(Product, name="Jollof rice")


def _csrf(client: TestClient) -> str:
    from tests.conftest import csrf_token

    return csrf_token(client)


def _group_id(name: str) -> str:
    from app.modules.pos.models import ModifierGroup

    return _id(ModifierGroup, name=name)


def test_a_tab_through_the_screens(admin: TestClient) -> None:  # noqa: F811, PLR0915
    till, jollof = _restaurant(admin)
    form = admin.get(f"/pos/products/{jollof}").text
    assert 'value="0.25"' in form and "Kitchen and options" in form
    assert "Protein" in admin.get("/pos/modifiers").text
    assert "Add modifier group" in admin.get("/pos/modifiers?edit=new").text

    floor = admin.get("/pos/floor").text
    assert "Terrace" in floor and "Open a tab" in floor
    table = _id(DiningTable, name="T1")
    assert "Open table T1" in admin.get(f"/pos/floor?table={table}").text
    r = _post(admin, f"/pos/floor/tables/{table}/open", {"covers": "0"})
    assert r.status_code == 422 and "1 to 99" in r.text
    r = _post(admin, f"/pos/floor/tables/{table}/open", {"covers": "2"})
    assert r.status_code == 200 and "Tab opened." in r.text and "Send to kitchen" in r.text
    order = _id(Order, table_id=uuid.UUID(table))

    dialog = admin.get(f"/pos/orders/{order}?add={jollof}").text
    assert "Note for the kitchen" in dialog and "Beef" in dialog
    r = _post(admin, f"/pos/orders/{order}/lines", {"product_id": jollof, "options": "1"})
    assert r.status_code == 422 and "Choose 1 from Protein" in r.text
    r = admin.post(
        f"/pos/orders/{order}/lines",
        data={
            "csrf_token": _csrf(admin),
            "product_id": jollof,
            "modifier": _id(Modifier, name="Beef"),
            "note": "no pepper",
            "options": "1",
        },
    )
    assert r.status_code == 200 and "no pepper" in r.text and "Not sent" in r.text
    r = _post(admin, f"/pos/orders/{order}/send")
    assert "Sent to the kitchen." in r.text and "Kitchen: New" in r.text

    bill = _post(admin, f"/pos/orders/{order}/bill")
    text = html.unescape(bill.text)
    assert "BILL · Table T1" in text and "Service charge 10%" in text and "3,565.00" in text
    assert "This is not a receipt." in text
    assert "Bill printed" in admin.get("/pos/floor").text
    assert "Void the whole order" in admin.get(f"/pos/orders/{order}?void=order").text

    kitchen = admin.get("/pos/kitchen").text
    assert "Print new tickets" in kitchen and 'data-theme="dark"' in kitchen and "#1" in kitchen
    ticket = _id(KitchenTicket, order_id=uuid.UUID(order))
    r = admin.post(
        f"/pos/kitchen/tickets/{ticket}",
        data={"csrf_token": _csrf(admin), "current": "new"},
        headers={"HX-Request": "true"},
    )
    assert r.status_code == 200 and 'id="kitchen-board"' in r.text and "<html" not in r.text
    assert "Ready" in admin.get("/pos/kitchen/board").text

    r = _post(admin, f"/pos/tills/{till}/open", {"opening_float": "0"})
    assert 'data-tabs="/pos/till/' in r.text and "Takeaway" in r.text and "Floor" in r.text
    catalogue = admin.get(f"/pos/till/{till}/catalogue.json").json()
    assert catalogue["charges"]["restaurant"] is True
    assert catalogue["charges"]["service"] == {"pct": "10.00", "types": ["dine_in"]}
    assert [g["name"] for g in catalogue["groups"]] == ["Protein"]
    tabs = admin.get(f"/pos/till/{till}/tabs.json").json()["tabs"]
    assert [(t["label"], t["total"]) for t in tabs] == [("Table T1", "3565.00")]
    line = tabs[0]["lines"][0]
    r = _json(
        admin,
        f"/pos/till/{till}/sales",
        {
            "client_ref": str(uuid.uuid4()),
            "order_id": order,
            "lines": [
                {
                    "product_id": line["product_id"],
                    "quantity": "1",
                    "order_line_id": line["order_line_id"],
                }
            ],
            "payments": [{"tender_id": _tender("cash"), "amount": "4000.00"}],
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["change"] == "435.00" and r.json()["display_no"] == 1
    done = html.unescape(admin.get(r.json()["url"]).text)
    assert "Order #1, Table T1" in done and "Service charge" in done and "Consumption tax" in done
    sale = html.unescape(admin.get(r.json()["url"].removesuffix("/done")).text)
    assert "Beef" in sale and "no pepper" in sale and "Service charge (VAT" in sale
    assert "sold short" in sale  # nothing of the ingredient was in stock
    assert "Free" in admin.get("/pos/floor").text

    short = admin.get("/pos/shortfalls").text
    assert "Coca-Cola 50cl" in short and "Take out" in short
    assert "Nothing short" in admin.get("/pos/shortfalls?status=taken").text


def test_restaurant_pages_with_nothing_set_up(admin: TestClient) -> None:  # noqa: F811
    assert "No floor to show" in admin.get("/pos/floor").text
    assert "No kitchen to show" in admin.get("/pos/kitchen").text
    assert "No modifier groups" in admin.get("/pos/modifiers").text
    assert "Nothing short" in admin.get("/pos/shortfalls").text
