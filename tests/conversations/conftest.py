"""Customer conversations fixtures (ADR 0042). On top of the POS shop (Lagos Lekki and
Abuja Wuse): Chi is a Conversations Manager and sees every branch; Dayo works at Lekki and
Efe at Wuse, both Chat Agents; Hauwa has no Conversations permission. Chatwoot is a fake
account with four inboxes: WhatsApp (the chat bot's, shared by Lekki and Wuse), Facebook,
Instagram and email."""

import json
import uuid
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import select
from tests.authz.conftest import people  # noqa: F401  (re-exported fixtures)
from tests.hr.conftest import hr  # noqa: F401
from tests.org.conftest import org  # noqa: F401
from tests.pos.conftest import Shop, shop  # noqa: F401

from app.core import clock
from app.identity.models import User
from app.modules.chatbot import chatwoot
from app.modules.chatbot import common as bot_common
from app.modules.chatbot.models import ChatbotInbox, ChatbotInboxBranch
from app.modules.conversations import setup
from app.modules.conversations.models import ConversationInbox
from app.modules.hr.models import Employee

ADMIN_TOKEN = "admin-token-abcd1234"
AGENT_TOKEN = "agent-token-wxyz9876"
# Staff with their own Chatwoot user (19b): token to (Chatwoot user, name).
STAFF_TOKENS = {
    "dayo-token-11112222": (41, "Dayo Chatwoot"),
    "efe-token-33334444": (42, "Efe Chatwoot"),
}
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000100e221bc330000000049454e44ae426082"
)
# WhatsApp's templates as Chatwoot keeps them (19c).
TEMPLATES = [
    {
        "name": "item_back_in_stock",
        "status": "APPROVED",
        "category": "UTILITY",
        "language": "en",
        "components": [
            {
                "type": "BODY",
                "text": "Hello {{1}}, the {{2}} you asked about is back.",
                "example": {"body_text": [["Tunde", "2-burner cooker"]]},
            },
            {"type": "FOOTER", "text": "Sherpackage"},
            {"type": "BUTTONS", "buttons": [{"type": "QUICK_REPLY", "text": "Keep one"}]},
        ],
    },
    {
        "name": "december_offer",
        "status": "APPROVED",
        "category": "MARKETING",
        "language": "en_US",
        "components": [
            {"type": "HEADER", "format": "IMAGE"},
            {"type": "BODY", "text": "Our December offer is here."},
        ],
    },
    {
        "name": "order_ready",
        "status": "PENDING",
        "category": "UTILITY",
        "language": "en",
        "components": [{"type": "BODY", "text": "Your order is ready."}],
    },
]
INBOXES = [
    {
        "id": 4,
        "name": "Sherpackage WhatsApp",
        "channel_type": "Channel::Whatsapp",
    },
    {"id": 5, "name": "Facebook Sherpackage", "channel_type": "Channel::FacebookPage"},
    {"id": 6, "name": "Instagram @sherpackage", "channel_type": "Channel::Instagram"},
    {"id": 7, "name": "orders@ email", "channel_type": "Channel::Email"},
]


def _ts(when: datetime) -> int:
    return int(when.timestamp())


