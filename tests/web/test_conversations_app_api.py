"""Customer conversations in the phone app (ADR 0042, 19e): an employee's phone sees none
of it without the permission; with it, the list, a chat and its photo, replying, notes, the
person's own Chatwoot token, assigning and resolving, WhatsApp's templates and the customer.
The rules themselves are tested in tests/conversations; this checks the phone gets them."""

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
from app.identity.models import User
from app.modules.conversations import sync
from app.modules.conversations.models import (
    ConversationChat,
    ConversationInbox,
    ConversationTemplate,
)
from tests.conversations.conftest import ADMIN_TOKEN, PNG, Account
from tests.notifications.test_app_api import EMAIL, _employee_phone
from tests.web.test_conversations_screens import _post, fake  # noqa: F401  (fixture)

pytestmark = pytest.mark.db

API = "/api/v1/conversations"


@pytest.fixture()
def phone(client: TestClient, installed: Any) -> dict[str, str]:
    """An employee signed in on the app; `client` itself is the admin, on the web."""
    return _employee_phone(client, installed)


def _allow() -> None:
    with session_scope() as db:
        user = db.scalars(select(User.id).where(User.email == EMAIL)).one()
        role = db.scalars(select(Role.id).where(Role.template_key == "conversations_manager")).one()
        since = clock.now() - timedelta(minutes=1)
        db.add(RoleAssignment(user_id=user, role_id=role, valid_from=since, reason="test"))
        db.flush()
        engine.bump_version(db)


def _copy(client: TestClient, inbox_id: int, number: int) -> uuid.UUID:
    _post(client, "/conversations/settings/sync", {"copy_days": "30", "reader_token": ADMIN_TOKEN})
    with session_scope() as db:
        sync.sync_all(db)
        db.scalars(
            select(ConversationInbox).where(ConversationInbox.inbox_id == inbox_id)
        ).one().shown = True
    with session_scope() as db:
        sync.sync_all(db)
        return db.scalars(
            select(ConversationChat.id).where(ConversationChat.chatwoot_id == number)
        ).one()


def _form(**fields: str) -> dict[str, tuple[None, str]]:
    return {k: (None, v) for k, v in fields.items()}


def test_without_the_permission(
    client: TestClient,
    phone: dict[str, str],
    fake: Account,  # noqa: F811
) -> None:
    fake.chat(1101, 5, "Amaka Obi")
    chat_id = _copy(client, 5, 1101)
    r = client.get(f"{API}/summary", headers=phone)
    assert r.status_code == 200 and r.json() == {"can_read": False, "waiting": 0}
    for path in ("", f"/{chat_id}", f"/{chat_id}/customer", f"/{chat_id}/templates"):
        assert client.get(f"{API}{path}", headers=phone).status_code == 403, path
    r = client.post(f"{API}/{chat_id}/reply", files=_form(content="Hello"), headers=phone)
    assert r.status_code == 403


def test_a_chat_from_the_phone(  # noqa: PLR0915
    client: TestClient,
    phone: dict[str, str],
    fake: Account,  # noqa: F811
) -> None:
    fake.chat(1201, 5, "Ngozi Phone", ago=timedelta(0))
    url = "https://chat.example.ng/rails/active_storage/blobs/r.png"
    fake.say(1201, "", files=[{"file_type": "image", "data_url": url}])
    chat_id = _copy(client, 5, 1201)
    _allow()
    at = f"{API}/{chat_id}"

    before = client.get(f"{API}/summary", headers=phone).json()
    assert before["can_read"] and before["waiting"] >= 1
    listing = client.get(f"{API}?q=ngozi+phone", headers=phone).json()
    (row,) = listing["chats"]
    assert row["id"] == str(chat_id) and row["channel"] == "facebook" and row["unread"]
    assert row["assignee"] is None and not row["mine"]
    assert listing["counts"]["open"] == 1 and listing["set_up"]
    assert client.get(f"{API}?q=ngozi+phone&tab=resolved", headers=phone).json()["chats"] == []

    chat = client.get(at, headers=phone).json()
    assert chat["changed"] and chat["name"] == "Ngozi Phone"
    assert chat["reply"]["may_reply"] and not chat["reply"]["has_token"]
    photo = chat["messages"][-1]["files"][0]
    assert photo["type"] == "image" and "chat.example.ng" not in photo["url"]
    # The photo comes from the web's address, with the phone's token and only with it.
    r = client.get(photo["url"], headers=phone)
    assert r.status_code == 200 and r.content == PNG
    # Nothing new since.
    r = client.get(f"{at}?seen={chat['version']}", headers=phone)
    assert r.json() == {"changed": False, "version": chat["version"]}

    # Their own Chatwoot token first; it never comes back.
    r = client.post(f"{at}/reply", files=_form(content="Hello"), headers=phone)
    assert r.status_code == 409
    assert client.post(f"{at}/token", json={"token": "wrong"}, headers=phone).status_code in (
        409,
        422,
    )
    r = client.post(f"{at}/token", json={"token": "dayo-token-11112222"}, headers=phone)
    assert r.status_code == 200 and "dayo-token" not in r.text
    assert r.json()["reply"]["sender"] == "Dayo Chatwoot"

    # What can't be sent says why; a reply takes the chat, a note with a photo doesn't show.
    r = client.post(f"{at}/reply", files=_form(content=" "), headers=phone)
    assert r.status_code == 422
    assert r.json()["error"]["fields"] == {"content": "Write the message."}
    fake.down = True
    assert client.post(f"{at}/reply", files=_form(content="Hi"), headers=phone).status_code == 409
    fake.down = False
    r = client.post(f"{at}/reply", files=_form(content="Good morning"), headers=phone)
    assert r.status_code == 200, r.text
    sent = r.json()
    assert sent["messages"][-1]["content"] == "Good morning" and sent["warning"] is None
    assert sent["messages"][-1]["kind"] == "outgoing" and sent["assignee"] == "Dayo Chatwoot"
    me = next(p for p in sent["reply"]["people"] if p["me"])
    assert sent["reply"]["assignee_id"] == me["id"] and not sent["reply"]["bot_inbox"]
    (row,) = client.get(f"{API}?q=ngozi+phone", headers=phone).json()["chats"]
    assert row["mine"]
    r = client.post(
        f"{at}/reply",
        files={**_form(content="Trade customer", mode="note"), "file": ("p.png", PNG)},
        headers=phone,
    )
    assert r.json()["messages"][-1]["kind"] == "note"
    after = client.get(f"{API}/summary", headers=phone).json()
    assert after["waiting"] == before["waiting"] - 1

    r = client.post(f"{at}/status", json={"status": "resolved"}, headers=phone)
    assert r.json()["status"] == "resolved" and r.json()["reply"]["resolved"]
    assert client.post(f"{at}/status", json={"status": "gone"}, headers=phone).status_code == 422
    r = client.post(f"{at}/assign", json={"user_id": None}, headers=phone)
    assert r.status_code == 200 and r.json()["assignee"] is None
    r = client.post(f"{at}/assign", json={"user_id": str(uuid.uuid4())}, headers=phone)
    assert r.status_code == 404
    assert client.get(f"{API}/{uuid.uuid4()}", headers=phone).status_code == 404


