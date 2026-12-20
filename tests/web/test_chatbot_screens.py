"""The chat bot's 16a screens through the browser's eyes (ADR 0038): every page renders;
the connection saves without ever showing its secrets; an inbox is linked to a
restaurant branch; the switch refuses On until the bot is ready; a knowledge file is
written, searched, versioned and deleted; an imported document opens unsaved for review."""

import html
import json
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import session_scope
from app.modules.finance.models import Account
from app.modules.pos.models import BranchSettings
from app.org.models import Branch
from tests.conftest import csrf_token
from tests.web.test_finance_screens import admin  # noqa: F401  (fixture)

pytestmark = pytest.mark.db
TOKEN = "bot-token-abcd1234"
SECRET = "hook-secret-wxyz9876"


def _post(client: TestClient, url: str, data: dict[str, Any]) -> Any:
    return client.post(url, data={**data, "csrf_token": csrf_token(client)})


def _restaurant(code: str = "LKK", name: str = "Lagos Lekki") -> str:
    with session_scope() as db:
        branch = Branch(code=code, name=name)
        db.add(branch)
        db.flush()
        cash = db.scalars(select(Account.id).where(Account.code == "1030")).one()
        db.add(BranchSettings(branch_id=branch.id, is_restaurant=True, cash_account_id=cash))
        return str(branch.id)


def test_an_inbox_with_several_branches(admin: TestClient) -> None:  # noqa: F811
    """ADR 0039, 16f: add a branch row, remove one, save two branches with a team."""
    lekki, ikeja = _restaurant(), _restaurant("IKJ", "Ikeja GRA")
    form = {"inbox_id": "12", "inbox_name": "Main WhatsApp", "branch_id_0": lekki}
    form |= {"transfer_account_id_0": "", "team_id_0": "4"}
    r = _post(admin, "/chatbot/settings/inboxes", {**form, "more": "1"})
    assert r.status_code == 200 and 'name="branch_id_1"' in r.text and "Inbox linked." not in r.text
    assert 'value="4"' in r.text  # what was typed stays
    r = _post(admin, "/chatbot/settings/inboxes", {**form, "branch_id_1": "", "drop": "0"})
    assert 'name="branch_id_1"' not in r.text and 'value="4"' not in r.text
    r = _post(admin, "/chatbot/settings/inboxes", {**form, "branch_id_1": lekki, "team_id_1": "x"})
    page = html.unescape(r.text)
    assert r.status_code == 422 and "This branch is already in the list." in page
    form |= {"branch_id_1": ikeja, "transfer_account_id_1": "", "team_id_1": ""}
    page = html.unescape(_post(admin, "/chatbot/settings/inboxes", form).text)
    assert "Inbox linked." in page and "2 branches · bot asks" in page
    text = re.sub(r"<[^>]+>", "", page)  # the team number is in a styling span
    assert "Team 4" in text and "Ikeja GRA" in text


def test_every_chatbot_page_renders(admin: TestClient) -> None:  # noqa: F811
    for page in (
        "/chatbot/settings",
        "/chatbot/settings?tab=inboxes",
        "/chatbot/settings?tab=rules",
        "/chatbot/knowledge",
        "/chatbot/knowledge?q=delivery",
        "/chatbot/knowledge/new",
    ):
        assert admin.get(page).status_code == 200, page
    nav = admin.get("/chatbot/knowledge").text
    assert 'href="/chatbot/settings"' in nav
    page = html.unescape(admin.get("/chatbot/settings").text)
    assert "Customer chats accepted in Assistant settings" in page
    assert "http://localhost:8000/webhooks/chatwoot" in page


