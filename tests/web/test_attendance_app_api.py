"""Attendance in the app, and its offline setting on the web (Phase 14c, ADR 0036)."""

import uuid
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core import clock
from tests.conftest import csrf_token
from tests.notifications.test_app_api import _employee_phone

pytestmark = pytest.mark.db


def _form(fields: dict[str, str]) -> dict[str, tuple[None, str]]:
    """Multipart fields, as the app sends them."""
    return {k: (None, v) for k, v in fields.items()}


def test_clock_offline_from_the_app_once_the_admin_allows_it(
    client: TestClient, installed: Any
) -> None:
    phone = _employee_phone(client, installed)  # the admin client is signed in on the web
    today = client.get("/api/v1/attendance/today", headers=phone).json()
    assert today["offline"] == {"allowed": False, "limit_hours": 24}
    assert today["clocked_in"] is False and today["geofence"] is None

    stored = {
        "action": "in",
        "recorded_at": (clock.now() - timedelta(minutes=10)).isoformat(),
        "event_id": str(uuid.uuid4()),
    }
    r = client.post("/api/v1/attendance/clock", files=_form(stored), headers=phone)
    assert r.status_code == 409 and "switched off" in r.text

    page = client.get("/attendance/settings")
    assert page.status_code == 200 and "Allow offline clock-in" in page.text
    r = client.post(
        "/attendance/settings/app",
        data={"offline_clock_in": "1", "offline_limit_hours": "99", "reminder_on": "1"},
        headers={"X-CSRF-Token": csrf_token(client)},
    )
    assert r.status_code == 422 and "Enter 1 to 72 hours." in r.text
    r = client.post(
        "/attendance/settings/app",
        data={
            "offline_clock_in": "1",
            "offline_limit_hours": "24",
            "reminder_on": "1",
            "reminder_minutes": "15",
        },
        headers={"X-CSRF-Token": csrf_token(client)},
        follow_redirects=False,
    )
    assert r.status_code == 303

    r = client.post("/api/v1/attendance/clock", files=_form(stored), headers=phone)
    assert r.status_code == 200, r.text
    record_id = r.json()["record_id"]
    assert r.json()["day"]["offline_in"] is True
    resent = client.post("/api/v1/attendance/clock", files=_form(stored), headers=phone)
    assert resent.json()["record_id"] == record_id
    r = client.post("/api/v1/attendance/clock", files=_form({"action": "out"}), headers=phone)
    assert r.status_code == 200 and r.json()["day"]["clock_out"] is not None

    days = client.get("/api/v1/attendance/days", headers=phone).json()["days"]
    assert days[0]["offline_in"] is True and days[0]["offline_out"] is False
    r = client.post(
        "/api/v1/attendance/clock",
        files=_form({"action": "in", "recorded_at": "yesterday", "event_id": "x"}),
        headers=phone,
    )
    assert r.status_code == 422
    assert client.get("/api/v1/attendance/days?month=13", headers=phone).status_code == 422
