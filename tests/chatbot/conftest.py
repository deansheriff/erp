"""Chat bot fixtures (ADR 0038). On top of the POS shop: Chi is a POS Manager and also a
Bot Manager; Hauwa just works here. Lekki is a restaurant, Wuse isn't. The seeded 1010
bank account has its details filled in, so customers can be told to pay into it."""

import json
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.core.secrets import encrypt
from app.identity.models import User
from app.modules.assistant import providers
from app.modules.assistant.models import AssistantSettings
from app.modules.assistant.providers import ToolCall, Turn
from app.modules.chatbot import chatwoot, setup
from app.modules.finance.models import Account, BankAccount
from app.modules.pos import setup as pos_setup
from app.modules.pos.setup import BranchInput
from tests.authz.conftest import people  # noqa: F401  (re-exported fixtures)
from tests.hr.conftest import hr  # noqa: F401
from tests.org.conftest import org  # noqa: F401
from tests.pos.conftest import Counter, Shop, counter, shop  # noqa: F401
from tests.pos.test_pos_delivery_bot import place  # noqa: F401


@dataclass
class Bot:
    shop: Shop
    lekki: uuid.UUID
    wuse: uuid.UUID
    bank: uuid.UUID

    @property
    def db(self):  # type: ignore[no-untyped-def]
        return self.shop.db

    def actor(self, who: str):  # type: ignore[no-untyped-def]
        return self.shop.actor(who)

    def accept_customer_chats(self) -> None:
        """As a Super Administrator would in Assistant settings."""
        row = self.db.get(AssistantSettings, 1)
        assert row is not None
        row.enabled = True
        row.kinds = row.accepted_kinds = ["customer_chats"]
        row.accepted_provider = row.provider
        self.db.flush()


def make_restaurant(shop: Shop, branch: str) -> uuid.UUID:  # noqa: F811
    """Make one of the shop's branches (Lekki, Wuse) a restaurant, open 08:00 to 22:00."""
    pos_setup.save_branch(
        shop.db,
        shop.actor("Chi"),
        shop.branches[branch],
        BranchInput(
            True,
            str(shop.account("1030").id),
            [(True, "08:00", "22:00")] * 7,
            False,
            "10",
            ["dine_in"],
            False,
            "5",
            ["dine_in"],
        ),
    )
    return shop.branches[branch]


@pytest.fixture()
def bot(shop: Shop) -> Bot:  # noqa: F811
    db = shop.db
    chi = db.get(User, shop.hr.org.users["Chi"])
    assert chi is not None
    shop.hr.people.give(chi, "bot_manager")
    make_restaurant(shop, "Lekki")
    bank = db.scalars(
        select(BankAccount)
        .join(Account, Account.id == BankAccount.account_id)
        .where(Account.code == "1010")
    ).one()
    bank.bank_name, bank.account_number, bank.account_name = "GTBank", "0123456789", "Mama Put"
    db.flush()
    return Bot(shop, shop.branches["Lekki"], shop.branches["Wuse"], bank.id)


# ------------------------------------------------------------------ 16b: a live bot


@dataclass
class Brain:
    """A fake AI provider. Summaries and translations answer themselves; every other call
    takes the next scripted turn (or says it can't answer). Every call is kept."""

    answers: list[Turn] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)

    def generate(self, **_: Any) -> Any:
        raise AssertionError("the chat bot only converses")

    def converse(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[Any] | None = None,
        json_reply: bool = False,
        max_tokens: int = 8000,
    ) -> Turn:
        self.calls.append(
            {
                "system": system,
                "messages": [dict(m) for m in messages],
                "tools": tools,
                "json_reply": json_reply,
            }
        )
        if system.startswith("Summarise this restaurant support chat"):
            lines = ["Asked about delivery.", "Says the order came cold.", "Wants a refund."]
            return Turn(json.dumps({"lines": lines}), (), 200, 30, MODEL)
        if system.startswith("Summarise this closed"):
            return Turn('{"summary": "Asked about Coca-Cola."}', (), 100, 10, MODEL)
        if system.startswith("Translate"):
            return Turn('{"translation": "Ẹ ṣé"}', (), 50, 5, MODEL)
        if self.answers:
            return self.answers.pop(0)
        return said("", confidence=0.0, needs_human=True, knowledge=False)


MODEL = "claude-haiku-5-5"
# A 1x1 PNG: the customer's "transfer receipt".
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000100e221bc330000000049454e44ae426082"
)


