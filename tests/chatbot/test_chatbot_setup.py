"""Stage 16a (ADR 0038): the chat bot's settings. The switch stays off until Chatwoot is
connected, an inbox is linked and customer chats are accepted for the AI provider; the
bot token and webhook secret are encrypted, never shown and never audited; inboxes
answer for restaurant branches only, with a Finance bank account for transfers; handoff
rules and messages are checked. Chatwoot is a mock; nothing reaches the internet."""

import uuid
from collections.abc import Iterator

import httpx
import pytest
from sqlalchemy import select

from app.audit.models import AuditLog
from app.core.errors import Conflict, PermissionDenied, ValidationFailed
from app.core.secrets import decrypt
from app.modules.chatbot import chatwoot, common, setup
from app.modules.chatbot.models import ChatbotInboxBranch
from app.modules.chatbot.setup import BranchInput, ConnectionInput, InboxInput, RulesInput
from app.modules.pos import bot as pos_bot
from tests.chatbot.conftest import Bot, make_restaurant

pytestmark = pytest.mark.db

TOKEN = "bot-token-abcd1234"
SECRET = "hook-secret-wxyz9876"


def _connect(b: Bot, token: str = TOKEN, secret: str = SECRET) -> None:
    setup.save_connection(
        b.db,
        b.actor("Chi"),
        ConnectionInput("https://chat.example.ng/", "", "3", token, secret),
    )


def _inbox(b: Bot, number: str = "4", branch: str = "", account: str = "") -> None:
    setup.save_inbox(
        b.db,
        b.actor("Chi"),
        None,
        InboxInput(number, "WhatsApp Lekki", (BranchInput(branch or str(b.lekki), account),)),
    )


@pytest.fixture()
def chatwoot_answers() -> Iterator[list[httpx.Request]]:
    """Chatwoot answers /api with 200 and the token probe with 404 (token accepted),
    unless the token is 'wrong'."""
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/api":
            return httpx.Response(200, json={"version": "4.0"})
        if request.headers.get("api_access_token") == "wrong-token-0000":
            return httpx.Response(401, json={"error": "unauthorised"})
        return httpx.Response(404, json={"error": "not found"})

    chatwoot.set_transport(httpx.MockTransport(handle))
    try:
        yield seen
    finally:
        chatwoot.set_transport(None)


def test_the_bot_starts_off_with_bott_s_rules(bot: Bot) -> None:
    row = common.settings(bot.db)
    assert row.switch == "off"
    assert "refund" in row.handoff_keywords["refund"]
    assert "fccpc" in row.handoff_keywords["legal"]
    assert "manager" in row.human_phrases
    assert (row.max_turns, str(row.confidence), str(row.daily_cap_usd), row.keep_days) == (
        6,
        "0.60",
        "5.00",
        90,
    )
    assert "{reason}" in row.rejected_message


def test_only_bot_managers_change_the_settings(bot: Bot) -> None:
    with pytest.raises(PermissionDenied):
        setup.save_connection(
            bot.db, bot.actor("Hauwa"), ConnectionInput("https://c.ng", "", "1", TOKEN, SECRET)
        )
    with pytest.raises(PermissionDenied):
        setup.set_switch(bot.db, bot.actor("Hauwa"), "paused")


def test_the_token_and_secret_are_encrypted_and_never_audited(bot: Bot) -> None:
    _connect(bot)
    row = common.settings(bot.db)
    assert row.chatwoot_url == "https://chat.example.ng"
    assert row.chatwoot_public_url == "https://chat.example.ng"  # blank: the same
    assert row.bot_token_encrypted != TOKEN and decrypt(row.bot_token_encrypted or "") == TOKEN
    assert decrypt(row.webhook_secret_encrypted or "") == SECRET
    assert (row.bot_token_hint, row.webhook_secret_hint) == ("1234", "9876")
    # A blank token keeps the saved one.
    setup.save_connection(
        bot.db, bot.actor("Chi"), ConnectionInput("https://chat.example.ng", "", "3", "", "")
    )
    assert decrypt(common.settings(bot.db).bot_token_encrypted or "") == TOKEN
    audits = bot.db.scalars(
        select(AuditLog).where(AuditLog.action == "chatbot.connection.update")
    ).all()
    assert len(audits) == 2
    for a in audits:
        text = str(a.changes)
        assert TOKEN not in text and SECRET not in text
    assert audits[0].changes is not None


