"""Customer conversations screens, 19a to 19c (ADR 0042): settings save the reading token without
showing it, list Chatwoot's inboxes and open the drawer on Edit; the conversations page
lists a copied chat, opens it with Open in Chatwoot, and passes its photo through; the
webhook address needs its secret key; the reply box asks for a token, sends, keeps what
didn't send, and follows changes; after WhatsApp's 24 hours it offers the templates a
manager switched on."""

import html
import json
import re
from collections.abc import Iterator
from datetime import timedelta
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
from app.modules.conversations.models import (
    ConversationChat,
    ConversationInbox,
    ConversationTemplate,
)
from tests.conftest import csrf_token
from tests.conversations.conftest import ADMIN_TOKEN, PNG, Account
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


def test_settings_then_a_chat(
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
    assert "Add your Chatwoot access token to reply" in text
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


HX = {"HX-Request": "true"}


def _send(client: TestClient, url: str, mode: str, content: str, file: Any = ("", b"")) -> Any:
    """As htmx sends the reply box: an upload carries the CSRF token in a header."""
    headers = {**HX, "X-CSRF-Token": csrf_token(client)}
    data = {"mode": mode, "content": content}
    return client.post(url, data=data, files={"file": file}, headers=headers)


def test_replying(admin: TestClient, fake: Account) -> None:  # noqa: F811, PLR0915
    fake.chat(601, 5, "Amaka Obi", ago=timedelta(0))  # newer than an earlier test's copy
    _post(admin, "/conversations/settings/sync", {"copy_days": "30", "reader_token": ADMIN_TOKEN})
    with session_scope() as db:
        sync.sync_all(db)
        inbox = db.scalars(select(ConversationInbox).where(ConversationInbox.inbox_id == 5)).one()
        inbox.shown = True
    with session_scope() as db:
        sync.sync_all(db)
        chat_id = db.scalars(
            select(ConversationChat.id).where(ConversationChat.chatwoot_id == 601)
        ).one()
    at = f"/conversations/{chat_id}"
    # First the person's own token, checked with Chatwoot and never shown again.
    r = _post(admin, f"{at}/token", {"token": "not-a-real-token"})
    assert r.status_code == 422 and "accept that token" in html.unescape(r.text)
    page = _post(admin, f"{at}/token", {"token": "dayo-token-11112222"}).text
    assert "dayo-token" not in page and 'id="reply-box"' in page
    assert "Sent as Dayo Chatwoot on Facebook" in _text(page)
    # Nothing new: an open page gets nothing back.
    poll = re.search(r'hx-get="([^"]+/thread\?[^"]+)"', page)
    assert poll is not None
    asked = html.unescape(poll.group(1))
    assert admin.get(asked, headers=HX).status_code == 204
    # WhatsApp's 24 hours ran out or started again: the notice comes back, not a new page.
    r = admin.get(asked.replace("closed=0", "closed=1"), headers=HX)
    assert r.status_code == 200 and "HX-Refresh" not in r.headers
    assert 'id="reply-notice" data-closed="0"' in r.text and 'id="reply-box"' not in r.text
    # A failed send keeps the words; a good one shows them and takes the chat.
    fake.down = True
    r = _send(admin, f"{at}/reply", "reply", "Good morning <Amaka>")
    assert r.status_code == 422 and "<html" not in r.text
    assert "Not sent." in r.text and "Good morning &lt;Amaka&gt;</textarea>" in r.text
    fake.down = False
    r = _send(admin, f"{at}/reply", "reply", "Good morning <Amaka>")
    assert r.status_code == 200 and "Not sent." not in r.text
    assert "Good morning &lt;Amaka&gt;</p>" in r.text and "></textarea>" in r.text
    assert fake.conversations[601]["meta"]["assignee"]["id"] == 41
    photo = ("cooker.png", PNG, "image/png")
    r = _send(admin, f"{at}/reply", "note", "Trade customer", photo)
    assert r.status_code == 200 and "Private note" in r.text
    r = _send(admin, f"{at}/reply", "reply", " ")
    assert r.status_code == 422 and "Write the message." in r.text
    # Rows open chats: the list's own refresh must not reach their links.
    page = admin.get("/conversations").text
    rows = re.search(r'<ul id="conversation-rows"[^>]*>', page)
    assert rows is not None and "hx-" not in rows.group(0)
    assert re.search(r'<div hx-get="[^"]+" hx-trigger="every 20s"', page)
    # The open page now hears of the change.
    r = admin.get(asked, headers=HX)
    assert r.status_code == 200 and 'id="chat-thread"' in r.text and "hx-swap-oob" in r.text
    # Status and assignment, by htmx and as an ordinary form.
    r = admin.post(
        f"{at}/status",
        data={"status": "resolved", "csrf_token": csrf_token(admin)},
        headers=HX,
    )
    assert "Reopen" in r.text and "This chat is resolved." in r.text
    assert fake.conversations[601]["status"] == "resolved"
    page = _post(admin, f"{at}/status", {"status": "open"}).text
    assert "<html" in page and "This chat is resolved." not in page
    _post(admin, f"{at}/assign", {"user": ""})
    assert fake.conversations[601]["meta"]["assignee"] is None
    assert _post(admin, f"{at}/assign", {"user": str(chat_id)}).status_code == 404
    # A message Chatwoot couldn't deliver says so.
    fake.messages[601][-2]["status"] = "failed"
    with session_scope() as db:
        sync.refresh_chat(db, 601)
    assert "Not delivered" in admin.get(f"/conversations?c={chat_id}").text


def _late_whatsapp(client: TestClient, fake: Account) -> tuple[Any, Any, dict[str, Any]]:
    """A chat nobody wrote in for 30 hours. Returns it, its inbox, and the templates."""
    fake.chat(701, 4, "Tunde Bakare", ago=timedelta(hours=30))
    _post(client, "/conversations/settings/sync", {"copy_days": "30", "reader_token": ADMIN_TOKEN})
    with session_scope() as db:
        sync.sync_all(db)
        inbox = db.scalars(select(ConversationInbox).where(ConversationInbox.inbox_id == 4)).one()
        inbox.shown = True
        inbox_id = inbox.id
    with session_scope() as db:
        sync.sync_all(db)
        chat = select(ConversationChat.id).where(ConversationChat.chatwoot_id == 701)
        named = select(ConversationTemplate.name, ConversationTemplate.id)
        return (
            db.scalars(chat).one(),
            inbox_id,
            {t.name: t.id for t in db.execute(named)},
        )


def test_whatsapp_templates(admin: TestClient, fake: Account) -> None:  # noqa: F811
    chat_id, inbox_id, templates = _late_whatsapp(admin, fake)
    stock, offer = templates["item_back_in_stock"], templates["december_offer"]
    at = f"/conversations/{chat_id}"
    page = _post(admin, f"{at}/token", {"token": "dayo-token-11112222"}).text
    assert "Choose a WhatsApp template to write to them again." in page
    assert "No templates are switched on for this inbox." in page

    # The WhatsApp inbox's panel lists them; one with a photo can't be ticked.
    panel = f"/conversations/settings?edit={inbox_id}"
    text = _text(admin.get(panel).text)
    assert "0 of 2 on" in text and "It starts with a photo. Send it from Chatwoot." in text
    box = re.search(rf'<input[^>]+name="template_{offer}"[^>]*>', admin.get(panel).text)
    assert box is not None and "disabled" in box.group(0)
    save = f"/conversations/settings/inboxes/{inbox_id}"
    ticked = {"shown": "on", "templates": "1", f"template_{stock}": "on"}
    assert "Inbox saved." in _post(admin, save, ticked).text
    assert "1 of 2 on" in _text(admin.get(panel).text)
    # Saved from somewhere that didn't list them, they stay as they are.
    _post(admin, save, {"shown": "on"})
    assert "1 of 2 on" in _text(admin.get(panel).text)

    # The picker: the switched-on one only, its examples, and its preview.
    page = admin.get(f"/conversations?c={chat_id}").text
    text = _text(page)
    assert "Item back in stock" in text and "December offer" not in text
    assert "For example: 2-burner cooker" in text and "Keep one" in text
    assert 'data-blank="body_2" data-empty="[Blank 2]"' in page

    def send(**fields: str) -> Any:
        data = {"template": str(stock), "csrf_token": csrf_token(admin), **fields}
        return admin.post(f"{at}/template", data=data, headers=HX)

    # A blank left out: its problem shows under it, with what was filled in kept.
    r = send(body_1="Tunde <b>")
    assert r.status_code == 422 and "<html" not in r.text and "Not sent." not in r.text
    assert "Fill this in." in r.text and 'value="Tunde &lt;b&gt;"' in r.text
    assert f'data-chosen="{stock}"' in r.text
    fake.down = True
    r = send(body_1="Tunde", body_2="cooker")
    assert r.status_code == 422 and "Not sent." in r.text and 'value="cooker"' in r.text
    fake.down = False
    r = send(body_1="Tunde", body_2="2-burner cooker")
    assert r.status_code == 200 and 'data-chosen=""' in r.text
    assert "Hello Tunde, the 2-burner cooker you asked about is back." in r.text
    assert fake.conversations[701]["meta"]["assignee"]["id"] == 41
    assert send(template="nonsense").status_code == 404
    # They answered: typing is open again and templates are refused.
    fake.say(701, "Yes please")
    with session_scope() as db:
        sync.refresh_chat(db, 701)
    r = send(body_1="Tunde", body_2="cooker")
    assert r.status_code == 422 and "You can type freely now" in html.unescape(r.text)
    assert 'id="reply-notice" data-closed="0"' in r.text


def test_the_customer_panel(admin: TestClient, fake: Account) -> None:  # noqa: F811
    fake.chat(901, 5, "Ifeoma Panel", ago=timedelta(0), phone="+2347011112222")
    _post(admin, "/conversations/settings/sync", {"copy_days": "30", "reader_token": ADMIN_TOKEN})
    with session_scope() as db:
        sync.sync_all(db)
        inbox = db.scalars(select(ConversationInbox).where(ConversationInbox.inbox_id == 5)).one()
        inbox.shown = True
    with session_scope() as db:
        sync.sync_all(db)
        chat_id = db.scalars(
            select(ConversationChat.id).where(ConversationChat.chatwoot_id == 901)
        ).one()
    at = f"/conversations/{chat_id}/customer"

    def send(action: str, **fields: str) -> Any:
        data = {"csrf_token": csrf_token(admin), **fields}
        return admin.post(f"{at}/{action}", data=data, headers=HX)

    text = _text(admin.get(f"/conversations?c={chat_id}").text)
    assert "Not linked to a customer yet." in text and "Add as a new customer" in text
    # What's wrong shows under its field, and what was typed is kept.
    r = send("add", customer_name=" ", customer_email="ifeoma <x>")
    assert r.status_code == 422 and "<html" not in r.text
    assert "Enter the customer's name." in html.unescape(r.text)
    assert 'value="ifeoma &lt;x&gt;"' in r.text
    r = send("add", customer_name="Ifeoma Panel")
    assert r.status_code == 200 and "Linked by" in r.text and "+2347011112222" not in r.text
    text = _text(r.text)
    assert "No orders yet." in text and "No invoices yet." in text  # the admin reads sales
    assert "Change customer" in text and "Remove link" in text
    # Removed, the same customer is suggested; linking them again is one press.
    r = send("unlink")
    assert "Is this the same person?" in r.text and "Same phone number" in r.text
    chosen = re.search(r'name="customer" value="([^"]+)"', r.text)
    assert chosen is not None
    r = admin.get(f"{at}?find=1&q=ifeoma+pan", headers=HX)
    assert 'id="customer-found"' in r.text and chosen.group(1) in r.text
    assert "No customer matches." in admin.get(f"{at}?find=1&q=nobody-here", headers=HX).text
    assert send("link", customer="nonsense").status_code == 404
    assert send("link", customer=str(chat_id)).status_code == 422
    # Without htmx, it's an ordinary form and a whole page.
    page = _post(admin, f"{at}/link", {"customer": chosen.group(1)}).text
    assert "<html" in page and "Linked by" in page
    page = admin.get(f"{at}?find=1").text
    assert "<html" in page and "Add as a new customer" in page and "Back" in page
