"""Stage 16d (ADR 0038): the chat bot's panel inside Chatwoot. A one-time code links a
panel to the person who confirms it in the ERP, once; the panel's bearer token ends after
30 minutes idle or when signed out, and writes need its CSRF token. A person's own
Chatwoot token is checked with Chatwoot and kept encrypted; what they do in the panel
goes out under it, and only for conversations Chatwoot lets them see. A fake provider
answers and Chatwoot is a mock: nothing reaches the internet."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.core.secrets import decrypt
from app.modules.chatbot import panel, pipeline
from app.modules.chatbot.models import ChatbotContact, ChatbotPanelLink, ChatbotPanelSession
from tests.chatbot.conftest import Live, message, said

pytestmark = pytest.mark.db
AGENT_TOKEN = "agent-token-77aa1234"


def _linked(live: Live) -> panel.NewSession:
    link = panel.new_link(live.db)
    panel.confirm(live.db, live.actor("Chi"), link.code.lower().replace("-", " "))
    got = panel.claim(live.db, link.nonce, "Chrome on Windows")
    assert got is not None
    return got


def test_a_code_links_a_panel_once(live: Live) -> None:
    db = live.db
    link = panel.new_link(db)
    assert len(link.code) == 9 and link.code[4] == "-"
    assert panel.claim(db, link.nonce) is None  # not confirmed yet
    with pytest.raises(PermissionDenied):
        panel.confirm(db, live.actor("Hauwa"), link.code)  # no chatbot.panel.use
    with pytest.raises(ValidationFailed):
        panel.confirm(db, live.actor("Chi"), "ABCD-EFGH")
    panel.confirm(db, live.actor("Chi"), link.code)
    with pytest.raises(ValidationFailed):
        panel.confirm(db, live.actor("Chi"), link.code)  # confirmed already
    got = panel.claim(db, link.nonce)
    assert got is not None and got.token and got.csrf
    with pytest.raises(NotFound):
        panel.claim(db, link.nonce)  # once only
    stale = panel.new_link(db)
    db.scalars(
        select(ChatbotPanelLink).where(ChatbotPanelLink.code == stale.code)
    ).one().expires_at = clock.now() - timedelta(seconds=1)
    with pytest.raises(ValidationFailed):
        panel.confirm(db, live.actor("Chi"), stale.code)
    stored = db.scalars(select(ChatbotPanelSession)).one()
    assert stored.token_hash != got.token  # only the hash is kept


def test_the_panel_session_ends(live: Live) -> None:
    db = live.db
    got = _linked(live)
    assert panel.actor_for(db, got.token, None, writing=False).full_name
    with pytest.raises(PermissionDenied):
        panel.actor_for(db, got.token, "wrong", writing=True)
    assert panel.actor_for(db, got.token, got.csrf, writing=True)
    with pytest.raises(PermissionDenied):
        panel.actor_for(db, "not-a-token", None, writing=False)
    rows = panel.sessions(db, live.actor("Chi"))
    assert [r.user_agent for r in rows] == ["Chrome on Windows"]
    row = db.scalars(select(ChatbotPanelSession)).one()
    row.last_seen_at = clock.now() - timedelta(minutes=31)
    with pytest.raises(PermissionDenied):
        panel.actor_for(db, got.token, None, writing=False)
    again = _linked(live)
    assert panel.sign_out(db, live.actor("Chi")) == 2
    with pytest.raises(PermissionDenied):
        panel.actor_for(db, again.token, None, writing=False)


def test_the_agent_s_own_token(live: Live) -> None:
    db, chi = live.db, live.actor("Chi")
    with pytest.raises(ValidationFailed):
        panel.save_token(db, chi, "wrong-token-0000")  # Chatwoot refuses it
    saved = panel.save_token(db, chi, AGENT_TOKEN)
    assert decrypt(saved.token_encrypted) == AGENT_TOKEN and saved.token_hint == "1234"
    assert (saved.chatwoot_user_id, saved.chatwoot_name) == (12, "Chi Test")
    probe = live.chatwoot.requests[-1]
    assert probe.url.path == "/api/v1/profile" and probe.headers["api_access_token"] == AGENT_TOKEN
    panel.remove_token(db, chi)
    assert panel.agent_token(db, chi) is None


def test_the_panel_acts_as_the_agent(live: Live) -> None:
    db, chi = live.db, live.actor("Chi")
    live.brain.answers = [said("Coca-Cola is available.")]
    pipeline.ingest(db, message("Do you have Coke?", mid=51))
    pipeline.process(db, message("Do you have Coke?", mid=51))
    with pytest.raises(Conflict, match="Save your Chatwoot access token"):
        panel.view(db, chi, 7)
    panel.save_token(db, chi, AGENT_TOKEN)
    with pytest.raises(PermissionDenied):
        panel.view(db, chi, 99)  # Chatwoot won't show it to this agent
    v = panel.view(db, chi, 7)
    assert v.branch == "Lagos Lekki" and v.latest is not None and not v.latest.handoff
    assert [m.content for m in v.transcript][-1].endswith("Coca-Cola is available.")
    assert v.contact_name == "Adaeze Okafor" and v.user

    panel.set_status(db, chi, 7, "open")
    toggle = live.chatwoot.requests[-1]
    assert json.loads(toggle.content) == {"status": "open"}
    assert toggle.headers["api_access_token"] == AGENT_TOKEN  # as the agent, not the bot
    assert panel.view(db, chi, 7).state.bot_state == "handed_off"  # type: ignore[union-attr]

    panel.send(db, chi, 7, "Hello, I'm Chi from the restaurant.", private=False)
    panel.send(db, chi, 7, "Checked stock: fine.", private=True)
    sent = [r for r in live.chatwoot.requests if r.url.path.endswith("/messages")][-2:]
    assert [json.loads(r.content)["private"] for r in sent] == [False, True]
    assert {r.headers["api_access_token"] for r in sent} == {AGENT_TOKEN}
    with pytest.raises(ValidationFailed):
        panel.send(db, chi, 7, "  ", private=False)

    live.brain.answers = [said("Yes, we have Coca-Cola 50cl.")]
    assert panel.draft(db, chi, 7) == "Yes, we have Coca-Cola 50cl."
    assert panel.translate(db, chi, 7, "Thank you", "yo") == "Ẹ ṣé"
    with pytest.raises(ValidationFailed):
        panel.translate(db, chi, 7, "Thank you", "fr")

    panel.save_memory(
        db,
        chi,
        7,
        {
            "name": "Adaeze O.",
            "preferred_language": "pcm",
            "preferences": "No pepper",
            "notes": "Regular",
        },
    )
    person = db.scalars(select(ChatbotContact)).one()
    assert (person.name, person.preferred_language, person.preferences) == (
        "Adaeze O.",
        "pcm",
        "No pepper",
    )
    with pytest.raises(ValidationFailed):
        panel.save_memory(db, chi, 7, {"preferred_language": "klingon"})
