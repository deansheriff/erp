"""WhatsApp templates (ADR 0042, 19c): read from Chatwoot, switched on by a manager,
filled in the way Meta and Twilio each expect, and sent once 24 hours have passed."""

import json
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select
from tests.conversations.conftest import TEMPLATES, Desk

from app.core.errors import Conflict, PermissionDenied, ValidationFailed
from app.modules.conversations import replies, setup, sync, whatsapp
from app.modules.conversations.models import (
    ConversationChat,
    ConversationInbox,
    ConversationTemplate,
)

pytestmark = pytest.mark.db


def _row(item: dict[str, Any]) -> ConversationTemplate:
    return ConversationTemplate(**item)


def _meta(*components: dict[str, Any], **extra: Any) -> dict[str, Any]:
    item = {"name": "t", "status": "APPROVED", "category": "UTILITY", "language": "en"}
    [found] = whatsapp.read({"message_templates": [{**item, **extra, "components": components}]})
    return found


def test_meta_templates_are_filled_by_part() -> None:
    found = _meta(
        {"type": "HEADER", "format": "TEXT", "text": "Order {{1}}"},
        {
            "type": "BODY",
            "text": "Hello {{name}}, {{name}}!",
            "example": {"body_text_named_params": [{"param_name": "name", "example": "Ada"}]},
        },
        {
            "type": "BUTTONS",
            "buttons": [
                {"type": "QUICK_REPLY", "text": "Thanks"},
                {"type": "URL", "text": "Track", "url": "https://x.ng/{{1}}", "example": ["9"]},
                {"type": "COPY_CODE", "text": "Copy code"},
            ],
        },
        parameter_format="NAMED",
    )
    assert found["problem"] is None
    view = whatsapp.view(_row(found))
    assert [(b.field, b.example) for b in view.blanks] == [
        ("header_1", ""),
        ("body_name", "Ada"),
        ("button_1", "9"),
        ("button_2", ""),
    ]
    assert view.blanks[2].label == "End of the link in “Track”"
    # A blank without an example shows the words around it.
    assert [b.around for b in view.blanks] == ["Order ___", "", "", ""]
    assert [text for text, blank in view.pieces("body") if blank is None] == ["Hello ", ", ", "!"]
    assert view.pieces("header")[1] == ("1", view.blanks[0])
    long = whatsapp.view(
        _row(_meta({"type": "BODY", "text": "Dear {{1}}, order {{2}} is on its way"}))
    )
    assert [b.around for b in long.blanks] == [
        "Dear ___, order … is",
        "Dear …, order ___ is on its",
    ]
    given = {
        "header_1": "77",
        "body_name": ' Tunde\'s  \n"shop" <b>',
        "button_1": "abc",
        "button_2": "SAVE20",
    }
    filled = whatsapp.fill(_row(found), given)
    # New lines and straight quotes don't survive WhatsApp and Chatwoot; these do.
    assert filled.body == "Hello Tunde\u2019s “shop” b, Tunde\u2019s “shop” b!"
    assert filled.header == "Order 77"
    assert filled.params == {
        "name": "t",
        "category": "UTILITY",
        "language": "en",
        "processed_params": {
            "header": {"1": "77"},
            "body": {"name": "Tunde\u2019s “shop” b"},
            "buttons": [
                None,
                {"type": "url", "parameter": "abc"},
                {"type": "copy_code", "parameter": "SAVE20"},
            ],
        },
    }
    with pytest.raises(ValidationFailed) as caught:
        whatsapp.fill(_row(found), {**given, "body_name": "", "button_2": "X" * 16})
    assert set(caught.value.field_errors) == {"body_name", "button_2"}


def test_twilio_templates_take_flat_blanks() -> None:
    base = {"language": "en", "status": "approved", "category": "utility"}
    text = {
        "friendly_name": "ready",
        "template_type": "call_to_action",
        "body": "Order {{1}} is ready",
        "variables": {"1": "44", "2": "track/44"},
    }
    photo = {"friendly_name": "offer", "template_type": "media", "media_type": "image", "body": "x"}
    listed = {"templates": [{**base, **text}, {**base, **photo}]}
    ready, offer = whatsapp.read({"content_templates": listed})
    assert offer["problem"] == "It includes a photo. Send it from Chatwoot."
    filled = whatsapp.fill(_row(ready), {"body_1": "45", "body_2": "track/45"})
    assert filled.text == "Order 45 is ready"
    assert filled.params["processed_params"] == {"1": "45", "2": "track/45"}


def test_what_cannot_be_sent_says_why() -> None:
    body = {"type": "BODY", "text": "Hi"}
    assert "a document" in _meta({"type": "HEADER", "format": "DOCUMENT"}, body)["problem"]
    assert _meta({"type": "CAROUSEL", "cards": []}, body)["problem"]
    flow = {"type": "BUTTONS", "buttons": [{"type": "FLOW", "text": "Book"}]}
    assert "button" in _meta(body, flow)["problem"]
    assert "sign-in codes" in _meta(body, category="AUTHENTICATION")["problem"]
    long = whatsapp.view(_row(_meta({"type": "BODY", "text": "{{1}} " + "x" * 1000})))
    assert long.problem is None
    with pytest.raises(ValidationFailed) as caught:
        whatsapp.fill(
            _row(_meta({"type": "BODY", "text": "{{1}} " + "x" * 1000})), {"body_1": "y" * 60}
        )
    assert "too long" in caught.value.field_errors["form"]
    assert whatsapp.read({"message_templates": None}) == []
    assert whatsapp.read({"message_templates": ["odd", {"name": ""}]}) == []


