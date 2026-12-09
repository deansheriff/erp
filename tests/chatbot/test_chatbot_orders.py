"""Stage 16c (ADR 0038): orders in the chat. place_order sends a confirmed order to the
branch's Incoming queue as the Restaurant bot; a transfer order needs the customer's
transfer receipt, which goes with it for the cashier; the POS's own rules still refuse
what it would refuse; the customer is told when a cashier accepts or rejects; the
Playground prices an order without sending it. A fake provider answers and Chatwoot is a
mock: nothing reaches the internet."""

from typing import Any

import pytest
from sqlalchemy import func, select

from app.files import service as files
from app.modules.chatbot import common, notices, pipeline, playground, tools
from app.modules.chatbot.models import ChatbotConversation, ChatbotNotice
from app.modules.pos import bot as pos_bot
from app.modules.pos.models import BotOrder
from tests.chatbot.conftest import Live, asks, message, said

pytestmark = pytest.mark.db
COKE = "Coca-Cola 50cl"


def _orders(live: Live) -> list[BotOrder]:
    return list(live.db.scalars(select(BotOrder).order_by(BotOrder.number)))


def _say(live: Live, text: str, mid: int, **extra: Any) -> None:
    payload = message(text, mid=mid, **extra)
    pipeline.ingest(live.db, payload)
    pipeline.process(live.db, payload)


def _receipt(live: Live, mid: int, host: str = "chat.example.ng") -> None:
    payload = message("", mid=mid)
    payload["attachments"] = [
        {
            "file_type": "image",
            "data_url": f"https://{host}/rails/active_storage/blobs/x/receipt.png",
            "file_size": 70,
        }
    ]
    assert pipeline.should_answer(payload) == (True, "ok")
    assert pipeline.content_of(payload) == "(The customer sent image without text.)"
    pipeline.ingest(live.db, payload)


def test_a_takeaway_paid_on_collection(live: Live) -> None:
    order = {
        "type": "takeaway",
        "items": [{"name": "coca cola", "quantity": 2}],
        "payment": "collection",
    }
    live.brain.answers = [asks("place_order", **order), said("Done! Your order is in.")]
    _say(live, "Yes, place it", mid=11)
    [row] = _orders(live)
    assert (row.client_ref, row.status, row.payment, row.customer_name) == (
        "chatwoot-7-1",
        "incoming",
        "collection",
        "Adaeze Okafor",
    )
    assert row.lines[0]["name"] == COKE and row.lines[0]["quantity"] == "2"
    call = live.brain.calls[1]["messages"][-1]
    assert call["role"] == "tool" and '"placed": true' in call["content"]
    assert '"number": "BOT-00001"' in call["content"]
    assert live.db.scalars(select(ChatbotConversation)).one().orders_placed == 1
    # A second order in the same chat gets its own id.
    live.brain.answers = [asks("place_order", **order), said("Your second order is in.")]
    _say(live, "Same again please", mid=12)
    assert [r.client_ref for r in _orders(live)] == ["chatwoot-7-1", "chatwoot-7-2"]


def test_the_pos_rules_and_missing_details_are_refused(live: Live) -> None:
    ctx = tools.ToolContext(live.db, live.place.lekki, None, 7, contact_name="Ada")

    def refused(**args: Any) -> str:
        out = tools.run(ctx, "place_order", args)
        assert out["placed"] is False, out
        return str(out["error"])

    coke = [{"name": COKE, "quantity": 1}]
    assert "takeaway or delivery" in refused(type="dine-in", items=coke, payment="collection")
    assert "paid by bank transfer" in refused(type="delivery", items=coke, payment="collection")
    assert "phone number" in refused(type="takeaway", items=coke, payment="collection")
    ctx.contact_phone = "+2348031112222"
    assert "isn't on the menu" in refused(
        type="takeaway", items=[{"name": "Pizza", "quantity": 1}], payment="collection"
    )
    assert "from 1 to 50" in refused(
        type="takeaway", items=[{"name": COKE, "quantity": 0}], payment="collection"
    )
    assert "isn't an option" in refused(
        type="takeaway",
        items=[{"name": COKE, "quantity": 1, "options": ["Large"]}],
        payment="collection",
    )
    assert "delivery zone" in refused(
        type="delivery", items=coke, payment="transfer", address="Ikorodu Road"
    )
    assert "transfer receipt" in refused(
        type="delivery",
        items=coke,
        payment="transfer",
        delivery_area="Admiralty Way",
        address="12 Admiralty Way",
    )
    _receipt(live, 21)
    minimum = refused(
        type="delivery",
        items=coke,
        payment="transfer",
        delivery_area="Admiralty Way",
        address="12 Admiralty Way",
    )
    assert "at least" in minimum  # the POS's own rule: ₦2,000 for Lekki Phase 1
    assert _orders(live) == []