def test_connect_link_an_inbox_and_switch(admin: TestClient) -> None:  # noqa: F811
    r = _post(
        admin,
        "/chatbot/settings/connection",
        {
            "url": "https://chat.example.ng",
            "public_url": "",
            "account_id": "3",
            "bot_token": TOKEN,
            "webhook_secret": "short",
        },
    )
    page = html.unescape(r.text)
    assert r.status_code == 422 and "Copy it again from Chatwoot." in page
    assert TOKEN not in page  # a refused secret isn't sent back either
    r = _post(
        admin,
        "/chatbot/settings/connection",
        {
            "url": "https://chat.example.ng",
            "public_url": "",
            "account_id": "3",
            "bot_token": TOKEN,
            "webhook_secret": SECRET,
        },
    )
    page = html.unescape(r.text)
    assert "Connection saved." in page and "ending ••••1234" in page and "ending ••••9876" in page
    assert TOKEN not in page and SECRET not in page

    branch = _restaurant()
    r = _post(
        admin,
        "/chatbot/settings/inboxes",
        {
            "inbox_id": "4",
            "inbox_name": "WhatsApp Lekki",
            "branch_id_0": branch,
            "transfer_account_id_0": "",
            "team_id_0": "",
        },
    )
    page = html.unescape(r.text)
    assert "Inbox linked." in page and "WhatsApp Lekki" in page
    assert "None (pay on collection only)" in page and "No team (unassigned)" in page

    r = _post(admin, "/chatbot/settings/switch", {"switch": "on", "tab": "connection"})
    assert r.status_code == 422 and "Set up the Restaurant bot in POS" in html.unescape(r.text)
    r = _post(admin, "/chatbot/settings/switch", {"switch": "paused", "tab": "inboxes"})
    assert "The bot's switch is changed." in html.unescape(r.text)

    r = _post(
        admin,
        "/chatbot/settings/rules",
        {
            "kw_refund": "refund",
            "kw_complaint": "complaint",
            "kw_allergy": "allergy",
            "kw_food_poisoning": "food poisoning",
            "kw_legal": "",
            "phrases": "human",
            "max_turns": "6",
            "confidence": "0.6",
            "daily_cap": "5",
            "keep_days": "90",
            "greeting": "Hi",
            "holding_message": "Wait",
            "accepted_message": "{number} in",
            "rejected_message": "{number}: {reason}",
        },
    )
    assert r.status_code == 422 and "Keep at least one word." in html.unescape(r.text)


def test_write_search_version_and_delete_knowledge(admin: TestClient) -> None:  # noqa: F811
    text = "# Delivery\n\n## Do you deliver to Ajah?\n\nYes, every day.\n"
    r = _post(
        admin,
        "/chatbot/knowledge/new",
        {"filename": "delivery.md", "content": text, "note": "", "action": "preview"},
    )
    assert r.status_code == 200 and "<h2>Do you deliver to Ajah?</h2>" in r.text
    r = _post(
        admin,
        "/chatbot/knowledge/new",
        {"filename": "delivery.md", "content": text, "note": "First", "action": "save"},
    )
    assert "Version saved. The bot uses it now." in html.unescape(r.text)
    file_url = str(r.url.path)
    r = admin.get("/chatbot/knowledge?q=deliver+to+ajah")
    assert "delivery.md " + chr(0x203A) + " Delivery &gt; Do you deliver to Ajah?" in r.text
    r = _post(
        admin,
        file_url,
        {"content": text + "\n## Pickup\n\nAny time.\n", "note": "", "action": "save"},
    )
    assert "v2" in r.text and ">View</a>" in r.text and ">Restore</button>" in r.text
    assert "Any time." in admin.get(f"{file_url}?version=2").text
    r = admin.get(f"{file_url}?version=1")
    assert "Make this the current version" in r.text and "+Any time." in html.unescape(r.text)
    r = _post(admin, f"{file_url}/versions/1/restore", {})
    assert "That version is now the current one." in html.unescape(r.text)
    file_id = file_url.rsplit("/", 1)[1]
    r = _post(admin, f"/chatbot/knowledge/{file_id}/delete", {})
    page = html.unescape(r.text)
    assert "File deleted." in page and "Deleted files (the bot no longer uses them)" in page
    r = _post(admin, f"/chatbot/knowledge/{file_id}/purge", {})
    assert "File deleted forever" in html.unescape(r.text)


