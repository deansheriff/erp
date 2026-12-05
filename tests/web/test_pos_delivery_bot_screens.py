"""Delivery and the bot through the browser's and the bot's eyes (Phase 15f): the
administrator adds a delivery zone and sets up the restaurant bot with a key; the bot
calls /api/v1/pos with it (and nothing without it); the till sees the order under
Incoming and accepts it; the till's catalogue carries the zones."""

import html
import re

import pytest
from fastapi.testclient import TestClient

from app.modules.finance.models import Account
from app.org.models import Branch
from tests.conftest import csrf_token
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)
from tests.web.test_pos_screens import _id, _post
from tests.web.test_pos_till_screens import _ready

pytestmark = pytest.mark.db


def test_delivery_and_the_bot(admin: TestClient) -> None:  # noqa: F811, PLR0915
    till, product = _ready(admin)
    branch = _id(Branch, code="LKK")
    hours = {f"opens_{d}": "00:01" for d in range(7)} | {f"closes_{d}": "00:00" for d in range(7)}
    r = admin.post(
        f"/pos/setup/branches/{branch}",
        data={
            "csrf_token": csrf_token(admin),
            "is_restaurant": "1",
            "cash_account_id": _id(Account, code="1030"),
            "service_charge_pct": "10",
            "consumption_tax_pct": "5",
            **{f"open_{d}": "1" for d in range(7)},
            **hours,
        },
    )
    assert r.status_code == 200 and "Delivery zones" in r.text
    r = _post(
        admin,
        f"/pos/setup/branches/{branch}/zones",
        {
            "zone_name": "Lekki Phase 1",
            "zone_areas": "Admiralty Way",
            "zone_fee": "1500",
            "zone_minimum": "100",
            "is_active": "1",
        },
    )
    assert "Delivery zone saved." in r.text and 'value="1500.00"' in r.text

    page = admin.get("/pos/setup?tab=bot").text
    assert "Set up the restaurant bot" in page
    r = _post(admin, "/pos/setup/bot")
    assert "The restaurant bot is set up." in r.text and "Create a new key" in r.text
    r = _post(admin, "/pos/setup/bot/key")
    assert "won't be shown again" in r.text and r.headers["cache-control"] == "no-store"
    key = re.search(r"(kx_[A-Za-z0-9]+_[A-Za-z0-9_\-]+)", html.unescape(r.text))
    assert key is not None
    raw = key.group(1)
    assert raw not in admin.get("/pos/setup?tab=bot").text  # shown once
    bearer = {"Authorization": f"Bearer {raw}"}

    bot = TestClient(admin.app)
    assert bot.get("/api/v1/pos/branches", follow_redirects=False).status_code != 200
    branches = bot.get("/api/v1/pos/branches", headers=bearer).json()["branches"]
    assert branches[0]["name"] == "Lagos Lekki" and branches[0]["open_now"] is True
    menu = bot.get(f"/api/v1/pos/branches/{branch}/menu", headers=bearer).json()
    assert menu["products"][0]["price"] == "200.00" and menu["prices_include_vat"]
    zones = bot.get(f"/api/v1/pos/branches/{branch}/zones", headers=bearer).json()["zones"]
    order = {
        "id": "chat-77",
        "branch_id": branch,
        "type": "delivery",
        "zone_id": zones[0]["id"],
        "address": "12 Admiralty Way",
        "customer_name": "Ngozi Okafor",
        "phone": "0803 555 0199",
        "lines": [{"product_id": product, "quantity": "2"}],
        "payment": "collection",
    }
    r = bot.post("/api/v1/pos/orders", json=order, headers=bearer)
    assert r.status_code == 422
    r = bot.post("/api/v1/pos/orders", json={**order, "payment": "transfer"}, headers=bearer)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "incoming" and r.json()["delivery_fee"] == "1500.00"
    assert (
        bot.post(
            "/api/v1/pos/orders", json={**order, "payment": "transfer"}, headers=bearer
        ).status_code
        == 200
    )
    assert bot.get("/api/v1/pos/orders/chat-77", headers=bearer).json()["status"] == "incoming"
    page = bot.get("/pos/setup", headers=bearer, follow_redirects=False)  # the key is API-only
    assert page.status_code in (302, 303, 307) and "/login" in page.headers["location"]

    r = _post(admin, f"/pos/tills/{till}/open", {"opening_float": "0"})
    assert "Incoming" in r.text
    catalogue = admin.get(f"/pos/till/{till}/catalogue.json").json()
    assert catalogue["zones"][0]["name"] == "Lekki Phase 1"
    queue = admin.get(f"/pos/till/{till}/incoming").text
    assert (
        "BOT-00001" in queue
        and "Transfer pending" in queue
        and "Accept and send to kitchen" in queue
    )
    bot_order = re.search(r"/incoming/([0-9a-f-]{36})/accept", queue)
    assert bot_order is not None
    r = _post(admin, f"/pos/till/{till}/incoming/{bot_order.group(1)}/accept", {"reference": ""})
    assert r.status_code == 422 and "transfer's reference" in html.unescape(r.text)
    r = _post(
        admin,
        f"/pos/till/{till}/incoming/{bot_order.group(1)}/accept",
        {"reference": "NIP/20261205/004819"},
    )
    assert "Accepted and sent to the kitchen." in r.text and "Nothing incoming" in r.text
    assert bot.get("/api/v1/pos/orders/chat-77", headers=bearer).json()["status"] == "completed"

    key_id = re.search(
        r"/pos/setup/bot/keys/([0-9a-f-]{36})/revoke", admin.get("/pos/setup?tab=bot").text
    )
    assert key_id is not None
    _post(admin, f"/pos/setup/bot/keys/{key_id.group(1)}/revoke")
    revoked = bot.get("/api/v1/pos/branches", headers=bearer, follow_redirects=False)
    assert revoked.status_code != 200
