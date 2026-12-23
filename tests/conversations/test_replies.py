"""Customer conversations, 19b (ADR 0042): replies go out with the person's own Chatwoot
token and take the chat over; notes change nothing; WhatsApp closes after 24 hours; chats
are given to colleagues who see them; the right people hear a customer is waiting."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select
from tests.conversations.conftest import PNG, Desk

from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.files import scanner
from app.modules.chatbot.models import ChatbotConversation
from app.modules.conversations import chats, replies, sync
from app.modules.conversations.models import ConversationChat
from app.notifications.models import Notification

pytestmark = pytest.mark.db


def _tokens(desk: Desk) -> None:
    replies.save_token(desk.db, desk.actor("Dayo"), "dayo-token-11112222")
    replies.save_token(desk.db, desk.actor("Efe"), "efe-token-33334444")


def _chat(desk: Desk, number: int) -> ConversationChat:
    return desk.db.scalars(
        select(ConversationChat).where(ConversationChat.chatwoot_id == number)
    ).one()


def _told(desk: Desk, who: str) -> list[str]:
    user_id = desk.actor(who).user_id
    return list(
        desk.db.scalars(
            select(Notification.title)
            .where(
                Notification.user_id == user_id,
                Notification.entity_type == "conversation_chat",
            )
            .order_by(Notification.created_at, Notification.title)
        )
    )


def test_a_reply_takes_the_chat_over_from_the_bot(desk: Desk) -> None:
    a = desk.account
    a.chat(501, 4, "Amaka Obi", status="pending")
    desk.db.add(ChatbotConversation(conversation_id=501, inbox_id=4, bot_state="active"))
    desk.show(4)
    sync.sync_all(desk.db)
    chat, dayo = _chat(desk, 501), desk.actor("Dayo")
    before = replies.box(desk.db, dayo, chat.id)
    assert before.may_reply and not before.has_token and before.bot_answering
    with pytest.raises(Conflict):  # no token yet: nothing is sent
        replies.send(desk.db, dayo, chat.id, "Hello")
    _tokens(desk)
    # A private note changes nothing.
    assert replies.send(desk.db, dayo, chat.id, "Trade customer", private=True) is None
    assert a.conversations[501]["status"] == "pending" and chat.assignee_id is None
    # A reply opens it, stops the bot and assigns it.
    assert replies.send(desk.db, dayo, chat.id, "  Good morning Amaka  ") is None
    assert a.conversations[501]["status"] == "open" == chat.status
    assert a.conversations[501]["meta"]["assignee"]["id"] == 41 == chat.assignee_id
    state = desk.db.scalars(
        select(ChatbotConversation).where(ChatbotConversation.conversation_id == 501)
    ).one()
    assert state.bot_state == "handed_off"
    view = chats.chat(desk.db, dayo, chat.id)
    assert [(b.kind, b.sender, b.content) for b in view.bubbles[-2:]] == [
        ("note", "Dayo Chatwoot", "Trade customer"),
        ("outgoing", "Dayo Chatwoot", "Good morning Amaka"),
    ]
    # The next copy adds nothing twice.
    count = len(view.bubbles)
    sync.refresh_chat(desk.db, 501)
    assert len(chats.chat(desk.db, dayo, chat.id).bubbles) == count
    # Replying to a chat someone else has doesn't take it from them.
    replies.send(desk.db, desk.actor("Efe"), chat.id, "Me too")
    assert chat.assignee_id == 41


def test_nothing_changes_when_chatwoot_refuses(desk: Desk) -> None:
    a = desk.account
    a.chat(511, 5, "Ngozi Eze", status="resolved")
    desk.show(5, desk.lekki)
    sync.sync_all(desk.db)
    _tokens(desk)
    chat, dayo = _chat(desk, 511), desk.actor("Dayo")
    a.down = True
    with pytest.raises(Conflict):
        replies.send(desk.db, dayo, chat.id, "Hello")
    assert chat.status == "resolved" and chat.assignee_id is None
    assert len(chats.chat(desk.db, dayo, chat.id).bubbles) == 1
    a.down = False
    for text in ("   ", "x" * 4001):
        with pytest.raises(ValidationFailed):
            replies.send(desk.db, dayo, chat.id, text)
    # Outside your branch the chat isn't found; without the permission it's refused.
    with pytest.raises(NotFound):
        replies.send(desk.db, desk.actor("Efe"), chat.id, "Hello")
    with pytest.raises(PermissionDenied):
        replies.send(desk.db, desk.actor("Hauwa"), chat.id, "Hello")


def test_whatsapp_closes_24_hours_after_the_customers_last_message(desk: Desk) -> None:
    a = desk.account
    a.chat(521, 4, "Late WhatsApp", ago=timedelta(hours=25))
    a.chat(522, 5, "Late Facebook", ago=timedelta(hours=25))
    desk.show(4)
    desk.show(5, desk.lekki)
    sync.sync_all(desk.db)
    _tokens(desk)
    dayo = desk.actor("Dayo")
    late, other = _chat(desk, 521), _chat(desk, 522)
    assert replies.box(desk.db, dayo, late.id).window_closed
    with pytest.raises(Conflict) as closed:
        replies.send(desk.db, dayo, late.id, "Are you still coming?")
    assert "approved templates" in closed.value.message
    replies.send(desk.db, dayo, late.id, "Call them instead", private=True)
    assert not replies.box(desk.db, dayo, other.id).window_closed
    replies.send(desk.db, dayo, other.id, "Are you still coming?")
    a.say(521, "I'm here")
    sync.refresh_chat(desk.db, 521)
    replies.send(desk.db, dayo, late.id, "Welcome back")


class _Infected:
    def scan(self, chunks):  # type: ignore[no-untyped-def]
        return scanner.ScanResult(False, "Eicar")


def test_files_are_checked_then_sent(desk: Desk) -> None:
    a = desk.account
    a.chat(531, 5, "Photo Customer")
    desk.show(5, desk.lekki)
    sync.sync_all(desk.db)
    _tokens(desk)
    chat, dayo = _chat(desk, 531), desk.actor("Dayo")
    replies.send(desk.db, dayo, chat.id, "", upload=replies.Upload("cooker.png", PNG))
    sent = next(r for r in a.requests if b"attachments[]" in r.content)
    assert b'filename="cooker.png"' in sent.content and PNG in sent.content
    with pytest.raises(ValidationFailed) as refused:
        replies.send(desk.db, dayo, chat.id, "", upload=replies.Upload("run.exe", b"MZ" * 99))
    assert "file" in refused.value.field_errors
    scanner.set_scanner(_Infected())
    try:
        with pytest.raises(ValidationFailed) as infected:
            replies.send(desk.db, dayo, chat.id, "", upload=replies.Upload("a.png", PNG))
    finally:
        scanner.set_scanner(None)
    assert "virus" in infected.value.field_errors["file"]


def test_a_chat_is_given_to_someone_who_sees_it(desk: Desk) -> None:
    a = desk.account
    a.chat(541, 5, "Lekki Only")
    a.chat(542, 4, "Shared")
    desk.show(5, desk.lekki)
    desk.show(4)
    sync.sync_all(desk.db)
    _tokens(desk)
    dayo, efe = desk.actor("Dayo"), desk.actor("Efe")
    lekki, shared = _chat(desk, 541), _chat(desk, 542)
    assert [p.user_id for p in replies.people(desk.db, lekki)] == [dayo.user_id]
    with pytest.raises(NotFound):
        replies.assign(desk.db, dayo, lekki.id, efe.user_id)
    with pytest.raises(NotFound):
        replies.assign(desk.db, dayo, lekki.id, uuid.uuid4())
    replies.assign(desk.db, dayo, shared.id, efe.user_id)
    assert a.conversations[542]["meta"]["assignee"]["id"] == 42 == shared.assignee_id
    assert len(_told(desk, "Efe")) == 1 and "Shared" in _told(desk, "Efe")[0]
    replies.assign(desk.db, dayo, lekki.id, dayo.user_id)
    assert _told(desk, "Dayo") == []  # you aren't told what you did yourself
    replies.assign(desk.db, efe, shared.id, None)
    assert a.conversations[542]["meta"]["assignee"] is None and shared.assignee_id is None
    replies.set_status(desk.db, dayo, lekki.id, "resolved")
    assert a.conversations[541]["status"] == "resolved" == lekki.status
    with pytest.raises(ValidationFailed):
        replies.set_status(desk.db, dayo, lekki.id, "deleted")


def test_repliers_hear_once_that_a_customer_is_waiting(desk: Desk) -> None:
    a = desk.account
    a.chat(551, 5, "First Copy")
    desk.show(5, desk.lekki)
    desk.show(4)
    sync.sync_all(desk.db)
    assert _told(desk, "Dayo") == []  # an inbox's first copy is old news
    a.chat(552, 5, "Ngozi Eze", ago=timedelta(0))
    sync.sync_all(desk.db)
    assert _told(desk, "Dayo") == ["Ngozi Eze is waiting for a reply"]
    assert _told(desk, "Efe") == [] == _told(desk, "Chi")  # another branch, and none
    a.say(552, "Hello?")
    sync.refresh_chat(desk.db, 552)
    assert len(_told(desk, "Dayo")) == 1  # once per wait
    # Answered, then a new message: the person who has the chat hears.
    _tokens(desk)
    replies.send(desk.db, desk.actor("Dayo"), _chat(desk, 552).id, "Hi Ngozi")
    sync.refresh_chat(desk.db, 552)
    assert len(_told(desk, "Dayo")) == 1
    a.say(552, "Is it in stock?", when=_later())
    sync.refresh_chat(desk.db, 552)
    assert _told(desk, "Dayo") == [
        "New message from Ngozi Eze",
        "Ngozi Eze is waiting for a reply",
    ]
    # While the bot answers nobody hears; once it hands over, every branch of the inbox.
    a.chat(553, 4, "Bot Customer", status="pending")
    sync.refresh_chat(desk.db, 553)
    assert _told(desk, "Efe") == []
    a.conversations[553]["status"] = "open"
    sync.refresh_chat(desk.db, 553)
    assert _told(desk, "Efe") == ["Bot Customer is waiting for a reply"]
    assert "Bot Customer is waiting for a reply" in _told(desk, "Dayo")


def _later():  # type: ignore[no-untyped-def]
    from app.core import clock

    return clock.now() + timedelta(seconds=5)
