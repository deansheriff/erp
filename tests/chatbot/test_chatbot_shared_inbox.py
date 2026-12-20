"""ADR 0039: inboxes that answer for several branches. 16f: a chat in a one-branch inbox
gets that branch at once; in an inbox with several, it has none until the customer
chooses; the transfer account is the one set for that branch in that inbox. 16g: the bot
asks, the customer chooses, the last branch is suggested next time, a change after an
order goes to people, and handoffs go to the branch's Chatwoot team."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select

from app.modules.chatbot import analytics, customers, pipeline, playground, setup, tools
from app.modules.chatbot.models import ChatbotContact, ChatbotConversation, ChatbotTurn
from app.modules.finance.models import Account, BankAccount
from tests.chatbot.conftest import Live, asks, make_restaurant, message, said

pytestmark = pytest.mark.db


@pytest.fixture()
def shared(live: Live) -> Live:
    """Inbox 4 answers for Lekki (as in every chat bot test); inbox 12 for Wuse and Lekki,
    with GTBank for Lekki's transfers."""
    db = live.db
    wuse = make_restaurant(live.place.c.shop, "Wuse")
    bank = db.scalars(
        select(BankAccount)
        .join(Account, Account.id == BankAccount.account_id)
        .where(Account.code == "1010")
    ).one()
    bank.bank_name, bank.account_number, bank.account_name = "GTBank", "0123456789", "Mama Put"
    setup.save_inbox(
        db,
        live.actor("Chi"),
        None,
        setup.InboxInput(
            "12",
            "Main WhatsApp",
            (
                setup.BranchInput(str(wuse), "", "5"),
                setup.BranchInput(str(live.place.lekki), str(bank.id), "4"),
            ),
        ),
    )
    return live


def _branch(live: Live, conv: int) -> object:
    return live.db.scalars(
        select(ChatbotConversation.branch_id).where(ChatbotConversation.conversation_id == conv)
    ).one()


def test_a_chat_gets_its_branch_only_from_a_one_branch_inbox(shared: Live) -> None:
    db = shared.db
    pipeline.ingest(db, message("Hi", mid=1, conv=7, inbox=4))
    pipeline.ingest(db, message("Hi", mid=2, conv=8, inbox=12, contact=56))
    assert _branch(shared, 7) == shared.place.lekki
    assert _branch(shared, 8) is None
    assert [b.team_id for b in pipeline.inbox_branches(db, 12)] == [5, 4]
    assert pipeline.inbox_branches(db, 99) == []


def test_the_transfer_account_is_the_inbox_branch_s(shared: Live) -> None:
    db, lekki = shared.db, shared.place.lekki
    assert pipeline.where(db, lekki, 12).transfer == "Mama Put · GTBank · 0123456789"
    assert pipeline.where(db, lekki, 4).transfer is None  # inbox 4 takes collection only
    assert pipeline.where(db, lekki).transfer is not None  # no inbox: any of Lekki's accounts


# ------------------------------------------------------------------ 16g: choosing


def _say(live: Live, text: str, mid: int, **extra: Any) -> None:
    payload = message(text, mid=mid, conv=8, inbox=12, contact=56, **extra)
    pipeline.ingest(live.db, payload)
    pipeline.process(live.db, payload)


def _out(live: Live, call: int) -> str:
    """What the tools answered, in the model's call number `call`."""
    return str(live.brain.calls[call]["messages"][-1]["content"])


def test_the_bot_asks_for_the_branch_then_takes_it(shared: Live) -> None:
    db, lekki = shared.db, shared.place.lekki
    shared.brain.answers = [
        asks("menu_lookup", query="jollof"),
        said("Happy to help! Which branch: 1. Wuse or 2. Lekki?"),
    ]
    _say(shared, "How much is jollof?", mid=1)
    first = shared.brain.calls[0]
    assert "BRANCHES" in first["system"] and "1. Abuja Wuse\n2. Lagos Lekki" in first["system"]
    assert "No branch is chosen yet" in first["system"]
    assert "Depends on the branch" in first["system"]
    assert "choose_branch" in [t.name for t in first["tools"]]
    assert "Ask the customer which branch first (1. Abuja Wuse, 2. Lagos Lekki)" in _out(shared, 1)
    assert _branch(shared, 8) is None
    assert shared.chatwoot.statuses() == []  # answered, not handed off

    shared.brain.answers = [asks("choose_branch", branch="2"), said("Lekki it is.")]
    _say(shared, "2", mid=2)
    assert '"branch": "Lagos Lekki"' in _out(shared, 3) and "GTBank" in _out(shared, 3)
    assert _branch(shared, 8) == lekki
    person = db.scalars(select(ChatbotContact).where(ChatbotContact.contact_id == 56)).one()
    assert person.last_branch_id == lekki
    turns = list(db.scalars(select(ChatbotTurn).order_by(ChatbotTurn.created_at)))
    assert [t.branch_id for t in turns] == [None, lekki]
    # Next turn: the prompt says what was chosen, and the tools answer for Lekki.
    shared.brain.answers = [said("Anything else?")]
    _say(shared, "Thanks", mid=3)
    assert "The customer chose Lagos Lekki" in shared.brain.calls[4]["system"]
    assert "Lekki branch" in shared.brain.calls[4]["system"]
    # Analytics: the chat counts under Lekki, its first turn under "Branch not chosen".
    report = analytics.report(db, shared.actor("Chi"), analytics.filters("today"))
    rows = {r[0]: r[1:3] for r in report.branches}
    assert rows["Lagos Lekki"] == (1, 2) and rows[analytics.NOT_CHOSEN] == (0, 1)
    assert customers.detail(db, shared.actor("Chi"), person.id).last_branch == "Lagos Lekki"