@dataclass
class Account:
    """Chatwoot's API for one account, as the reading token sees it. Keeps every request."""

    conversations: dict[int, dict[str, Any]] = field(default_factory=dict)
    messages: dict[int, list[dict[str, Any]]] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)
    next_message: int = 1000
    down: bool = False  # refuse what staff send
    templates: list[dict[str, Any]] = field(default_factory=lambda: deepcopy(TEMPLATES))

    def chat(
        self,
        number: int,
        inbox: int,
        name: str,
        *,
        phone: str = "+2348031112222",
        contact: int | None = None,
        status: str = "open",
        ago: timedelta = timedelta(minutes=5),
        assignee: str | None = None,
    ) -> None:
        when = clock.now() - ago
        self.conversations[number] = {
            "id": number,
            "inbox_id": inbox,
            "status": status,
            "unread_count": 1,
            "created_at": _ts(when - timedelta(minutes=30)),
            "last_activity_at": _ts(when),
            "meta": {
                "sender": {"id": contact or number + 500, "name": name, "phone_number": phone},
                "assignee": {"id": 31, "name": assignee} if assignee else None,
            },
        }
        self.messages.setdefault(number, [])
        self.say(number, f"Hello from {name}", when=when)

    def say(
        self,
        number: int,
        content: str,
        *,
        kind: int = 0,
        private: bool = False,
        when: datetime | None = None,
        sender: str = "contact",
        files: list[dict[str, Any]] | None = None,
    ) -> int:
        self.next_message += 1
        when = when or clock.now()
        types = {"contact": "Contact", "agent": "User", "bot": "AgentBot"}
        self.messages[number].append(
            {
                "id": self.next_message,
                "content": content,
                "message_type": kind,
                "private": private,
                "created_at": _ts(when),
                "sender_type": types[sender],
                "sender": {"name": {"agent": "Amaka", "bot": "Restaurant bot"}.get(sender, "")},
                "attachments": files or [],
            }
        )
        self.conversations[number]["last_activity_at"] = _ts(when)
        return self.next_message

    def _staff(self, request: httpx.Request, token: str) -> httpx.Response:
        """What a person does with their own token: messages, status, assignment."""
        if self.down:
            return httpx.Response(500, json={})
        user, name = STAFF_TOKENS[token]
        *_, number, action = request.url.path.split("/")
        chat = self.conversations[int(number)]
        multipart = request.headers["content-type"].startswith("multipart/")
        body = {} if multipart else json.loads(request.content)
        if action == "toggle_status":
            chat["status"] = body["status"]
            return httpx.Response(200, json={"payload": {"success": True}})
        if action == "assignments":
            chosen = dict(STAFF_TOKENS.values()).get(body["assignee_id"])
            chat["meta"]["assignee"] = (
                {"id": body["assignee_id"], "name": chosen} if chosen else None
            )
            return httpx.Response(200, json=None)
        raw = request.content
        private = b'name="private"\r\n\r\ntrue' in raw if multipart else body["private"]
        text = "with a file" if multipart else body["content"]
        self.say(int(number), text, kind=1, private=private, sender="agent")
        message = self.messages[int(number)][-1]
        message["sender"] = {"id": user, "name": name, "type": "user"}
        return httpx.Response(200, json=message)

    def handle(self, request: httpx.Request) -> httpx.Response:  # noqa: PLR0911
        if request.url.path.startswith("/rails/active_storage/"):
            return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
        self.requests.append(request)
        token = request.headers.get("api_access_token")
        path, query = request.url.path, parse_qs(request.url.query.decode())
        if path == "/api/v1/profile":
            if token in STAFF_TOKENS:
                number, name = STAFF_TOKENS[token]
                return httpx.Response(200, json={"id": number, "name": name, "accounts": []})
            if token not in (ADMIN_TOKEN, AGENT_TOKEN):
                return httpx.Response(401, json={"error": "unauthorised"})
            role = "administrator" if token == ADMIN_TOKEN else "agent"
            return httpx.Response(
                200, json={"id": 3, "name": "Sade Admin", "accounts": [{"id": 3, "role": role}]}
            )
        if token in STAFF_TOKENS and request.method == "POST":
            return self._staff(request, token)
        if token != ADMIN_TOKEN:
            return httpx.Response(401, json={"error": "unauthorised"})
        if path == "/api/v1/accounts/3/inboxes":
            whatsapp, *others = INBOXES
            first = {**whatsapp, "message_templates": self.templates}
            return httpx.Response(200, json={"payload": [first, *others]})
        if path == "/api/v1/accounts/3/conversations":
            inbox, page = int(query["inbox_id"][0]), int(query["page"][0])
            found = sorted(
                (c for c in self.conversations.values() if c["inbox_id"] == inbox),
                key=lambda c: -c["last_activity_at"],
            )
            payload = found[(page - 1) * 25 : page * 25]
            return httpx.Response(200, json={"data": {"meta": {}, "payload": payload}})
        prefix = "/api/v1/accounts/3/conversations/"
        if path.startswith(prefix):
            rest = path.removeprefix(prefix).split("/")
            number = int(rest[0])
            if number not in self.conversations:
                return httpx.Response(404, json={"error": "not found"})
            if len(rest) == 1:
                return httpx.Response(200, json=self.conversations[number])
            listed = self.messages[number]
            if "before" in query:
                listed = [m for m in listed if m["id"] < int(query["before"][0])]
            return httpx.Response(200, json={"meta": {}, "payload": listed[-20:]})
        return httpx.Response(404, json={"error": "not found"})


@dataclass
class Desk:
    shop: Shop
    account: Account
    lekki: uuid.UUID
    wuse: uuid.UUID

    @property
    def db(self):  # type: ignore[no-untyped-def]
        return self.shop.db

    def actor(self, who: str):  # type: ignore[no-untyped-def]
        return self.shop.actor(who)

    def inbox(self, inbox_id: int) -> ConversationInbox:
        return self.db.scalars(
            select(ConversationInbox).where(ConversationInbox.inbox_id == inbox_id)
        ).one()

    def show(self, inbox_id: int, *branches: uuid.UUID) -> None:
        setup.save_inbox(
            self.db,
            self.actor("Chi"),
            self.inbox(inbox_id).id,
            shown=True,
            branch_ids=[str(b) for b in branches],
        )


def _place(shop: Shop, who: str, branch: uuid.UUID) -> None:  # noqa: F811
    employee = shop.db.get(Employee, shop.hr.org.employees[who])
    assert employee is not None
    employee.branch_id = branch


@pytest.fixture()
def desk(shop: Shop) -> Iterator[Desk]:  # noqa: F811
    db = shop.db
    for who, template in (
        ("Chi", "conversations_manager"),
        ("Dayo", "chat_agent"),
        ("Efe", "chat_agent"),
    ):
        user = db.get(User, shop.hr.org.users[who])
        assert user is not None
        shop.hr.people.give(user, template)
    lekki, wuse = shop.branches["Lekki"], shop.branches["Wuse"]
    _place(shop, "Dayo", lekki)
    _place(shop, "Efe", wuse)
    row = bot_common.settings(db)
    row.chatwoot_url, row.chatwoot_account_id = "https://chat.example.ng", 3
    # The chat bot answers inbox 4 for both branches (ADR 0039).
    shared = ChatbotInbox(inbox_id=4, name="Sherpackage WhatsApp")
    db.add(shared)
    db.flush()
    for position, branch in enumerate((lekki, wuse)):
        db.add(ChatbotInboxBranch(chatbot_inbox_id=shared.id, position=position, branch_id=branch))
    db.flush()
    account = Account()
    chatwoot.set_transport(httpx.MockTransport(account.handle))
    try:
        setup.save_sync(db, shop.actor("Chi"), setup.SyncInput("30", ADMIN_TOKEN))
        setup.check_now(db, shop.actor("Chi"))
        yield Desk(shop, account, lekki, wuse)
    finally:
        chatwoot.set_transport(None)