def _template(desk: Desk, name: str) -> ConversationTemplate:
    return desk.db.scalars(
        select(ConversationTemplate).where(ConversationTemplate.name == name)
    ).one()


def _late_chat(desk: Desk, number: int = 700) -> ConversationChat:
    desk.show(4)
    desk.account.chat(number, 4, "Tunde Bakare", ago=timedelta(hours=30))
    sync.sync_all(desk.db)
    return desk.db.scalars(
        select(ConversationChat).where(ConversationChat.chatwoot_id == number)
    ).one()


def test_a_manager_switches_templates_on(desk: Desk) -> None:
    db, chi = desk.db, desk.actor("Chi")
    inbox = desk.inbox(4)
    # Approved ones are listed, all off; the one Meta hasn't approved isn't.
    assert [(t.name, t.allowed) for t in whatsapp.listed(db, inbox.id)] == [
        ("december_offer", False),
        ("item_back_in_stock", False),
    ]
    assert whatsapp.offered(db, 4) == []
    stock, offer = _template(desk, "item_back_in_stock"), _template(desk, "december_offer")
    with pytest.raises(PermissionDenied):
        setup.save_templates(db, desk.actor("Dayo"), inbox.id, [str(stock.id)])
    # One the ERP can't send stays off whatever is posted.
    setup.save_templates(db, chi, inbox.id, [str(stock.id), str(offer.id), "nonsense"])
    assert [t.name for t in whatsapp.offered(db, 4)] == ["item_back_in_stock"]
    assert whatsapp.offered(db, 5) == []
    # The next check keeps the choice, and stops offering one Meta paused.
    setup.check_now(db, chi)
    assert [t.name for t in whatsapp.offered(db, 4)] == ["item_back_in_stock"]
    desk.account.templates[0]["status"] = "PAUSED"
    setup.check_now(db, chi)
    assert whatsapp.offered(db, 4) == []
    desk.account.templates[0]["status"] = "APPROVED"
    setup.check_now(db, chi)
    assert [t.name for t in whatsapp.offered(db, 4)] == ["item_back_in_stock"]
    setup.save_templates(db, chi, inbox.id, [])
    assert whatsapp.offered(db, 4) == []


def test_sending_a_template_after_24_hours(desk: Desk) -> None:
    db, dayo = desk.db, desk.actor("Dayo")
    chat = _late_chat(desk)
    replies.save_token(db, dayo, "dayo-token-11112222")
    stock = _template(desk, "item_back_in_stock")
    given = {"body_1": "Tunde", "body_2": "2-burner cooker"}
    with pytest.raises(Conflict, match="isn't available"):
        replies.send_template(db, dayo, chat.id, stock.id, given)  # not switched on
    setup.save_templates(db, desk.actor("Chi"), desk.inbox(4).id, [str(stock.id)])
    with pytest.raises(ValidationFailed):
        replies.send_template(db, dayo, chat.id, stock.id, {"body_1": "Tunde"})
    desk.account.down = True
    with pytest.raises(Conflict):
        replies.send_template(db, dayo, chat.id, stock.id, given)
    desk.account.down = False
    assert replies.send_template(db, dayo, chat.id, stock.id, given) is None
    sent = [r for r in desk.account.requests if r.url.path.endswith("/700/messages")]
    body = json.loads([r for r in sent if r.method == "POST"][-1].content)
    text = "Hello Tunde, the 2-burner cooker you asked about is back."
    assert body["content"] == f"{text}\n\nSherpackage"
    assert body["template_params"] == {
        "name": "item_back_in_stock",
        "category": "UTILITY",
        "language": "en",
        "processed_params": {"body": {"1": "Tunde", "2": "2-burner cooker"}},
    }
    # It takes the chat over, as any reply does, and typing stays closed until they answer.
    assert (chat.status, chat.assignee_id) == ("open", 41)
    assert replies.box(db, dayo, chat.id).window_closed
    desk.account.say(700, "Yes please")
    sync.refresh_chat(db, 700)
    assert not replies.box(db, dayo, chat.id).window_closed
    with pytest.raises(Conflict, match="type freely"):
        replies.send_template(db, dayo, chat.id, stock.id, given)


def test_another_inboxs_template_is_refused(desk: Desk) -> None:
    db, dayo = desk.db, desk.actor("Dayo")
    chat = _late_chat(desk)
    replies.save_token(db, dayo, "dayo-token-11112222")
    other = ConversationInbox(inbox_id=9, name="Other WhatsApp", channel="whatsapp")
    db.add(other)
    db.flush()
    [item] = whatsapp.read({"message_templates": [TEMPLATES[0]]})
    row = ConversationTemplate(conversation_inbox_id=other.id, allowed=True, **item)
    db.add(row)
    db.flush()
    with pytest.raises(Conflict, match="isn't available"):
        replies.send_template(db, dayo, chat.id, row.id, {"body_1": "a", "body_2": "b"})