def test_a_returning_customer_is_offered_their_last_branch(shared: Live) -> None:
    db = shared.db
    shared.brain.answers = [asks("choose_branch", branch="wuse"), said("Wuse it is.")]
    _say(shared, "Wuse please", mid=1)
    shared.brain.answers = [said("Welcome back! Wuse again?")]
    payload = message("Hello again", mid=2, conv=9, inbox=12, contact=56)
    pipeline.ingest(db, payload)
    pipeline.process(db, payload)
    assert "They chose Abuja Wuse last time" in shared.brain.calls[-1]["system"]
    assert _branch(shared, 9) is None  # suggested, not chosen


def test_a_branch_the_inbox_doesnt_serve_is_refused() -> None:
    options = [
        tools.Choice(uuid.uuid4(), "Wuse", None),
        tools.Choice(uuid.uuid4(), "Lekki Phase 1", "GTBank"),
    ]
    ctx = tools.ToolContext(None, None, choices=options)  # type: ignore[arg-type]
    assert "isn't one of the branches" in tools.choose_branch(ctx, "Ikeja")["error"]
    assert tools.choose_branch(ctx, "lekki")["branch"] == "Lekki Phase 1"
    assert ctx.chosen == options[1].branch_id
    assert tools.choose_branch(ctx, "1")["transfer_account"].startswith("None")
    none = tools.ToolContext(None, None)  # type: ignore[arg-type]
    assert "already set" in tools.choose_branch(none, "Wuse")["error"]
    assert "choose_branch" not in [t.name for t in tools.specs(none)]


def test_changing_branch_after_ordering_goes_to_the_branch_s_team(shared: Live) -> None:
    db, lekki = shared.db, shared.place.lekki
    shared.brain.answers = [asks("choose_branch", branch="Lekki"), said("Lekki it is.")]
    _say(shared, "Lekki", mid=1)
    db.scalars(
        select(ChatbotConversation).where(ChatbotConversation.conversation_id == 8)
    ).one().orders_placed = 1
    shared.brain.answers = [asks("choose_branch", branch="Wuse"), said("A colleague will help.")]
    _say(shared, "Actually make it Wuse", mid=2)
    state = db.scalars(
        select(ChatbotConversation).where(ChatbotConversation.conversation_id == 8)
    ).one()
    assert (state.bot_state, state.handoff_category) == ("handed_off", "branch_change")
    assert state.branch_id == lekki  # unchanged
    assert shared.chatwoot.statuses() == ["open"]
    assert shared.chatwoot.teams() == [4]  # Lekki's team in inbox 12
    note = next(m for m in shared.chatwoot.sent() if m["private"])["content"]
    assert "Branch: Lagos Lekki" in note and "Wants to change branch after ordering" in note


def test_a_handoff_before_choosing_stays_unassigned(shared: Live) -> None:
    _say(shared, "I want a refund", mid=1)  # a handoff keyword: no model call
    assert shared.chatwoot.statuses() == ["open"] and shared.chatwoot.teams() == []
    note = next(m for m in shared.chatwoot.sent() if m["private"])["content"]
    assert "Branch: Branch not chosen yet" in note


def test_a_team_chatwoot_refuses_is_noted(shared: Live) -> None:
    shared.chatwoot.refuse_teams = True
    shared.brain.answers = [asks("choose_branch", branch="Wuse"), said("Wuse it is.")]
    _say(shared, "Wuse", mid=1)
    _say(shared, "Let me talk to a person", mid=2)
    assert shared.chatwoot.teams() == [5]  # Wuse's team, refused
    note = next(m for m in shared.chatwoot.sent() if m["private"])["content"]
    assert "Branch: Abuja Wuse" in note and "Couldn't assign the team" in note
    assert shared.chatwoot.statuses() == ["open"]  # handed off all the same


def test_the_playground_can_start_before_a_branch_is_chosen(shared: Live) -> None:
    run = playground.run
    shared.brain.answers = [said("Which branch: 1. Wuse or 2. Lekki?")]
    result = run(shared.db, shared.actor("Chi"), "inbox:12", "Customer: Hi")
    assert result.branch == "Branch not chosen yet"
    assert "BRANCHES" in shared.brain.calls[-1]["system"]
    shared.brain.answers = [asks("choose_branch", branch="Lekki"), said("Lekki it is.")]
    result = run(shared.db, shared.actor("Chi"), "inbox:12", "Customer: Lekki")
    assert result.branch == "Lagos Lekki" and "The customer chose Lagos Lekki." in result.notes
