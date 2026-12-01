"""The phone app's sign-in and inbox API, and the inbox pages (Phase 14a, ADR 0036)."""

from typing import Any

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import session_scope
from app.identity.models import User
from app.notifications import service
from app.notifications.models import Notification
from tests.conftest import _fresh_code, csrf_token, sign_in
from tests.identity.test_accounts import EMPLOYEE_PASSWORD
from tests.web.test_hr_screens import _add_and_invite

pytestmark = pytest.mark.db

PHONE = "Amaka's iPhone"
EMAIL = "amaka@adeyemiholdings.ng"


def _sign_in(client: TestClient, email: str, password: str) -> dict[str, Any]:
    r = client.post(
        "/api/v1/auth/sign-in",
        json={"email": email, "password": password, "device_name": PHONE},
    )
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    assert body["token"].startswith("kxd_")
    return body


def _employee_phone(client: TestClient, installed: Any) -> dict[str, str]:
    """An employee (no two-step) signed in on the app; the admin client stays on the web."""
    sign_in(client, installed.admin_email, installed.admin_password, installed.admin_secret)
    _add_and_invite(client, EMAIL)
    body = _sign_in(TestClient(client.app), EMAIL, EMPLOYEE_PASSWORD)
    assert body["status"] == "signed_in"
    return {"Authorization": f"Bearer {body['token']}"}


def test_the_app_signs_in_with_two_step_and_stays_signed_in(
    client: TestClient, installed: Any
) -> None:
    body = _sign_in(client, installed.admin_email, installed.admin_password)
    assert body["status"] == "two_step_required"  # the super admin uses two-step
    auth = {"Authorization": f"Bearer {body['token']}"}
    assert client.get("/api/v1/me", headers=auth).status_code == 401  # not until verified
    code = _fresh_code(pyotp.TOTP(installed.admin_secret))
    r = client.post("/api/v1/auth/two-step", json={"code": code}, headers=auth)
    assert r.status_code == 200, r.text
    assert client.get("/api/v1/me", headers=auth).json()["authenticated_with"] == "device"
    sessions = client.get("/api/v1/me/sessions", headers=auth).json()["sessions"]
    assert any(s["name"] == f"{PHONE} (Kxmeleon app)" and s["current"] for s in sessions)
    # The token is only a bearer token: as a cookie it signs nobody in.
    client.cookies.set("kx_session", body["token"])
    assert client.get("/", follow_redirects=False).status_code == 303
    client.cookies.clear()


def test_wrong_passwords_and_bad_push_tokens_are_refused(
    client: TestClient, installed: Any
) -> None:
    r = client.post(
        "/api/v1/auth/sign-in", json={"email": installed.admin_email, "password": "wrong"}
    )
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_credentials"
    auth = _employee_phone(client, installed)
    r = client.put("/api/v1/me/push-token", json={"token": "not-a-token"}, headers=auth)
    assert r.status_code == 422
    r = client.put("/api/v1/me/push-token", json={"token": "ExponentPushToken[xyz]"}, headers=auth)
    assert r.status_code == 200


def test_revoking_the_phone_signs_it_out(client: TestClient, installed: Any) -> None:
    auth = _employee_phone(client, installed)
    sessions = client.get("/api/v1/me/sessions", headers=auth).json()["sessions"]
    phone = next(s for s in sessions if s["current"])
    r = client.post(f"/api/v1/me/sessions/{phone['id']}/revoke", headers=auth)
    assert r.status_code == 200, r.text
    assert client.get("/api/v1/me", headers=auth).status_code == 401


def test_the_inbox_on_the_web_and_in_the_app(client: TestClient, installed: Any) -> None:
    auth = _employee_phone(client, installed)
    with session_scope() as db:
        employee = db.scalars(select(User.id).where(User.email == EMAIL)).one()
        admin = db.scalars(select(User.id).where(User.email == installed.admin_email)).one()
        for user_id in (employee, admin):
            service.notify(
                db,
                [user_id],
                "decision",
                "Your expense claim EXP-00031 was approved",
                link="/expenses",
            )
    assert client.get("/api/v1/notifications/summary", headers=auth).json()["unread"] == 1
    [row] = client.get("/api/v1/notifications", headers=auth).json()["notifications"]
    assert row["title"] == "Your expense claim EXP-00031 was approved"
    r = client.post(f"/api/v1/notifications/{row['id']}/read", headers=auth)
    assert r.json() == {"link": "/expenses"}
    assert client.get("/api/v1/notifications/summary", headers=auth).json()["unread"] == 0

    # On the web (the admin's own copy): the page, opening it, and the approvals inbox.
    page = client.get("/notifications")
    assert page.status_code == 200
    assert "Your expense claim EXP-00031 was approved" in page.text
    with session_scope() as db:
        mine = db.scalars(select(Notification.id).where(Notification.user_id == admin)).one()
    r = client.post(
        f"/notifications/{mine}/open",
        data={"csrf_token": csrf_token(client)},
        follow_redirects=False,
    )
    assert r.headers["location"] == "/expenses"
    assert client.get("/approvals").status_code == 200
    # Someone else's notification can't be read through the API.
    r = client.post(f"/api/v1/notifications/{mine}/read", headers=auth)
    assert r.status_code == 404