def test_a_template_and_the_customer(
    client: TestClient,
    phone: dict[str, str],
    fake: Account,  # noqa: F811
) -> None:
    number = "+2347055556666"
    fake.chat(1301, 4, "Tunde Phone", ago=timedelta(hours=30), phone=number)
    chat_id = _copy(client, 4, 1301)
    _allow()
    with session_scope() as db:
        for t in db.scalars(
            select(ConversationTemplate).where(ConversationTemplate.name == "item_back_in_stock")
        ):
            t.allowed = True
    at = f"{API}/{chat_id}"
    r = client.post(f"{at}/token", json={"token": "efe-token-33334444"}, headers=phone)
    chat = r.json()
    assert chat["reply"]["window_closed"] and chat["version"].endswith("-closed")
    (template,) = client.get(f"{at}/templates", headers=phone).json()["templates"]
    assert [b["field"] for b in template["blanks"]] == ["body_1", "body_2"]
    assert template["pieces"][:2] == [
        {"text": "Hello ", "field": None},
        {"text": "1", "field": "body_1"},
    ]
    send = {"template_id": template["id"], "values": {"body_1": "Tunde"}}
    r = client.post(f"{at}/template", json=send, headers=phone)
    assert r.status_code == 422 and r.json()["error"]["fields"] == {"body_2": "Fill this in."}
    send["values"]["body_2"] = "cooker"
    r = client.post(f"{at}/template", json=send, headers=phone)
    assert r.status_code == 200, r.text
    assert "Hello Tunde, the cooker you asked about is back." in r.json()["messages"][-1]["content"]

    # The customer: nobody yet, added from the phone, then unlinked and found again.
    panel = client.get(f"{at}/customer", headers=phone).json()
    assert panel["linked"] is None and panel["may_link"] and panel["phone"] == "+234 705 ••• 6666"
    r = client.post(f"{at}/customer/add", json={"name": " "}, headers=phone)
    assert r.status_code == 422 and "customer_name" in r.json()["error"]["fields"]
    r = client.post(f"{at}/customer/add", json={"name": "Tunde Phone"}, headers=phone)
    panel = r.json()
    assert r.status_code == 200 and panel["linked"]["name"] == "Tunde Phone"
    assert number not in r.text
    # A Conversations Manager doesn't read Finance's sales: orders, but no invoices.
    assert panel["orders"] == [] and panel["invoices"] is None and panel["owes"] is None
    panel = client.post(f"{at}/customer/unlink", headers=phone).json()
    assert panel["linked"] is None and len(panel["suggestions"]) == 1
    found = client.get(f"{at}/customer/search?q=tunde+ph", headers=phone).json()["customers"]
    assert [c["id"] for c in found] == [panel["suggestions"][0]["id"]]
    r = client.post(f"{at}/customer/link", json={"customer_id": found[0]["id"]}, headers=phone)
    assert r.json()["linked"]["code"] == found[0]["code"]
