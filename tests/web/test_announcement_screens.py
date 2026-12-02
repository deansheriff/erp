"""Announcements on the web and in the app (Phase 14b, ADR 0036)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.conftest import csrf_token
from tests.notifications.test_app_api import _employee_phone

pytestmark = pytest.mark.db


def test_post_on_the_web_and_acknowledge_in_the_app(client: TestClient, installed: Any) -> None:
    phone = _employee_phone(client, installed)  # the admin client is signed in on the web
    assert 'href="/announcements"' in client.get("/").text
    page = client.get("/announcements/new")
    assert page.status_code == 200 and "Everyone" in page.text

    r = client.post(
        "/announcements/new",
        data={"title": " ", "body": "", "audience": "everyone"},
        files={"file": ("", b"", "application/octet-stream")},
        headers={"X-CSRF-Token": csrf_token(client)},
    )
    assert r.status_code == 422 and "Give it a title." in r.text
    r = client.post(
        "/announcements/new",
        data={
            "title": "Year-end closing schedule",
            "body": "Expense claims close on 18 December.",
            "audience": "everyone",
            "requires_ack": "1",
        },
        files={"file": ("calendar.txt", b"18 December: claims close", "text/plain")},
        headers={"X-CSRF-Token": csrf_token(client)},
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text[:400]
    detail_url = r.headers["location"].split("?")[0]
    announcement_id = detail_url.rsplit("/", 1)[1]

    feed = client.get("/api/v1/announcements", headers=phone).json()
    assert feed["to_acknowledge"] == 1 and feed["can_post"] is False
    item = client.get(f"/api/v1/announcements/{announcement_id}", headers=phone).json()
    assert item["body"] == "Expense claims close on 18 December."
    assert [f["name"] for f in item["files"]] == ["calendar.txt"]
    r = client.post(f"/api/v1/announcements/{announcement_id}/acknowledge", headers=phone)
    assert r.status_code == 200
    assert client.get("/api/v1/announcements/audience", headers=phone).status_code == 403

    page = client.get(f"{detail_url}?who=done")
    assert page.status_code == 200
    assert "1</span> of 1 acknowledged" in page.text and "Acknowledged (1)" in page.text
    acks = client.get(f"/api/v1/announcements/{announcement_id}/acknowledgements", headers=phone)
    assert acks.status_code == 404  # only the poster sees who acknowledged
    assert client.get("/announcements?tab=mine").status_code == 200