def test_the_connection_is_checked(bot: Bot) -> None:
    with pytest.raises(ValidationFailed) as problem:
        setup.save_connection(
            bot.db,
            bot.actor("Chi"),
            ConnectionInput("ftp://chat", "http://chat.example.ng", "x", "short", ""),
        )
    errors = problem.value.field_errors
    assert set(errors) == {"url", "public_url", "account_id", "bot_token", "webhook_secret"}


def test_test_connection_reports_the_token(bot: Bot, chatwoot_answers: list[httpx.Request]) -> None:
    with pytest.raises(Conflict):
        setup.test_connection(bot.db, bot.actor("Chi"))  # nothing saved yet
    _connect(bot)
    good = setup.test_connection(bot.db, bot.actor("Chi"))
    assert good.reachable and good.token_ok
    probe = chatwoot_answers[-1]
    assert probe.url.path == "/api/v1/accounts/3/conversations/999999999"
    assert probe.headers["api_access_token"] == TOKEN
    _connect(bot, token="wrong-token-0000")
    bad = setup.test_connection(bot.db, bot.actor("Chi"))
    assert bad.reachable and not bad.token_ok and "refused" in bad.message


def test_inboxes_answer_for_restaurant_branches(bot: Bot) -> None:
    with pytest.raises(ValidationFailed) as problem:
        _inbox(bot, branch=str(bot.wuse))  # not a restaurant
    assert "branch_id_0" in problem.value.field_errors
    with pytest.raises(ValidationFailed) as problem:
        _inbox(bot, account=str(bot.lekki))  # not a bank account
    assert "transfer_account_id_0" in problem.value.field_errors
    _inbox(bot, account=str(bot.bank))
    rows = setup.inboxes(bot.db)
    assert [(r.inbox_id, [b.branch for b in r.branches], r.asks) for r in rows] == [
        (4, ["Lagos Lekki"], False)
    ]
    assert rows[0].branches[0].transfer == "Mama Put · GTBank · 0123456789"
    with pytest.raises(ValidationFailed) as problem:
        _inbox(bot)  # inbox 4 again
    assert problem.value.field_errors == {"inbox_id": "That inbox is already linked."}
    # Changing the link: no transfer account means pay on collection only.
    setup.save_inbox(
        bot.db,
        bot.actor("Chi"),
        rows[0].id,
        InboxInput("4", "WhatsApp Lekki", (BranchInput(str(bot.lekki)),)),
    )
    assert setup.inboxes(bot.db)[0].branches[0].transfer is None
    setup.remove_inbox(bot.db, bot.actor("Chi"), rows[0].id)
    assert setup.inboxes(bot.db) == []