def said(
    text: str, *, confidence: float = 0.9, needs_human: bool = False, knowledge: bool = True
) -> Turn:
    body = {
        "reply": text,
        "confidence": confidence,
        "answered_from_knowledge": knowledge,
        "needs_human": needs_human,
        "reason": "",
        "language": "en",
    }
    return Turn(json.dumps(body), (), 1000, 100, MODEL)


def asks(name: str, **arguments: Any) -> Turn:
    return Turn(None, (ToolCall(f"call_{name}", name, arguments),), 800, 40, MODEL)


@dataclass
class Chatwoot:
    """Chatwoot's API, as the bot sees it. Keeps every request."""

    status: str = "pending"
    requests: list[httpx.Request] = field(default_factory=list)
    refuse_teams: bool = False  # some Chatwoot versions don't let a bot assign teams

    def handle(self, request: httpx.Request) -> httpx.Response:  # noqa: PLR0911
        if request.url.path.startswith("/rails/active_storage/"):
            return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
        self.requests.append(request)
        token = request.headers.get("api_access_token")
        if request.url.path == "/api/v1/profile":
            if token == "wrong-token-0000":
                return httpx.Response(401, json={"error": "unauthorised"})
            return httpx.Response(200, json={"id": 12, "name": "Chi Test"})
        if request.method == "GET" and "/conversations/" in request.url.path:
            if request.url.path.endswith(("/conversations/7", "/conversations/8")):
                return httpx.Response(200, json={"status": self.status})
            return httpx.Response(404, json={"error": "not found"})
        if request.url.path.endswith("/assignments") and self.refuse_teams:
            return httpx.Response(403, json={"error": "not allowed"})
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"id": 9000 + len(self.requests)})
        return httpx.Response(200, json={})

    def sent(self) -> list[dict[str, Any]]:
        return [
            json.loads(r.content)
            for r in self.requests
            if r.method == "POST" and r.url.path.endswith("/messages")
        ]

    def teams(self) -> list[int]:
        return [
            json.loads(r.content)["team_id"]
            for r in self.requests
            if r.url.path.endswith("/assignments")
        ]

    def statuses(self) -> list[str]:
        return [
            json.loads(r.content)["status"]
            for r in self.requests
            if r.url.path.endswith("/toggle_status")
        ]


@dataclass
class Live:
    place: Any  # tests.pos.test_pos_delivery_bot.Place
    brain: Brain
    chatwoot: Chatwoot

    @property
    def db(self):  # type: ignore[no-untyped-def]
        return self.place.db

    def actor(self, who: str):  # type: ignore[no-untyped-def]
        return self.place.actor(who)


KEY = "sk-test-0000000000000000wxyz"
TOKEN = "bot-token-abcd1234"
SECRET = "hook-secret-wxyz9876"


def message(
    content: str,
    *,
    mid: int,
    conv: int = 7,
    inbox: int = 4,
    status: str = "pending",
    contact: int = 55,
    phone: str = "+2348031112222",
) -> dict[str, Any]:
    return {
        "event": "message_created",
        "id": mid,
        "message_type": "incoming",
        "private": False,
        "content": content,
        "sender": {
            "type": "contact",
            "id": contact,
            "name": "Adaeze Okafor",
            "phone_number": phone,
        },
        "conversation": {"display_id": conv, "status": status, "inbox_id": inbox},
    }


@pytest.fixture()
def live(place: Any) -> Iterator[Live]:  # noqa: F811
    db = place.db
    chi = db.get(User, place.c.shop.hr.org.users["Chi"])
    assert chi is not None
    place.c.shop.hr.people.give(chi, "bot_manager")
    place.bot()  # the Restaurant bot service account in POS
    lekki = place.lekki
    setup.save_connection(
        db,
        place.actor("Chi"),
        setup.ConnectionInput("https://chat.example.ng", "", "3", TOKEN, SECRET),
    )
    setup.save_inbox(
        db,
        place.actor("Chi"),
        None,
        setup.InboxInput("4", "WhatsApp Lekki", (setup.BranchInput(str(lekki)),)),
    )
    row = db.get(AssistantSettings, 1)
    assert row is not None
    row.enabled, row.provider, row.model = True, "anthropic", MODEL
    row.api_key_encrypted, row.api_key_hint = encrypt(KEY), KEY[-4:]
    row.kinds = row.accepted_kinds = ["customer_chats"]
    row.accepted_provider = "anthropic"
    db.flush()
    brain, cw = Brain(), Chatwoot()
    providers.set_provider(brain)
    chatwoot.set_transport(httpx.MockTransport(cw.handle))
    setup.set_switch(db, place.actor("Chi"), "on")
    try:
        yield Live(place, brain, cw)
    finally:
        providers.set_provider(None)
        chatwoot.set_transport(None)
