"""Chat and the policy assistant for the app, and the socket with a device token (Phase
14f, ADR 0036)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tests.conftest import csrf_token
from tests.notifications.test_app_api import _employee_phone

pytestmark = pytest.mark.db


def _form(fields: dict[str, str]) -> dict[str, tuple[None, str]]:
    return {k: (None, v) for k, v in fields.items()}


def test_chat_from_the_app(client: TestClient, installed: Any) -> None:
    phone = _employee_phone(client, installed)  # the admin client is signed in on the web
    web = {"X-CSRF-Token": csrf_token(client)}
    assert client.get("/api/v1/chat", headers=phone).status_code == 200
    people = client.get("/api/v1/chat/people", headers=phone).json()["people"]
    admin = next(p for p in people if p["email"] == installed.admin_email)

    cid = client.post("/api/v1/chat/direct", json={"user_id": admin["user_id"]}, headers=phone)
    assert cid.status_code == 200, cid.text
    conversation = cid.json()["id"]
    again = client.post("/api/v1/chat/direct", json={"user_id": admin["user_id"]}, headers=phone)
    assert again.json()["id"] == conversation  # one conversation per pair

    sent = client.post(
        f"/api/v1/chat/{conversation}/messages",
        files=_form({"body": "Morning! Is the report ready?"}),
        headers=phone,
    )
    assert sent.status_code == 200, sent.text
    message = sent.json()
    assert message["mine"] and message["body"] == "Morning! Is the report ready?"
    empty = client.post(
        f"/api/v1/chat/{conversation}/messages", files=_form({"body": "  "}), headers=phone
    )
    assert empty.status_code == 422

    url = f"/api/v1/chat/{conversation}/messages/{message['id']}"
    reacted = client.post(f"{url}/react", json={"emoji": "👍"}, headers=phone).json()
    assert reacted["reactions"] == [
        {"emoji": "👍", "count": 1, "mine": True, "names": [reacted["sender"]]}
    ]
    edited = client.post(f"{url}/edit", json={"body": "Is the report ready?"}, headers=phone)
    assert edited.json()["edited"] is True
    assert client.post(f"{url}/shout", json={}, headers=phone).status_code == 404

    # The other side (here on the web session) reads it; the app sees the receipt.
    page = client.get(f"/api/v1/chat/{conversation}/messages").json()
    assert [m["body"] for m in page["messages"]] == ["Is the report ready?"]
    assert client.post(f"/api/v1/chat/{conversation}/read", headers=web).status_code == 200
    receipt = client.get(f"/api/v1/chat/{conversation}/messages", headers=phone).json()["receipt"]
    assert receipt["count"] == 1 and receipt["mine"]
    listed = client.get("/api/v1/chat", headers=phone).json()["conversations"]
    assert any(c["id"] == conversation for c in listed)

    group = client.post(
        "/api/v1/chat/groups",
        json={"title": "Month-end close", "member_ids": [admin["user_id"]]},
        headers=phone,
    ).json()["id"]
    details = client.get(f"/api/v1/chat/{group}", headers=phone).json()
    assert details["is_admin"] and len(details["members"]) == 2
    renamed = client.post(f"/api/v1/chat/{group}/rename", json={"title": "Close"}, headers=phone)
    assert renamed.status_code == 200
    assert client.get(f"/api/v1/chat/{group}", headers=phone).json()["title"] == "Close"
    assert client.post(f"/api/v1/chat/{group}/leave", json={}, headers=phone).status_code == 200
    assert client.get(f"/api/v1/chat/{group}", headers=phone).status_code == 404


def test_the_socket_takes_the_device_token(client: TestClient, installed: Any) -> None:
    phone = _employee_phone(client, installed)
    people = client.get("/api/v1/chat/people", headers=phone).json()["people"]
    admin = next(p for p in people if p["email"] == installed.admin_email)
    conversation = client.post(
        "/api/v1/chat/direct", json={"user_id": admin["user_id"]}, headers=phone
    ).json()["id"]

    with (
        pytest.raises(WebSocketDisconnect) as refused,
        client.websocket_connect(
            "/ws/chat", headers={"authorization": "Bearer kxd_not-a-real-token"}
        ) as ws,
    ):
        ws.receive_text()
    assert refused.value.code == 4401
    # Only the cookie is checked against the Origin: a page can't send the token.
    with client.websocket_connect("/ws/chat", headers={**phone, "origin": "https://x.example"}):
        pass

    # A native app may send no Origin at all.
    with client.websocket_connect("/ws/chat", headers=phone) as ws:
        r = client.post(
            f"/api/v1/chat/{conversation}/messages",
            files=_form({"body": "Ready now"}),
            headers={"X-CSRF-Token": csrf_token(client)},
        )
        assert r.status_code == 200, r.text
        notices = [ws.receive_json(), ws.receive_json()]  # the message, then the inbox notice
        notice = next(n for n in notices if n["type"] == "message")
        assert notice["conversation"] == conversation
        assert {n["type"] for n in notices} == {"message", "notification"}
        assert "Ready now" not in str(notices)


def test_the_assistant_from_the_app(client: TestClient, installed: Any) -> None:
    phone = _employee_phone(client, installed)
    overview = client.get("/api/v1/assistant", headers=phone)
    assert overview.status_code == 200, overview.text
    assert overview.json()["unavailable"]  # off until a Super Administrator turns it on
    asked = client.post(
        "/api/v1/assistant",
        json={"question": "How many days of annual leave do I get?"},
        headers=phone,
    )
    # No policy in the library covers it, so nothing is sent to a provider.
    assert asked.status_code == 200, asked.text
    assert asked.json() == {
        "id": None,
        "found": False,
        "question": "How many days of annual leave do I get?",
    }
    short = client.post("/api/v1/assistant", json={"question": "hi"}, headers=phone)
    assert short.status_code == 422
    assert (
        client.get(
            "/api/v1/assistant/0195a1f2-0000-7000-8000-000000000000", headers=phone
        ).status_code
        == 404
    )
