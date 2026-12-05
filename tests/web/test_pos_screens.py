"""Point of sale setup through the browser's eyes (Phase 15a): every page renders; the
administrator adds a till, a tender and a discount, sets a branch's hours, charges and a
closed date, adds a section and a product with barcodes and a branch price, and sets a
supervisor PIN; mistakes come back on the same page with the reason."""

import html
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import session_scope
from app.modules.finance.models import Account
from app.modules.inventory.models import Item, ItemCategory, Unit, Warehouse
from app.modules.pos.models import (
    Barcode,
    BranchPrice,
    BranchSettings,
    ClosedDate,
    DiscountPreset,
    Product,
    Register,
    Section,
    SupervisorPin,
    Tender,
)
from app.org.models import Branch
from tests.conftest import csrf_token
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.db


def _post(client: TestClient, url: str, data: dict[str, Any] | None = None) -> Any:
    return client.post(url, data={**(data or {}), "csrf_token": csrf_token(client)})


def _id(model: type, **where: object) -> str:
    with session_scope() as db:
        query = select(model.id)  # type: ignore[attr-defined]
        for key, value in where.items():
            query = query.where(getattr(model, key) == value)
        return str(db.scalars(query).one())


def _setup_shop() -> tuple[str, str, str]:
    """A branch, the MAIN store and a stock item: (branch, warehouse, item)."""
    with session_scope() as db:
        branch = Branch(code="LKK", name="Lagos Lekki")
        db.add(branch)
        category = db.scalars(select(ItemCategory.id)).first()
        unit = db.scalars(select(Unit.id).where(Unit.code == "EA")).one()
        item = Item(code="ITM-COKE", name="Coca-Cola 50cl", category_id=category, unit_id=unit)
        db.add(item)
        db.flush()
        main = db.scalars(select(Warehouse.id).where(Warehouse.code == "MAIN")).one()
        return str(branch.id), str(main), str(item.id)


def test_every_pos_page_renders(admin: TestClient) -> None:  # noqa: F811
    branch, _, _ = _setup_shop()
    for page in (
        "/pos/products",
        "/pos/products?sections=1",
        "/pos/products?kind=stock&availability=out_of_stock&q=coke",
        "/pos/products/new",
        "/pos/pin",
        f"/pos/setup/branches/{branch}",
        *(f"/pos/setup?tab={t}" for t in ("tills", "tenders", "branches", "discounts", "accounts")),
        "/pos/setup?tab=tills&drawer=till",
        "/pos/setup?tab=tenders&drawer=tender",
        "/pos/setup?tab=discounts&drawer=discount",
    ):
        r = admin.get(page)
        assert r.status_code == 200, page
    nav = admin.get("/pos/products").text
    for href in ("/pos/products", "/pos/setup", "/pos/pin"):
        assert f'href="{href}"' in nav
    setup = admin.get("/pos/setup?tab=tills").text
    assert "Defaults to confirm" in setup and "1030 Cash at tills" in html.unescape(setup)


