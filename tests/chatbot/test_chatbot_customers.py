"""Stage 16e (ADR 0038): customer data, analytics and the keeping period. Customers are
found by name or phone, with masked phones; deleting memory keeps chats, deleting all
removes everything the bot kept for them, and the audit records counts only. Analytics
count a period's chats, handoffs, unanswered questions, orders and spend, and CSVs can't
smuggle formulas. The nightly clean-up deletes chats past the keeping period and keeps
memory. A fake provider answers and Chatwoot is a mock."""

import csv
import io
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select

from app.audit.models import AuditLog
from app.core import clock
from app.core.errors import PermissionDenied
from app.modules.chatbot import analytics, common, customers, keeping, pipeline
from app.modules.chatbot.models import (
    ChatbotContact,
    ChatbotConversation,
    ChatbotMessage,
    ChatbotNotice,
    ChatbotTurn,
    ChatbotWebhookEvent,
)
from app.modules.pos import bot as pos_bot
from app.modules.pos.models import BotOrder
from tests.chatbot.conftest import Live, asks, message, said

pytestmark = pytest.mark.db


def _chat(live: Live, text: str, mid: int, **extra: Any) -> None:
    payload = message(text, mid=mid, **extra)
    pipeline.ingest(live.db, payload)
    pipeline.process(live.db, payload)


def _count(live: Live, model: Any) -> int:
    return int(live.db.scalar(select(func.count()).select_from(model)) or 0)


@pytest.fixture()
def chats(live: Live) -> Live:
    """Adaeze (contact 55) orders a Coke in conversation 7; Chinedu (56) asks for a refund
    in conversation 8."""
    order = {
        "type": "takeaway",
        "items": [{"name": "Coca-Cola 50cl", "quantity": 1}],
        "payment": "collection",
    }
    live.brain.answers = [asks("place_order", **order), said("Your order is in.")]
    _chat(live, "One Coke for pickup, yes", 11)
    _chat(live, '=HYPERLINK("x") I want a refund', 12, conv=8, contact=56, phone="+2348051111180")
    return live


def test_customers_are_found_by_name_or_phone(chats: Live) -> None:
    db, chi = chats.db, chats.actor("Chi")
    with pytest.raises(PermissionDenied):
        customers.search(db, chats.actor("Hauwa"))
    assert customers.search(db, chi)[1] == 2
    by_phone, _ = customers.search(db, chi, "0803 111 2222")
    assert [(r.name, r.phone, r.chats, r.orders) for r in by_phone] == [
        ("Adaeze Okafor", "0803 *** 2222", 1, 1)
    ]
    assert customers.search(db, chi, "adaeze")[1] == 2  # both chats come from "Adaeze Okafor"
    detail = customers.detail(db, chi, by_phone[0].id)
    assert [c.conversation_id for c in detail.chats] == [7]
    assert detail.chats[0].messages[0].content == "One Coke for pickup, yes"
    assert detail.orders[0]["number"] == "BOT-00001"
    detail.contact.summaries = [
        {"date": "2026-12-02", "summary": "Asked about hours."},
        {"date": "not a date", "summary": "Ordered a Coke."},
    ]
    past = customers.detail(db, chi, by_phone[0].id).past
    assert past == [(None, "Ordered a Coke."), (date(2026, 12, 2), "Asked about hours.")]


def test_deleting_memory_keeps_the_chats(chats: Live) -> None:
    db, chi = chats.db, chats.actor("Chi")
    adaeze = customers.search(db, chi, "08031112222")[0][0]
    customers.delete_memory(db, chi, adaeze.id)
    assert _count(chats, ChatbotContact) == 1
    assert db.scalar(
        select(func.count()).select_from(ChatbotMessage).where(ChatbotMessage.conversation_id == 7)
    )


def test_deleting_everything_and_the_audit_keeps_counts(chats: Live) -> None:
    db, chi = chats.db, chats.actor("Chi")
    chinedu = customers.search(db, chi, "+234805")[0][0]
    db.add(ChatbotNotice(conversation_id=8, body="Your order …"))
    db.flush()
    erased = customers.delete_all(db, chi, chinedu.id)
    assert (
        erased.conversations == 1
        and erased.messages >= 1
        and erased.turns == 1
        and erased.notices == 1
    )
    gone = [
        db.scalar(select(func.count()).select_from(m).where(m.conversation_id == 8))
        for m in (
            ChatbotMessage,
            ChatbotTurn,
            ChatbotConversation,
            ChatbotWebhookEvent,
            ChatbotNotice,
        )
    ]
    assert gone == [0, 0, 0, 0, 0]
    assert db.scalar(
        select(func.count()).select_from(ChatbotMessage).where(ChatbotMessage.conversation_id == 7)
    )
    entry = db.scalars(
        select(AuditLog).where(AuditLog.action == "chatbot.customer.delete_all")
    ).one()
    assert entry.changes is not None and "refund" not in str(entry.changes).lower()
    assert entry.changes["conversations"] == 1


def test_analytics_and_csv(chats: Live) -> None:
    db, chi = chats.db, chats.actor("Chi")
    [order] = list(db.scalars(select(BotOrder)))
    pos_bot.accept(db, chats.actor("Femi"), chats.place.c.till, order.id)
    r = analytics.report(db, chi, analytics.filters("today"))
    assert (r.chats, r.answered, r.handed_off) == (2, 1, 1)
    assert (r.orders, r.accepted, r.rejected, r.waiting) == (1, 1, 0, 0)
    assert r.reasons == [("refund", "Refund", True, 1)]
    assert r.branches == [("Lagos Lekki", 2, 1, 1, 1)]
    assert len(r.by_day) == 1 and r.by_day[0][1] >= 2 and r.spend > 0
    assert analytics.filters("last_month").end < clock.today().replace(day=1)
    assert analytics.filters("custom", "2026-12-09", "2026-12-01").start.isoformat() == "2026-12-01"
    # A customer's question can't become a spreadsheet formula.
    bad = analytics.cell('=HYPERLINK("x")')
    assert bad.startswith("'=")
    rows = list(csv.reader(io.StringIO(analytics.as_csv(r, "reasons").decode("utf-8-sig"))))
    assert rows == [["Reason", "Red flag", "Count"], ["Refund", "yes", "1"]]


def test_the_nightly_clean_up(chats: Live) -> None:
    db = chats.db
    common.settings(db).keep_days = 30
    old = clock.now() - timedelta(days=31)
    for row in db.scalars(select(ChatbotMessage).where(ChatbotMessage.conversation_id == 8)):
        row.created_at = old
    for row in db.scalars(select(ChatbotTurn).where(ChatbotTurn.conversation_id == 8)):
        row.created_at = old
    db.add(ChatbotNotice(conversation_id=8, body="sent long ago", status="sent", created_at=old))
    db.add(ChatbotNotice(conversation_id=8, body="still waiting", created_at=old))
    db.flush()
    out = keeping.purge(db)
    assert out["messages"] >= 1 and out["turns"] == 1 and out["notices"] == 1
    assert not db.scalar(
        select(func.count()).select_from(ChatbotMessage).where(ChatbotMessage.conversation_id == 8)
    )
    assert db.scalar(
        select(func.count()).select_from(ChatbotMessage).where(ChatbotMessage.conversation_id == 7)
    )
    assert _count(chats, ChatbotContact) == 2  # memory stays
    assert [n.body for n in db.scalars(select(ChatbotNotice))] == ["still waiting"]
