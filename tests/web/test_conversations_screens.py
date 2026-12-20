"""Customer conversations, 19a screens (ADR 0042): settings save the reading token without
showing it, list Chatwoot's inboxes and open the drawer on Edit; the conversations page
lists a copied chat, opens it read-only with Open in Chatwoot, and passes its photo
through; the webhook address needs its secret key."""

import html
import json
import re
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import session_scope
from app.modules.chatbot import chatwoot
from app.modules.chatbot import common as bot_common
from app.modules.conversations import routes_webhook, sync
from app.modules.conversations.models import ConversationChat, ConversationInbox
from tests.conftest import csrf_token
from tests.conversations.conftest import ADMIN_TOKEN, Account
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.db


def _post(client: TestClient, url: str, data: dict[str, Any]) -> Any:
    return client.post(url, data={**data, "csrf_token": csrf_token(client)})


def _text(page: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(page)))


def _the_webhook_needs_its_key(
    admin: TestClient,  # noqa: F811
    queued: list[tuple[str, int | None]],
) -> None:
    """The webhook address only works with its key; the body only names the chat."""
    page = _post(admin, "/conversations/settings/webhook", {}).text
    address = re.search(r'data-copy="(http[^"]+)"', page)
    assert address is not None
    assert address.group(1).startswith("http://localhost:8000/webhooks/chatwoot/conversations/")
    path = urlsplit(address.group(1)).path
    anonymous = TestClient(admin.app, base_url="http://localhost:8000")
    body = json.dumps(
        {"event": "message_created", "conversation": {"display_id": 101, "inbox_id": 5}}
    )
    wrong = path.rsplit("/", 1)[0] + "/not-the-key"
    assert anonymous.post(wrong, content=body).status_code == 404
    r = anonymous.post(path, content=body, headers={"content-type": "application/json"})
    assert r.status_code == 200 and queued[-1] == ("refresh", 101)
    assert anonymous.post(path, content=b"{not json").status_code == 400


@pytest.fixture()
def fake() -> Iterator[Account]:
    with session_scope() as db:
        row = bot_common.settings(db)
        row.chatwoot_url, row.chatwoot_account_id = "https://chat.example.ng", 3
    account = Account()
    chatwoot.set_transport(httpx.MockTransport(account.handle))
    try:
        yield account
    finally:
        chatwoot.set_transport(None)


def test_settings_then_a_chat_read_only(
    admin: TestClient,  # noqa: F811
    fake: Account,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queued: list[tuple[str, int | None]] = []
    monkeypatch.setattr(routes_webhook, "dispatch", lambda a, c: queued.append((a, c)))
    page = _text(admin.get("/conversations").text)
    assert "Nothing to show yet" in page
    r = _post(admin, "/conversations/settings/sync", {"copy_days": "30", "reader_token": "nope"})
    assert r.status_code == 422
    r = _post(
        admin, "/conversations/settings/sync", {"copy_days": "30", "reader_token": ADMIN_TOKEN}
    )
    page = r.text
    assert "Saved." in page and ADMIN_TOKEN not in page and "••••1234" in page
    page = _post(admin, "/conversations/settings/check", {}).text
    assert queued == [("sync", None)]
    text = _text(page)
    assert "Sherpackage WhatsApp" in text and "Not supported yet" in text
    assert "All-branch staff only" in text
    with session_scope() as db:
        facebook = db.scalars(
            select(ConversationInbox.id).where(ConversationInbox.inbox_id == 5)
        ).one()
    drawer = _text(admin.get(f"/conversations/settings?edit={facebook}").text)
    assert "Edit inbox" in drawer and "Facebook Sherpackage" in drawer
    assert "Staff at these branches see its chats." in drawer
    r = _post(admin, f"/conversations/settings/inboxes/{facebook}", {"shown": "on"})
    assert "Inbox saved." in r.text

    # A chat with a note and a photo is copied, then opened.
    fake.chat(101, 5, "Ngozi Eze", assignee="Amaka")
    fake.say(101, "Customer prefers delivery after 6pm", kind=1, private=True, sender="agent")
    fake.say(
        101,
        "Here is the receipt",
        files=[
            {
                "file_type": "image",
                "data_url": "https://chat.example.ng/rails/active_storage/blobs/r.png",
            }
        ],
    )
    with session_scope() as db:
        sync.sync_all(db)
        chat_id = db.scalars(
            select(ConversationChat.id).where(ConversationChat.chatwoot_id == 101)
        ).one()
    page = admin.get("/conversations").text
    assert "Ngozi Eze" in page and "Here is the receipt" in page
    page = admin.get(f"/conversations?c={chat_id}").text
    text = _text(page)
    assert "reply in Chatwoot" in text
    assert "Private note · Amaka: Customer prefers delivery after 6pm" in text
    assert "https://chat.example.ng/app/accounts/3/conversations/101" in page
    assert "+234 803 ••• 2222" in text
    photo = re.search(rf'src="(/conversations/{chat_id}/files/[^"]+)"', page)
    assert photo is not None
    r = admin.get(photo.group(1))
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert admin.get(f"/conversations/{chat_id}/files/{chat_id}/0").status_code == 404

    _the_webhook_needs_its_key(admin, queued)
