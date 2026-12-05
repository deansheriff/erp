"""Offline selling through the browser's eyes (Phase 15e): the till page carries what it
needs offline and registers its service worker; the till sends a queued sale as JSON; a
late one waits on Late offline sales, where the administrator accepts it; the shift close
page waits for the queue."""

import html
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.core import clock
from app.modules.pos.models import OfflineSale, Shift
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)
from tests.web.test_pos_screens import _id, _post
from tests.web.test_pos_till_screens import _json, _ready, _tender

pytestmark = pytest.mark.db


def _sale(product: str, shift: str, *, hours_ago: float) -> dict[str, object]:
    return {
        "client_ref": str(uuid.uuid4()),
        "till_ref": "LAG-01-0001",
        "shift_id": shift,
        "sold_at": (clock.now() - timedelta(hours=hours_ago)).isoformat(),
        "order_type": "counter",
        "lines": [{"product_id": product, "quantity": "1", "price": "200.00"}],
        "payments": [{"tender_id": _tender("cash"), "amount": "200.00"}],
    }


def test_offline_selling_through_the_screens(admin: TestClient) -> None:  # noqa: F811
    sw = admin.get("/pos/sw.js")
    assert sw.status_code == 200 and "javascript" in sw.headers["content-type"]
    assert "kx-pos-v1" in sw.text

    till, product = _ready(admin)
    page = _post(admin, f"/pos/tills/{till}/open", {"opening_float": "0"}).text
    assert f'data-offline="/pos/till/{till}/offline-sales"' in page and "You're offline." in page
    assert admin.get(f"/pos/till/{till}/catalogue.json").json()["tenders"][0]["offline"] is True
    shift = _id(Shift, register_id=uuid.UUID(till))

    r = _json(admin, f"/pos/till/{till}/offline-sales", _sale(product, shift, hours_ago=1))
    assert r.status_code == 200 and r.json()["number"] == "POS-000001" and r.json()["held"] is None
    sale = admin.get(f"/pos/sales/{r.json()['sale_id']}").text
    assert "Kept offline on the till as LAG-01-0001" in html.unescape(sale)

    late = _sale(product, shift, hours_ago=40)
    r = _json(admin, f"/pos/till/{till}/offline-sales", late)
    assert r.status_code == 200 and "longer than 24" in r.json()["held"]
    r = _json(admin, f"/pos/till/{till}/offline-sales", {**late, "shift_id": str(uuid.uuid4())})
    assert r.status_code == 200 and r.json()["held"]  # a resend answers as the first time

    listing = admin.get("/pos/offline").text
    assert "Late offline sales" in listing and "LAG-01-0001" in listing
    held = _id(OfflineSale, status="waiting")
    drawer = admin.get(f"/pos/offline?open={held}").text
    assert "Accept and record the sale" in drawer and "marked late" in drawer
    r = _post(admin, f"/pos/offline/{held}/accept", {"reason": "no"})
    assert r.status_code == 422 and "Say why." in r.text
    r = _post(admin, f"/pos/offline/{held}/accept", {"reason": "The router was down"})
    assert r.status_code == 200 and "marked late" in html.unescape(r.text)
    assert "Nothing waiting" in r.text

    close = admin.get(f"/pos/shifts/{shift}/close").text
    assert 'x-data="shiftQueue"' in close and "Available once every sale is sent" in close
    accounts = admin.get("/pos/setup?tab=accounts").text
    assert "Hours a till can keep a sale offline" in accounts