def test_an_imported_document_opens_unsaved(admin: TestClient) -> None:  # noqa: F811
    r = admin.post(
        "/chatbot/knowledge/import",
        data={"save_as": "faq"},
        files={"file": ("FAQ.txt", b"Can I pay by transfer?\nYes.\n", "text/plain")},
        headers={"X-CSRF-Token": csrf_token(admin)},
    )
    page = html.unescape(r.text)
    assert r.status_code == 200 and "Imported from FAQ.txt · not saved yet" in page
    assert re.search(r'name="filename"[^>]*value="faq.md"', r.text)
    assert "## Can I pay by transfer?" in page
    assert "No knowledge yet" in html.unescape(admin.get("/chatbot/knowledge").text)
    r = admin.post(
        "/chatbot/knowledge/import",
        data={"save_as": ""},
        files={"file": ("menu.doc", b"\xd0\xcf\x11\xe0rest", "application/msword")},
        headers={"X-CSRF-Token": csrf_token(admin)},
    )
    assert r.status_code == 422 and "Old Word .doc files" in html.unescape(r.text)


# ------------------------------------------------------------------ 16b


def test_the_overview_and_playground_render(admin: TestClient) -> None:  # noqa: F811
    page = html.unescape(admin.get("/chatbot").text)
    assert "Chats today" in page and "No chats today." in page
    assert "The bot isn't ready to answer yet." in page
    for url in ("/chatbot/playground", "/chatbot/playground?tab=simulate"):
        assert admin.get(url).status_code == 200, url
    simulate = html.unescape(admin.get("/chatbot/playground?tab=simulate").text)
    assert "Simulate a chat" in simulate and "has sent a transfer receipt" in simulate
    r = _post(admin, "/chatbot/playground", {"tab": "ask", "branch_id": "", "message": ""})
    page = html.unescape(r.text)
    assert r.status_code == 422 and "Choose a restaurant branch." in page
    r = _post(admin, "/chatbot/switch", {"switch": "on"})
    assert r.status_code == 422 and "Connect Chatwoot before turning the bot on." in html.unescape(
        r.text
    )
    r = _post(admin, "/chatbot/switch", {"switch": "paused"})
    assert "The bot's switch is changed." in html.unescape(r.text)


