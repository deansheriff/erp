"""Leave, expenses, payslips, people and approvals for the app (Phase 14e, ADR 0036)."""

import uuid
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core import clock
from tests.conftest import csrf_token
from tests.notifications.test_app_api import _employee_phone

pytestmark = pytest.mark.db


def test_the_app_reads_leave_expenses_payslips_and_people(
    client: TestClient, installed: Any
) -> None:
    phone = _employee_phone(client, installed)

    leave = client.get("/api/v1/leave", headers=phone)
    assert leave.status_code == 200, leave.text
    types = leave.json()["types"]
    assert types and leave.json()["year"] == clock.today().year
    monday = clock.today() + timedelta(days=7 - clock.today().weekday() + 7)
    preview = client.post(
        "/api/v1/leave/preview",
        json={
            "leave_type_id": types[0]["id"],
            "start": monday.isoformat(),
            "end": (monday + timedelta(days=1)).isoformat(),
        },
        headers=phone,
    )
    assert preview.status_code == 200, preview.text
    assert "days" in preview.json()

    categories = client.get("/api/v1/expenses/categories", headers=phone)
    assert categories.status_code == 200 and categories.json()["categories"]
    assert client.get("/api/v1/expenses", headers=phone).json()["documents"] == []

    slips = client.get("/api/v1/payslips", headers=phone)
    assert slips.status_code == 200 and slips.json()["payslips"] == []
    assert client.get(f"/api/v1/payslips/{uuid.uuid4()}", headers=phone).status_code == 404

    people = client.get("/api/v1/people", headers=phone).json()
    assert people["total"] >= 1
    first = people["people"][0]
    assert (
        client.get(f"/api/v1/people/{first['id']}", headers=phone).json()["name"] == first["name"]
    )
    assert client.get(f"/api/v1/people/{uuid.uuid4()}", headers=phone).status_code == 404

    assert client.get(f"/api/v1/approvals/leave/{uuid.uuid4()}", headers=phone).status_code == 404
    assert client.get(f"/api/v1/approvals/nothing/{uuid.uuid4()}", headers=phone).status_code == 404


def _form(fields: dict[str, str]) -> dict[str, tuple[None, str]]:
    return {k: (None, v) for k, v in fields.items()}


PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
    b"\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00"
    b"\x00\x00\x00IEND\xaeB`\x82"
)


def test_request_in_the_app_and_decide_in_the_app(client: TestClient, installed: Any) -> None:
    phone = _employee_phone(client, installed)  # the admin client is signed in on the web
    admin = {"X-CSRF-Token": csrf_token(client)}
    leave = client.get("/api/v1/leave", headers=phone).json()
    unpaid = next(t for t in leave["types"] if not t["has_balance"])
    monday = clock.today() + timedelta(days=7 - clock.today().weekday() + 7)
    r = client.post(
        "/api/v1/leave",
        json={
            "leave_type_id": unpaid["id"],
            "start": monday.isoformat(),
            "end": monday.isoformat(),
            "reason": "Family event",
        },
        headers=phone,
    )
    assert r.status_code == 200, r.text
    request_id = r.json()["id"]
    assert r.json()["status"] == "pending" and r.json()["can_cancel"]

    waiting = client.get("/api/v1/approvals").json()["items"]
    assert any(i["kind"] == "leave" and i["id"] == request_id for i in waiting)
    detail = client.get(f"/api/v1/approvals/leave/{request_id}").json()
    assert detail["title"] == unpaid["name"] and detail["text"] == "Family event"
    assert detail["decisions"] == ["approve", "reject"]
    bad = client.post(
        f"/api/v1/approvals/leave/{request_id}", json={"decision": "return"}, headers=admin
    )
    assert bad.status_code == 404
    r = client.post(
        f"/api/v1/approvals/leave/{request_id}", json={"decision": "approve"}, headers=admin
    )
    assert r.status_code == 200, r.text
    mine = client.get("/api/v1/leave", headers=phone).json()
    assert next(x for x in mine["upcoming"] if x["id"] == request_id)["status"] == "approved"
    assert client.post(f"/api/v1/leave/{request_id}/cancel", headers=phone).status_code == 200

    category = client.get("/api/v1/expenses/categories", headers=phone).json()["categories"][0]
    claim = client.post(
        "/api/v1/expenses/claims",
        files={
            **_form(
                {
                    "date": clock.today().isoformat(),
                    "category_id": category["id"],
                    "description": "Taxi to the client",
                    "amount": "4500",
                }
            ),
            "receipt": ("receipt.png", PNG, "image/png"),
        },
        headers=phone,
    )
    assert claim.status_code == 200, claim.text
    body = claim.json()
    assert body["status"] == "submitted" and body["total"] == "4500.00"
    assert body["lines"][0]["receipt_url"]
    item = client.get(f"/api/v1/approvals/expense/{body['id']}").json()
    assert item["decisions"] == ["approve", "return", "reject"]
    assert item["lines"][0]["amount"].endswith("4,500.00")
    nothing = client.post(
        "/api/v1/expenses/claims",
        files=_form({"date": "", "category_id": "", "description": "", "amount": ""}),
        headers=phone,
    )
    assert nothing.status_code == 422
    assert len(client.get("/api/v1/expenses", headers=phone).json()["documents"]) == 1
