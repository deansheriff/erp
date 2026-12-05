"""Selling through the browser's eyes (Phase 15b): the administrator sets up a branch and a
till, opens a shift, loads the till's catalogue, adds a customer, sells (the till's
script posts JSON), gets the receipt as a page, a PDF and an email, counts the drawer
blind, and the shift posts; a second shift with a difference waits for someone else."""

import html
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import clock
from app.core.db import session_scope
from app.mail.models import MailOutbox
from app.modules.finance.models import Account
from app.modules.pos.models import Shift
from tests.conftest import csrf_token
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)
from tests.web.test_pos_screens import _id, _post, _setup_shop

pytestmark = pytest.mark.db


def _json(client: TestClient, url: str, body: dict[str, Any]) -> Any:
    return client.post(url, json=body, headers={"X-CSRF-Token": csrf_token(client)})


def _ready(admin: TestClient) -> tuple[str, str]:  # noqa: F811
    """A Lekki till and a ₦200 service product. Returns (till, product)."""
    branch, main, _ = _setup_shop()
    _post(admin, "/finance/periods/years", {"year": str(clock.today().year)})
    hours = {f"opens_{d}": "08:00" for d in range(7)} | {f"closes_{d}": "22:00" for d in range(7)}
    r = _post(
        admin,
        f"/pos/setup/branches/{branch}",
        {
            "cash_account_id": _id(Account, code="1030"),
            "service_charge_pct": "10",
            "consumption_tax_pct": "5",
            **hours,
        },
    )
    assert r.status_code == 200, r.text[:300]
    _post(
        admin,
        "/pos/setup/tills",
        {
            "code": "LAG-01",
            "name": "Front counter",
            "branch_id": branch,
            "warehouse_id": main,
            "receipt_width": "80",
            "is_active": "1",
        },
    )
    r = _post(
        admin,
        "/pos/products/new",
        {
            "kind": "service",
            "name": "Delivery packaging",
            "price": "200",
            "vat_code": "standard",
            "income_account_id": _id(Account, code="4100"),
            "is_active": "1",
        },
    )
    assert "Product saved." in r.text
    from app.modules.pos.models import Product, Register

    return _id(Register, code="LAG-01"), _id(Product, name="Delivery packaging")


def _tender(kind: str) -> str:
    from app.modules.pos.models import Tender

    return _id(Tender, kind=kind)


def test_selling_and_closing_a_shift(admin: TestClient) -> None:  # noqa: F811
    till, product = _ready(admin)
    page = admin.get("/pos").text
    assert "Open shift" in page and "LAG-01" in page
    r = _post(admin, f"/pos/tills/{till}/open", {"opening_float": "5,000"})
    assert r.status_code == 200 and 'x-data="till"' in r.text and "Take payment" in r.text
    catalogue = admin.get(f"/pos/till/{till}/catalogue.json").json()
    assert catalogue["vat_rate"] == "7.50"
    assert [(p["name"], p["price"], p["available"]) for p in catalogue["products"]] == [
        ("Delivery packaging", "200.00", "available")
    ]

    r = _json(admin, "/pos/customers.json", {"name": "Amaka Okafor", "phone": "", "email": ""})
    assert (
        r.status_code == 422 and "phone number or an email" in r.json()["errors"]["customer_phone"]
    )
    amaka = _json(
        admin, "/pos/customers.json", {"name": "Amaka Okafor", "email": "amaka@example.com"}
    ).json()
    assert admin.get("/pos/customers.json?q=amaka").json()["customers"][0]["id"] == amaka["id"]

    sale = {
        "client_ref": str(uuid.uuid4()),
        "customer_id": amaka["id"],
        "lines": [{"product_id": product, "quantity": "3"}],
        "payments": [{"tender_id": _tender("cash"), "amount": "500.00"}],
    }
    r = _json(admin, f"/pos/till/{till}/sales", sale)
    assert r.status_code == 422 and "100.00 is still to pay" in r.json()["errors"]["payments"]
    sale["payments"] = [{"tender_id": _tender("cash"), "amount": "1000.00"}]
    r = _json(admin, f"/pos/till/{till}/sales", sale)
    assert (
        r.status_code == 200
        and r.json()["number"] == "POS-000001"
        and r.json()["change"] == "400.00"
    )
    done = admin.get(r.json()["url"]).text
    text = html.unescape(done)
    assert "Change to give ₦400.00" in text and "VAT 7.5% included" in text and "New sale" in done
    assert "amaka@example.com" in done
    sale_id = r.json()["sale_id"]
    assert _json(admin, f"/pos/till/{till}/sales", sale).json()["sale_id"] == sale_id  # resent
    assert "Print receipt" in admin.get(f"/pos/sales/{sale_id}/receipt").text
    pdf = admin.get(f"/pos/sales/{sale_id}/receipt.pdf")
    assert pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF")
    r = _post(admin, f"/pos/sales/{sale_id}/email", {"email": "not-an-email"})
    assert r.status_code == 422 and "Enter an email address" in r.text
    r = _post(admin, f"/pos/sales/{sale_id}/email", {"email": "amaka@example.com"})
    assert r.status_code == 200 and "Receipt emailed." in r.text
    with session_scope() as db:
        mail = db.scalars(
            select(MailOutbox).where(MailOutbox.to_address == "amaka@example.com")
        ).one()
        assert mail.subject.startswith("Your receipt POS-000001")

    listed = admin.get("/pos/sales").text
    assert "POS-000001" in listed and "Amaka Okafor" in listed
    assert "Taken from" not in admin.get(f"/pos/sales/{sale_id}").text  # a service: no stock

    shift = _id(Shift, status="open")
    close = admin.get(f"/pos/shifts/{shift}/close").text
    assert "Expected cash is shown to the supervisor." in close and "5,600" not in close
    r = _post(admin, f"/pos/shifts/{shift}/close", {"count_1000": "five"})
    assert r.status_code == 422 and "whole number" in r.text
    r = _post(admin, f"/pos/shifts/{shift}/close", {"count_1000": "5", "count_200": "3"})  # 5,600
    page = html.unescape(r.text)
    assert r.status_code == 200 and "the shift has posted" in page and "What posted" in page
    assert "1030" in page and "Cash at tills" in page


def test_a_difference_waits_and_you_cant_approve_your_own(admin: TestClient) -> None:  # noqa: F811
    till, product = _ready(admin)
    _post(admin, f"/pos/tills/{till}/open", {"opening_float": "0"})
    _json(
        admin,
        f"/pos/till/{till}/sales",
        {
            "client_ref": str(uuid.uuid4()),
            "lines": [{"product_id": product, "quantity": "1"}],
            "payments": [{"tender_id": _tender("card"), "amount": "200", "reference": "TRM 1"}],
        },
    )
    shift = _id(Shift, status="open")
    r = _post(admin, f"/pos/shifts/{shift}/close", {"count_100": "1"})  # ₦100 over
    page = html.unescape(r.text)
    assert "A supervisor checks the difference" in page and "Over" in page
    assert "You can't approve your own shift." in page
    r = _post(admin, f"/pos/shifts/{shift}/approve", {"note": "Found ₦100"})
    assert r.status_code == 422 and "Another supervisor" in html.unescape(r.text)
    assert "Count to approve" in admin.get("/pos").text
