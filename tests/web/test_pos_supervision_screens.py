"""Supervision through the browser's eyes (Phase 15c): a supervisor's PIN on the till
approves a discount (a wrong PIN is refused and logged), the sale goes through at the
discounted price, a refund is given from the sale's page, the approvals log and its CSV
show all of it, a text receipt is queued, and the loyalty and text-message setup tabs
render and save."""

import html
import uuid
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.authz import engine
from app.authz.models import Role, RoleAssignment
from app.core import clock
from app.core.db import session_scope
from app.identity import passwords
from app.identity.models import User
from app.modules.pos.models import PosSettings, SaleLine, SupervisorPin
from app.sms.models import SmsOutbox
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)
from tests.web.test_pos_screens import _post
from tests.web.test_pos_till_screens import _json, _ready, _tender

pytestmark = pytest.mark.db


def _supervisor() -> str:
    """Bisi, a POS Manager (any branch) with PIN 2580."""
    with session_scope() as db:
        user = User(email="bisi@adeyemiholdings.ng", full_name="Bisi Adeyemi", status="active")
        db.add(user)
        db.flush()
        role = db.scalars(select(Role).where(Role.template_key == "pos_manager")).one()
        db.add(
            RoleAssignment(
                user_id=user.id,
                role_id=role.id,
                valid_from=clock.now() - timedelta(minutes=1),
                reason="test",
            )
        )
        db.add(SupervisorPin(user_id=user.id, pin_hash=passwords.hash_password("2580")))
        engine.bump_version(db)
        return str(user.id)


def test_discount_refund_and_the_log(admin: TestClient) -> None:  # noqa: F811
    till, product = _ready(admin)
    bisi = _supervisor()
    _post(admin, f"/pos/tills/{till}/open", {"opening_float": "1000"})
    assert admin.get(f"/pos/till/{till}/supervisors.json").json()["supervisors"] == [
        {"id": bisi, "name": "Bisi Adeyemi"}
    ]
    ask: dict[str, Any] = {
        "kind": "line_discount",
        "supervisor_id": bisi,
        "pin": "0000",
        "product_id": product,
        "basis": "percent",
        "value": "50",
    }
    r = _json(admin, f"/pos/till/{till}/approvals", ask)
    assert r.status_code == 403 and r.json()["errors"]["pin"] == "Wrong PIN."
    approval = _json(admin, f"/pos/till/{till}/approvals", {**ask, "pin": "2580"}).json()[
        "approval_id"
    ]
    r = _json(
        admin,
        f"/pos/till/{till}/sales",
        {
            "client_ref": str(uuid.uuid4()),
            "lines": [{"product_id": product, "quantity": "2", "discount_approval": approval}],
            "payments": [{"tender_id": _tender("cash"), "amount": "200"}],
        },
    )
    assert r.status_code == 200, r.text
    sale_id = r.json()["sale_id"]
    page = html.unescape(admin.get(f"/pos/sales/{sale_id}").text)
    assert "Discounts" in page and "(₦200.00)" in page and "Refund" in page

    form = admin.get(f"/pos/sales/{sale_id}/refund").text
    assert "What's coming back" in form and "Bisi Adeyemi" in form
    with session_scope() as db:
        line_id = str(db.scalars(select(SaleLine.id)).one())
    data = {
        f"qty_{line_id}": "1",
        f"amount_{_tender('cash')}": "100",
        "reason": "Packaging torn",
        "supervisor_id": bisi,
        "pin": "1111",
    }
    r = _post(admin, f"/pos/sales/{sale_id}/refund", {**data, f"amount_{_tender('cash')}": "90"})
    assert r.status_code == 422 and "must come to the refund" in r.text  # before any PIN
    r = _post(admin, f"/pos/sales/{sale_id}/refund", data)
    assert r.status_code == 422 and "Wrong PIN." in r.text
    r = _post(admin, f"/pos/sales/{sale_id}/refund", {**data, "pin": "2580"})
    assert r.status_code == 200 and "Refund RF-00001 given." in r.text and "Part refunded" in r.text

    log = html.unescape(admin.get("/pos/approvals").text)
    assert "Not used" not in log
    assert "Discount 50% on Delivery packaging" in log and "Packaging torn" in log
    assert log.count("Wrong PIN") >= 3  # two rows and the KPI
    csv = admin.get("/pos/approvals.csv").content.decode("utf-8-sig")
    assert csv.splitlines()[0].startswith("Time,Till,Sale,What")
    assert "Refund" in csv and "Packaging torn" in csv

    r = _post(admin, f"/pos/sales/{sale_id}/text", {"phone": "0803 123 4567", "back": "sale"})
    assert r.status_code == 200 and "Text receipt queued." in r.text
    with session_scope() as db:
        assert db.scalars(select(SmsOutbox.to_number)).one() == "+2348031234567"
    texts = admin.get("/pos/setup?tab=texts").text
    assert "+2348031234567" in texts and "No provider yet" in texts


def test_loyalty_settings(admin: TestClient) -> None:  # noqa: F811
    page = admin.get("/pos/setup?tab=loyalty").text
    assert "Loyalty points" in page and "earns 45 points" in page
    r = _post(
        admin,
        "/pos/setup/loyalty",
        {"spend_per_point": "0", "point_value": "1", "expiry_months": "99"},
    )
    assert r.status_code == 422 and "Enter more than 0." in r.text and "1 to 60" in r.text
    r = _post(
        admin,
        "/pos/setup/loyalty",
        {"loyalty_on": "1", "spend_per_point": "50", "point_value": "2", "expiry_months": "6"},
    )
    assert r.status_code == 200 and "Loyalty settings saved." in r.text
    with session_scope() as db:
        row = db.get(PosSettings, 1)
        assert row is not None and (row.loyalty_spend_per_point, row.loyalty_expiry_months) == (
            50,
            6,
        )