def test_a_delivery_paid_by_transfer_carries_its_receipt(live: Live) -> None:
    db = live.db
    order = {
        "type": "delivery",
        "items": [{"name": COKE, "quantity": 4}],
        "delivery_area": "Admiralty Way",
        "address": "12 Admiralty Way, Lekki",
        "payment": "transfer",
    }
    _receipt(live, 31, host="evil.example.com")  # not Chatwoot's address
    live.brain.answers = [asks("place_order", **order), said("Please send the receipt again.")]
    _say(live, "I've paid", mid=32)
    assert _orders(live) == []
    assert "couldn't be read" in live.brain.calls[1]["messages"][-1]["content"]
    _receipt(live, 33)
    live.brain.answers = [asks("place_order", **order), said("Thank you! Your order is in.")]
    _say(live, "Sent it", mid=34)
    [row] = _orders(live)
    assert (row.order_type, row.payment, row.address) == (
        "delivery",
        "transfer",
        "12 Admiralty Way, Lekki",
    )
    receipt = files.current_file(db, purpose_key="pos_transfer_receipt", entity_id=str(row.id))
    assert receipt is not None and receipt.detected_mime == "image/png"
    assert receipt.status == "pending_scan"  # the cashier sees it once it's scanned
    assert pos_bot.receipts(db, [row])[row.id].id == receipt.id
    out = live.brain.calls[3]["messages"][-1]["content"]
    assert '"delivery_fee": 1500.0' in out and '"payment": "Bank transfer, receipt sent"' in out
    # The receipt went with this order; the next transfer order needs a new one.
    ctx = tools.ToolContext(db, live.place.lekki, "+2348031112222", 7, contact_name="Ada")
    again = tools.run(ctx, "place_order", order)
    assert again["placed"] is False and "transfer receipt" in again["error"]


def test_the_customer_hears_the_cashier_s_decision(live: Live) -> None:
    db = live.db
    takeaway = {
        "type": "takeaway",
        "items": [{"name": COKE, "quantity": 1}],
        "payment": "collection",
    }
    live.brain.answers = [
        asks("place_order", **takeaway),
        said("In!"),
        asks("place_order", **takeaway),
        said("In!"),
    ]
    _say(live, "Yes", mid=41)
    _say(live, "One more, yes", mid=42, conv=8, contact=56)
    first, second = _orders(live)
    femi = live.actor("Femi")
    pos_bot.accept(db, femi, live.place.c.till, first.id)
    pos_bot.reject(db, femi, live.place.c.till, second.id, reason="We've run out of Coke")
    queued = list(db.scalars(select(ChatbotNotice).order_by(ChatbotNotice.conversation_id)))
    assert [(n.conversation_id, n.body) for n in queued] == [
        (7, "Your order BOT-00001 is accepted and on its way to the kitchen."),
        (8, "Sorry, we couldn't take order BOT-00002: We've run out of Coke."),
    ]
    before = len(live.chatwoot.sent())
    assert notices.send_pending(db) == 2
    assert [m["content"] for m in live.chatwoot.sent()[before:]] == [n.body for n in queued]
    assert {n.status for n in queued} == {"sent"}
    assert notices.send_pending(db) == 0
    # The bot reads the status it can report.
    ctx = tools.ToolContext(db, live.place.lekki, "+2348031112222", 7)
    status = tools.run(ctx, "order_status", {"order_number": "BOT-00002"})
    assert status["orders"][0]["status"] == "rejected"


def test_the_playground_prices_without_sending(live: Live) -> None:
    db, chi = live.db, live.actor("Chi")
    order = {
        "type": "delivery",
        "items": [{"name": COKE, "quantity": 4}],
        "delivery_area": "Admiralty Way",
        "address": "12 Admiralty Way",
        "payment": "transfer",
    }
    chat = "Customer: 4 Cokes to 12 Admiralty Way\nBot: That's ₦3,600 with delivery.\nCustomer: Yes"
    live.brain.answers = [asks("place_order", **order), said("Please send the receipt first.")]
    no_receipt = playground.run(
        db, chi, str(live.place.lekki), chat, name="Ada", phone="08031112222"
    )
    assert no_receipt.order is None
    live.brain.answers = [
        asks("place_order", **order),
        said("Order BOT-(Playground) is in. Total ₦3,600."),
    ]
    result = playground.run(
        db, chi, str(live.place.lekki), chat, name="Ada", phone="08031112222", receipt_sent=True
    )
    assert result.order is not None and result.order["placed"] is False
    assert (result.order["delivery_fee"], result.order["customer"]) == (1500.0, "Ada")
    assert db.scalar(select(func.count()).select_from(BotOrder)) == 0  # nothing sent
    assert live.chatwoot.requests == []
    assert common.settings(db).switch == "on"
