"""Reports through the browser's eyes (Phase 15g): Today and every Reports tab render
for the administrator, with and without sales, and each downloads as CSV."""

import uuid

import pytest
from fastapi.testclient import TestClient

from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)
from tests.web.test_pos_screens import _post
from tests.web.test_pos_till_screens import _json, _ready, _tender

pytestmark = pytest.mark.db


def test_reports_render_and_download(admin: TestClient) -> None:  # noqa: F811
    empty = admin.get("/pos/today").text
    assert "Nothing sold yet." in empty and "Nothing waiting." in empty
    assert "No sales in this period" in admin.get("/pos/reports").text

    till, product = _ready(admin)
    _post(admin, f"/pos/tills/{till}/open", {"opening_float": "0"})
    r = _json(
        admin,
        f"/pos/till/{till}/sales",
        {
            "client_ref": str(uuid.uuid4()),
            "lines": [{"product_id": product, "quantity": "3"}],
            "payments": [{"tender_id": _tender("cash"), "amount": "600.00"}],
        },
    )
    assert r.status_code == 200

    today = admin.get("/pos/today").text
    assert "Sales by hour" in today and "Delivery packaging" in today and "<svg" in today
    page = admin.get("/pos/reports?range=today&group=product").text
    assert "Delivery packaging" in page and "Group by" in page and "₦600.00" in page
    for group in ("day", "branch", "till", "cashier", "section", "tender", "order_type"):
        assert admin.get(f"/pos/reports?range=today&group={group}").status_code == 200
    assert "VAT output" in admin.get("/pos/reports?tab=tax&range=month").text
    assert "Shift history" in admin.get("/pos/reports?tab=shifts&range=week").text

    for tab, first in (("sales", "Product,"), ("tax", "Branch,"), ("shifts", "Till,")):
        csv = admin.get(f"/pos/reports.csv?tab={tab}&range=today&group=product")
        assert csv.status_code == 200 and "attachment" in csv.headers["content-disposition"]
        assert csv.content.decode("utf-8-sig").startswith(first)