def test_the_webhook_checks_its_signature(
    admin: TestClient,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core import clock
    from app.modules.chatbot import pipeline, routes_webhook

    queued: list[tuple[str, int | None]] = []
    monkeypatch.setattr(routes_webhook, "dispatch", lambda a, _p, c: queued.append((a, c)))
    _post(
        admin,
        "/chatbot/settings/connection",
        {
            "url": "https://chat.example.ng",
            "public_url": "",
            "account_id": "3",
            "bot_token": TOKEN,
            "webhook_secret": SECRET,
        },
    )
    body = json.dumps(
        {
            "event": "message_created",
            "id": 501,
            "message_type": "incoming",
            "private": False,
            "content": "Hello",
            "sender": {"type": "contact", "id": 55, "name": "Ada"},
            "conversation": {"display_id": 7, "status": "pending", "inbox_id": 4},
        }
    ).encode()
    stamp = str(int(clock.now().timestamp()))
    good = {
        "x-chatwoot-timestamp": stamp,
        "x-chatwoot-signature": pipeline.signature(SECRET, stamp, body),
        "content-type": "application/json",
    }
    anonymous = TestClient(admin.app, base_url="http://localhost:8000")
    r = anonymous.post(
        "/webhooks/chatwoot", content=body, headers={**good, "x-chatwoot-signature": "sha256=00"}
    )
    assert r.status_code == 401
    r = anonymous.post("/webhooks/chatwoot", content=body, headers=good)
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert queued == [("process", 7)]
    r = anonymous.post("/webhooks/chatwoot", content=body, headers=good)
    assert queued[-1] == ("duplicate", 7)
    page = html.unescape(admin.get("/chatbot").text)
    assert "Receiving" in page and "Check the secret" in page  # one rejected today


# ------------------------------------------------------------------ 16d


def test_only_the_panel_may_be_framed_and_only_by_chatwoot(admin: TestClient) -> None:  # noqa: F811
    _post(
        admin,
        "/chatbot/settings/connection",
        {
            "url": "https://chat.example.ng",
            "public_url": "",
            "account_id": "3",
            "bot_token": TOKEN,
            "webhook_secret": SECRET,
        },
    )
    anonymous = TestClient(admin.app, base_url="http://localhost:8000")
    page = anonymous.get("/chatbot/panel/")
    assert page.status_code == 200 and "Link this panel to your ERP account" in html.unescape(
        page.text
    )
    assert "frame-ancestors https://chat.example.ng" in page.headers["content-security-policy"]
    assert "x-frame-options" not in page.headers
    other = admin.get("/chatbot/knowledge")
    assert other.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in other.headers["content-security-policy"]
    script = anonymous.get("/chatbot/panel/panel.js")
    assert script.status_code == 200 and "chatwoot-dashboard-app:fetch-info" in script.text
    # No bearer, no conversation.
    r = anonymous.get("/chatbot/panel/api/conversations/7")
    assert r.status_code == 401 and "Link it again" in r.json()["error"]


def test_linking_a_panel_through_the_erp(admin: TestClient) -> None:  # noqa: F811
    anonymous = TestClient(admin.app, base_url="http://localhost:8000")
    link = anonymous.post("/chatbot/panel/api/link").json()
    assert link["link_url"].endswith(f"/chatbot/panel-link?code={link['code']}")
    waiting = anonymous.post("/chatbot/panel/api/claim", data={"nonce": link["nonce"]})
    assert waiting.status_code == 202
    page = html.unescape(admin.get(f"/chatbot/panel-link?code={link['code']}").text)
    assert f'value="{link["code"]}"' in page and "Only confirm a code you see" in page
    r = _post(admin, "/chatbot/panel-link/confirm", {"code": link["code"]})
    assert "The panel is linked." in html.unescape(r.text)
    got = anonymous.post("/chatbot/panel/api/claim", data={"nonce": link["nonce"]})
    assert got.status_code == 200 and got.json()["token"]
    assert (
        anonymous.post("/chatbot/panel/api/claim", data={"nonce": link["nonce"]}).status_code == 410
    )
    assert "1 active" in admin.get("/chatbot/panel-link").text
    r = _post(admin, "/chatbot/panel-link/sign-out", {})
    assert "Signed out." in r.text and "No panels linked." in r.text


# ------------------------------------------------------------------ 16e


def test_customers_and_analytics_pages(admin: TestClient) -> None:  # noqa: F811
    from app.modules.chatbot.models import ChatbotContact

    for url in (
        "/chatbot/customers",
        "/chatbot/customers?q=ada",
        "/chatbot/analytics",
        "/chatbot/analytics?period=week",
        "/chatbot/analytics?period=custom&start=2026-12-01&end=2026-12-09",
    ):
        assert admin.get(url).status_code == 200, url
    page = html.unescape(admin.get("/chatbot/analytics").text)
    assert "Handed to people, by reason" in page and "Download CSV" in page
    r = admin.get("/chatbot/analytics.csv?table=unanswered&period=month")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="chatbot-unanswered-' in r.headers["content-disposition"]
    assert admin.get("/chatbot/analytics.csv?table=secrets").status_code == 404
    with session_scope() as db:
        row = ChatbotContact(
            contact_id=901, name="Fatima Bello", phone="+2348120000034", summaries=[]
        )
        db.add(row)
        db.flush()
        row_id = row.id
    page = html.unescape(admin.get("/chatbot/customers?q=fatima").text)
    assert "Fatima Bello" in page and "0812 *** 0034" in page
    page = html.unescape(admin.get(f"/chatbot/customers/{row_id}").text)
    assert "Delete all stored data" in page and 'hx-confirm="Delete everything' in page
    r = _post(admin, f"/chatbot/customers/{row_id}/delete-all", {})
    assert "Everything the bot kept about this customer is deleted." in html.unescape(r.text)
    assert "No customers yet" in html.unescape(admin.get("/chatbot/customers").text)