def test_an_inbox_answers_for_several_branches(bot: Bot) -> None:
    """ADR 0039: a list of branches, each with its own transfer account and team."""
    wuse = make_restaurant(bot.shop, "Wuse")
    chi = bot.actor("Chi")

    def save(*rows: BranchInput, row_id: uuid.UUID | None = None) -> uuid.UUID:
        return setup.save_inbox(bot.db, chi, row_id, InboxInput("12", "Main WhatsApp", rows))

    with pytest.raises(ValidationFailed) as problem:
        save(BranchInput(""), BranchInput(""))
    assert problem.value.field_errors == {"branches": "Add at least one branch."}
    with pytest.raises(ValidationFailed) as problem:
        save(
            BranchInput(str(bot.lekki), team_id="four"),
            BranchInput(str(bot.lekki)),
            BranchInput("", team_id="5"),
        )
    assert problem.value.field_errors == {
        "team_id_0": "Enter the team's number from Chatwoot, or leave it empty.",
        "branch_id_1": "This branch is already in the list.",
        "branch_id_2": "Choose the branch, or clear this row.",
    }
    row_id = save(
        BranchInput(str(wuse), "", ""),
        BranchInput(""),  # a blank row is skipped
        BranchInput(str(bot.lekki), str(bot.bank), "4"),
    )
    [inbox] = setup.inboxes(bot.db)
    assert inbox.asks
    assert [(b.branch, b.transfer, b.team_id) for b in inbox.branches] == [
        ("Abuja Wuse", None, None),
        ("Lagos Lekki", "Mama Put · GTBank · 0123456789", 4),
    ]
    entry = bot.db.scalars(select(AuditLog).where(AuditLog.action == "chatbot.inbox.save")).one()
    assert entry.changes is not None and entry.changes["branches"][1]["team_id"] == 4
    # Editing replaces the list, in the new order.
    save(BranchInput(str(bot.lekki)), row_id=row_id)
    assert [b.branch for b in setup.inboxes(bot.db)[0].branches] == ["Lagos Lekki"]
    # Removing the inbox removes its branch rows.
    setup.remove_inbox(bot.db, chi, row_id)
    assert setup.inboxes(bot.db) == []
    assert not bot.db.scalars(select(ChatbotInboxBranch)).first()


def test_the_switch_waits_for_what_the_bot_needs(bot: Bot) -> None:
    chi = bot.actor("Chi")
    setup.set_switch(bot.db, chi, "paused")  # paused and off always work
    assert common.settings(bot.db).switch == "paused"
    with pytest.raises(Conflict, match="Connect Chatwoot"):
        setup.set_switch(bot.db, chi, "on")
    _connect(bot)
    with pytest.raises(Conflict, match="inbox"):
        setup.set_switch(bot.db, chi, "on")
    _inbox(bot)
    with pytest.raises(Conflict, match="Restaurant bot in POS"):
        setup.set_switch(bot.db, chi, "on")
    pos_bot.set_up(bot.db, chi)  # the POS service account the tools act as
    with pytest.raises(Conflict, match="AI assistant is off"):
        setup.set_switch(bot.db, chi, "on")
    bot.accept_customer_chats()
    assert common.readiness(bot.db).ready
    setup.set_switch(bot.db, chi, "on")
    assert common.settings(bot.db).switch == "on"
    with pytest.raises(ValidationFailed):
        setup.set_switch(bot.db, chi, "sometimes")


def _rules(**overrides: str) -> RulesInput:
    fields = {
        "phrases": "Human,  real person , human",
        "max_turns": "8",
        "confidence": "0.7",
        "daily_cap": "12.5",
        "keep_days": "30",
        "greeting": "Hello from Mama Put!",
        "holding_message": "One moment, please.",
        "accepted_message": "Order {number} is in.",
        "rejected_message": "Order {number}: {reason}",
    }
    fields.update(overrides)
    keywords = {
        "refund": "refund, Money Back",
        "complaint": "complaint",
        "allergy": "allergy, nut free",
        "food_poisoning": "food poisoning",
        "legal": "lawyer",
    }
    return RulesInput(keywords=keywords, **fields)


def test_rules_and_messages(bot: Bot) -> None:
    setup.save_rules(bot.db, bot.actor("Chi"), _rules())
    row = common.settings(bot.db)
    assert row.handoff_keywords["refund"] == ["refund", "money back"]
    assert row.human_phrases == ["human", "real person"]
    assert (row.max_turns, str(row.confidence), str(row.daily_cap_usd), row.keep_days) == (
        8,
        "0.70",
        "12.50",
        30,
    )
    with pytest.raises(ValidationFailed) as problem:
        setup.save_rules(
            bot.db,
            bot.actor("Chi"),
            _rules(
                confidence="1.5",
                keep_days="0",
                accepted_message="Order {number} for {name}",
                greeting=" ",
            ),
        )
    assert set(problem.value.field_errors) == {
        "confidence",
        "keep_days",
        "accepted_message",
        "greeting",
    }
    assert "{number}" in problem.value.field_errors["accepted_message"]