def test_setting_up_through_the_browser(admin: TestClient) -> None:  # noqa: F811
    branch, main, _ = _setup_shop()
    r = _post(admin, "/pos/setup/tills", {"code": "", "name": "", "receipt_width": "80"})
    assert r.status_code == 422 and "Choose an active branch." in r.text
    assert 'role="dialog"' in r.text  # the drawer stays open with the errors
    r = _post(
        admin,
        "/pos/setup/tills",
        {
            "code": "lag-01",
            "name": "Front counter",
            "branch_id": branch,
            "warehouse_id": main,
            "receipt_width": "58",
            "is_active": "1",
        },
    )
    assert r.status_code == 200 and "Till saved." in r.text and "LAG-01" in r.text
    till = _id(Register, code="LAG-01")
    assert "Bar" not in admin.get(f"/pos/setup?tab=tills&drawer=till&edit={till}").text

    card = _id(Account, code="1330")
    r = _post(
        admin,
        "/pos/setup/tenders",
        {"name": "Moniepoint", "kind": "card", "account_id": card, "is_active": "1"},
    )
    assert r.status_code == 200 and "Tender saved." in r.text
    assert _id(Tender, name="Moniepoint")
    r = _post(
        admin,
        "/pos/setup/discounts",
        {"name": "Staff 10%", "basis": "percent", "value": "10", "scope": "sale", "is_active": "1"},
    )
    assert r.status_code == 200 and _id(DiscountPreset, name="Staff 10%")

    r = _post(admin, "/pos/setup/accounts", {"pin_max_tries": "1", "pin_lock_minutes": "15"})
    assert r.status_code == 422 and "Choose an income account." in r.text

    hours = {f"open_{d}": "1" for d in range(6)} | {
        **{f"opens_{d}": "10:00" for d in range(7)},
        **{f"closes_{d}": "22:00" for d in range(7)},
    }
    form = {
        "is_restaurant": "1",
        "cash_account_id": _id(Account, code="1030"),
        "service_charge_on": "1",
        "service_charge_pct": "10",
        "consumption_tax_pct": "5",
        **hours,
    }
    r = _post(admin, f"/pos/setup/branches/{branch}", form)
    assert (
        r.status_code == 422
        and "Choose the orders the service charge applies to." in html.unescape(r.text)
    )
    data = {
        **form,
        "service_charge_types": ["dine_in"],
        "consumption_tax_types": ["takeaway", "delivery"],
    }
    r = _post(admin, f"/pos/setup/branches/{branch}", data)
    assert r.status_code == 200 and "Branch settings saved." in r.text
    with session_scope() as db:
        row = db.get(BranchSettings, uuid.UUID(branch))
        assert row is not None and row.is_restaurant
        assert row.service_charge_types == ["dine_in"]
        assert row.consumption_tax_types == ["takeaway", "delivery"]
    r = _post(
        admin,
        f"/pos/setup/branches/{branch}/closed",
        {"closed_day": "2026-12-25", "closed_reason": "Christmas Day"},
    )
    assert r.status_code == 200 and "Christmas Day" in r.text
    closed = _id(ClosedDate, reason="Christmas Day")
    r = _post(admin, f"/pos/setup/branches/{branch}/closed/{closed}/remove")
    assert r.status_code == 200 and "Closed date removed." in r.text

    r = _post(admin, "/pos/sections", {"section_name": "Drinks", "is_active": "1"})
    assert r.status_code == 200 and "Section saved." in r.text and _id(Section, name="Drinks")


def test_a_product_and_a_pin_through_the_browser(admin: TestClient) -> None:  # noqa: F811
    branch, _, item = _setup_shop()
    _post(admin, "/pos/sections", {"section_name": "Drinks", "is_active": "1"})
    section = _id(Section, name="Drinks")
    income = _id(Account, code="4100")
    base = {
        "kind": "stock",
        "item_id": item,
        "name": "",
        "section_id": section,
        "price": "500",
        "vat_code": "standard",
        "income_account_id": income,
        f"branch_price_{branch}": "550.00",
        f"branch_available_{branch}": "1",
        "is_active": "1",
        "new_barcode": "6151100012345",
        "barcode": ["5449000000996"],
    }
    bad = {**base, "price": "lots"}
    r = _post(admin, "/pos/products/new", bad)
    assert r.status_code == 422 and "Enter an amount" in r.text
    assert "5449000000996" in r.text  # the chips come back
    r = _post(admin, "/pos/products/new", base)
    assert r.status_code == 200 and "Product saved." in r.text and "Coca-Cola 50cl" in r.text
    product = _id(Product, name="Coca-Cola 50cl")
    with session_scope() as db:
        codes = set(
            db.scalars(select(Barcode.code).where(Barcode.product_id == uuid.UUID(product)))
        )
        assert codes == {"5449000000996", "6151100012345"}
        assert db.scalars(select(BranchPrice.price)).one() == 550
    page = admin.get(f"/pos/products/{product}").text
    assert "VAT ₦34.88 · Net ₦465.12" in html.unescape(page)
    listed = admin.get(f"/pos/products?branch={branch}").text  # no till, so nothing on hand
    assert "₦550.00" in html.unescape(listed) and "Out of stock" in listed

    r = _post(admin, "/pos/pin", {"pin": "1234", "pin_again": "1234"})
    assert r.status_code == 422 and "run like 1234" in html.unescape(r.text)
    r = _post(admin, "/pos/pin", {"pin": "2580", "pin_again": "2580"})
    assert r.status_code == 200 and "Your PIN is saved." in r.text
    with session_scope() as db:
        assert db.scalars(select(SupervisorPin)).one().pin_hash.startswith("$argon2")
