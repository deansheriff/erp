"""Customer conversations, 19a (ADR 0042): the settings read Chatwoot's inboxes with an
administrator's token; shown inboxes are copied (recent chats, their messages, the
customer's chosen branch); people see chats by branch; the webhook only says which chat
changed; files pass through after the same check."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select
from tests.conversations.conftest import AGENT_TOKEN, Desk

from app.core.errors import NotFound, PermissionDenied, ValidationFailed
from app.modules.chatbot.models import ChatbotConversation
from app.modules.conversations import chats, common, setup, sync
from app.modules.conversations.models import ConversationChat, ConversationMessage

pytestmark = pytest.mark.db


def _names(desk: Desk, who: str, tab: str = "open") -> set[str]:
    listing = chats.listing(desk.db, desk.actor(who), chats.clean(tab, ""))
    return {r.name for r in listing.rows}


def test_settings_read_the_inboxes_with_an_administrators_token(desk: Desk) -> None:
    view = setup.view(desk.db, desk.actor("Chi"))
    by_name = {i.name: i for i in view.inboxes}
    assert set(by_name) == {
        "Sherpackage WhatsApp",
        "Facebook Sherpackage",
        "Instagram @sherpackage",
        "orders@ email",
    }
    assert view.reader_hint == "1234" and view.reader_name == "Sade Admin"
    whatsapp = by_name["Sherpackage WhatsApp"]
    assert whatsapp.bot and [n for _, n in whatsapp.branches] == ["Lagos Lekki", "Abuja Wuse"]
    assert not by_name["orders@ email"].supported  # email comes later
    with pytest.raises(ValidationFailed) as refused:
        desk.show(7)
    assert "isn't supported yet" in refused.value.field_errors["shown"]
    # An agent's token can't read every inbox.
    with pytest.raises(ValidationFailed) as agent:
        setup.save_sync(desk.db, desk.actor("Chi"), setup.SyncInput("30", AGENT_TOKEN))
    assert "administrator" in agent.value.field_errors["reader_token"]
    with pytest.raises(PermissionDenied):
        setup.view(desk.db, desk.actor("Dayo"))


def test_shown_inboxes_are_copied_from_the_last_days(desk: Desk) -> None:
    a = desk.account
    a.chat(101, 5, "Ngozi Eze", assignee="Amaka")
    a.say(101, "Customer prefers delivery after 6pm", kind=1, private=True, sender="agent")
    a.say(101, "Noted, see you at 6.", kind=1, sender="agent")
    a.chat(102, 5, "Old Customer", ago=timedelta(days=45))  # before the 30 days
    a.chat(103, 6, "Hidden Inbox")  # Instagram isn't shown
    desk.show(5, desk.lekki)
    assert sync.sync_all(desk.db) == 1
    chat = desk.db.scalars(
        select(ConversationChat).where(ConversationChat.chatwoot_id == 101)
    ).one()
    assert chat.contact_name == "Ngozi Eze" and chat.assignee_name == "Amaka"
    assert chat.preview == "Noted, see you at 6." and chat.last_incoming_at is not None
    kinds = [
        (m.kind, m.private, m.sender_name)
        for m in desk.db.scalars(
            select(ConversationMessage)
            .where(ConversationMessage.chat_id == chat.id)
            .order_by(ConversationMessage.sent_at, ConversationMessage.chatwoot_id)
        )
    ]
    assert kinds == [
        ("incoming", False, ""),
        ("outgoing", True, "Amaka"),
        ("outgoing", False, "Amaka"),
    ]
    assert common.settings(desk.db).last_sync_ok
    # The next check copies only what changed, and new messages are added once.
    a.say(101, "Thank you!")
    sync.sync_all(desk.db)
    count = desk.db.scalar(
        select(func.count())
        .select_from(ConversationMessage)
        .where(ConversationMessage.chat_id == chat.id)
    )
    assert count == 4 and chat.preview == "Thank you!"


def test_people_see_the_chats_of_their_branch(desk: Desk) -> None:
    a = desk.account
    a.chat(201, 5, "Facebook Lekki")  # Facebook: Lekki only
    a.chat(202, 6, "Instagram Nobody")  # Instagram: no branch
    a.chat(203, 4, "Shared Unchosen")  # WhatsApp shared by Lekki and Wuse
    a.chat(204, 4, "Shared Chose Wuse")
    desk.db.add(ChatbotConversation(conversation_id=204, inbox_id=4, branch_id=desk.wuse))
    desk.db.flush()
    desk.show(5, desk.lekki)
    desk.show(6)
    desk.show(4)
    sync.sync_all(desk.db)
    assert _names(desk, "Chi") == {
        "Facebook Lekki",
        "Instagram Nobody",
        "Shared Unchosen",
        "Shared Chose Wuse",
    }
    assert _names(desk, "Dayo") == {"Facebook Lekki", "Shared Unchosen"}
    assert _names(desk, "Efe") == {"Shared Unchosen", "Shared Chose Wuse"}
    with pytest.raises(PermissionDenied):
        _names(desk, "Hauwa")
    rows = {
        r.name: r for r in chats.listing(desk.db, desk.actor("Chi"), chats.clean("open", "")).rows
    }
    assert rows["Shared Unchosen"].branch == "Branch not chosen yet"
    assert rows["Shared Chose Wuse"].branch == "Abuja Wuse"
    assert rows["Instagram Nobody"].branch is None
    # A chat outside your branch isn't found, nor are its files.
    wuse_chat = desk.db.scalars(
        select(ConversationChat.id).where(ConversationChat.chatwoot_id == 204)
    ).one()
    with pytest.raises(NotFound):
        chats.chat(desk.db, desk.actor("Dayo"), wuse_chat)
    seen = chats.chat(desk.db, desk.actor("Efe"), wuse_chat)
    assert (
        seen.branch == "Abuja Wuse"
        and chats.card(desk.db, chats.visible_chat(desk.db, desk.actor("Chi"), seen.id)).phone
        == "+234 803 ••• 2222"
    )
    # Filters: by branch and by search.
    lekki_only = chats.clean("open", "", branch=str(desk.lekki))
    assert {r.name for r in chats.listing(desk.db, desk.actor("Chi"), lekki_only).rows} == {
        "Facebook Lekki",
        "Shared Unchosen",
    }
    found = chats.listing(desk.db, desk.actor("Chi"), chats.clean("open", "nobody")).rows
    assert [r.name for r in found] == ["Instagram Nobody"]


def test_the_webhook_names_a_chat_and_the_erp_reads_it(desk: Desk) -> None:
    a = desk.account
    a.chat(301, 5, "Webhook Customer")
    desk.show(5, desk.lekki)
    forged = {
        "event": "message_created",
        "content": "Words Chatwoot never sent",
        "conversation": {"display_id": 301, "inbox_id": 5},
    }
    target = sync.webhook_target(desk.db, forged)
    assert target == 301
    assert sync.webhook_target(desk.db, {**forged, "event": "contact_updated"}) is None
    hidden = {**forged, "conversation": {"display_id": 301, "inbox_id": 6}}
    assert sync.webhook_target(desk.db, hidden) is None
    assert sync.refresh_chat(desk.db, target)
    contents = set(
        desk.db.scalars(
            select(ConversationMessage.content)
            .join(ConversationChat)
            .where(ConversationChat.chatwoot_id == 301)
        )
    )
    assert contents == {"Hello from Webhook Customer"}


def test_files_are_passed_through_after_the_same_check(desk: Desk) -> None:
    a = desk.account
    a.chat(401, 5, "Photo Sender")
    photo = {
        "file_type": "image",
        "data_url": "https://chat.example.ng/rails/active_storage/blobs/photo.png",
        "file_size": 70,
    }
    a.say(401, "", files=[photo])
    evil = {**photo, "data_url": "javascript:alert(1)"}
    a.say(401, "and this", files=[evil])
    desk.show(5, desk.lekki)
    sync.sync_all(desk.db)
    chat_id = desk.db.scalars(
        select(ConversationChat.id).where(ConversationChat.chatwoot_id == 401)
    ).one()
    view = chats.chat(desk.db, desk.actor("Dayo"), chat_id)
    with_files = [b for b in view.bubbles if b.files]
    assert len(with_files) == 1 and with_files[0].files[0]["type"] == "image"
    assert view.bubbles[-1].content == "and this" and not view.bubbles[-1].files
    link = chats.file(desk.db, desk.actor("Dayo"), chat_id, with_files[0].id, 0)
    assert link.url.endswith("/photo.png")
    with pytest.raises(NotFound):
        chats.file(desk.db, desk.actor("Efe"), chat_id, with_files[0].id, 0)
    with pytest.raises(NotFound):
        chats.file(desk.db, desk.actor("Dayo"), chat_id, with_files[0].id, 3)
