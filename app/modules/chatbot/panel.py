"""The chat bot's panel inside Chatwoot (ADR 0038, 16d), ported from bott.

The panel is framed by Chatwoot, so it uses no cookies:
1. it asks for a one-time code (ten minutes) and shows it;
2. its person confirms the code in a signed-in ERP tab (Chat bot → Chatwoot panel);
3. it exchanges the code's secret, once, for a bearer token with its own CSRF token,
   kept in the tab's sessionStorage (30 minutes idle, 12 hours at most).

Every call re-checks the person's `chatbot.panel.use`, and their own Chatwoot token must
be able to see the conversation. What they send goes out under their name."""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.core.secrets import DecryptionFailed, decrypt, encrypt
from app.identity import service as identity
from app.identity.schemas import Actor
from app.modules.chatbot import (
    answer,
    chatwoot,
    common,
    copilot,
    handoff,
    memory,
    pipeline,
    spend,
    tools,
)
from app.modules.chatbot.models import (
    ChatbotAgentToken,
    ChatbotContact,
    ChatbotConversation,
    ChatbotMessage,
    ChatbotPanelLink,
    ChatbotPanelSession,
    ChatbotTurn,
)

CODE_LIFETIME = timedelta(minutes=10)
IDLE = timedelta(minutes=30)
ABSOLUTE = timedelta(hours=12)
LINKS_PER_MINUTE = 30  # across everyone: codes are cheap but shouldn't be farmed
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalise_code(value: str) -> str:
    raw = "".join(c for c in value.upper() if c in _ALPHABET)
    return f"{raw[:4]}-{raw[4:8]}" if len(raw) == 8 else ""


# ------------------------------------------------------------------ linking


@dataclass(frozen=True, slots=True)
class NewLink:
    nonce: str  # the panel keeps it to claim the session
    code: str  # shown in the panel, typed or checked in the ERP
    expires_at: datetime


def new_link(db: Session) -> NewLink:
    since = clock.now() - timedelta(minutes=1)
    recent = db.scalar(
        select(func.count())
        .select_from(ChatbotPanelLink)
        .where(ChatbotPanelLink.created_at >= since)
    )
    if int(recent or 0) >= LINKS_PER_MINUTE:
        raise Conflict("Too many codes just now. Wait a minute and try again.")
    nonce = secrets.token_urlsafe(32)
    code = ""
    for _ in range(5):
        raw = "".join(secrets.choice(_ALPHABET) for _ in range(8))
        code = f"{raw[:4]}-{raw[4:]}"
        if not db.scalars(select(ChatbotPanelLink.id).where(ChatbotPanelLink.code == code)).first():
            break
    expires = clock.now() + CODE_LIFETIME
    db.add(ChatbotPanelLink(nonce_hash=_hash(nonce), code=code, expires_at=expires))
    db.flush()
    return NewLink(nonce, code, expires)


def confirm(db: Session, actor: Actor, code: str) -> None:
    """The signed-in person says the code in their own Chatwoot panel is this one."""
    common.require(db, actor, common.PANEL)
    wanted = normalise_code(code)
    row = (
        db.scalars(
            select(ChatbotPanelLink).where(ChatbotPanelLink.code == wanted).with_for_update()
        ).first()
        if wanted
        else None
    )
    if row is None or row.expires_at <= clock.now() or row.confirmed_at is not None:
        raise ValidationFailed(
            field_errors={
                "code": "That code isn't waiting to be linked. Ask the panel for a new one."
            }
        )
    row.user_id, row.confirmed_at = actor.user_id, clock.now()
    db.flush()
    common.audit(db, actor, "panel.link", "chatbot_panel_link", row.id, code=row.code)


@dataclass(frozen=True, slots=True)
class NewSession:
    token: str
    csrf: str


def claim(db: Session, nonce: str, user_agent: str | None = None) -> NewSession | None:
    """The panel's half: None until its person has confirmed the code. Works once."""
    row = db.scalars(
        select(ChatbotPanelLink)
        .where(ChatbotPanelLink.nonce_hash == _hash(nonce or ""))
        .with_for_update()
    ).first()
    if row is None or row.expires_at <= clock.now() or row.claimed_at is not None:
        raise NotFound()
    if row.confirmed_at is None or row.user_id is None:
        return None
    row.claimed_at = clock.now()
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    db.add(
        ChatbotPanelSession(
            token_hash=_hash(token),
            user_id=row.user_id,
            csrf_token=csrf,
            user_agent=(user_agent or "")[:255] or None,
        )
    )
    db.flush()
    return NewSession(token, csrf)


def actor_for(db: Session, token: str, csrf: str | None, *, writing: bool) -> Actor:
    """The person behind a panel's bearer token, still allowed to use the panel. A write
    must carry the session's CSRF token too."""
    row = db.scalars(
        select(ChatbotPanelSession).where(ChatbotPanelSession.token_hash == _hash(token or ""))
    ).first()
    now = clock.now()
    if (
        row is None
        or row.revoked_at is not None
        or now - row.last_seen_at > IDLE
        or now - row.created_at > ABSOLUTE
    ):
        raise PermissionDenied("The panel's sign-in has ended. Link it again.")
    if writing and not (csrf and secrets.compare_digest(csrf, row.csrf_token)):
        raise PermissionDenied("Reload the panel and try again.")
    actor = identity.actor_for_user(db, row.user_id)
    if actor is None or not common.can(db, actor.user_id, common.PANEL):
        raise PermissionDenied("You can't use the panel any more.")
    row.last_seen_at = now
    return actor


@dataclass(frozen=True, slots=True)
class SessionRow:
    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    user_agent: str | None


def sessions(db: Session, actor: Actor) -> list[SessionRow]:
    common.require(db, actor, common.PANEL)
    now = clock.now()
    rows = db.scalars(
        select(ChatbotPanelSession)
        .where(
            ChatbotPanelSession.user_id == actor.user_id, ChatbotPanelSession.revoked_at.is_(None)
        )
        .order_by(ChatbotPanelSession.created_at.desc())
    )
    return [
        SessionRow(
            r.id,
            r.created_at,
            r.last_seen_at,
            min(r.created_at + ABSOLUTE, r.last_seen_at + IDLE),
            r.user_agent,
        )
        for r in rows
        if now - r.last_seen_at <= IDLE and now - r.created_at <= ABSOLUTE
    ]


def sign_out(db: Session, actor: Actor, session_id: uuid.UUID | None = None) -> int:
    """Sign out one of the person's own panels, or all of them."""
    common.require(db, actor, common.PANEL)
    query = update(ChatbotPanelSession).where(
        ChatbotPanelSession.user_id == actor.user_id, ChatbotPanelSession.revoked_at.is_(None)
    )
    if session_id is not None:
        query = query.where(ChatbotPanelSession.id == session_id)
    done = db.execute(query.values(revoked_at=clock.now())).rowcount  # type: ignore[attr-defined]
    common.audit(
        db, actor, "panel.sign_out", "chatbot_panel_session", session_id or "all", count=done
    )
    return int(done or 0)


def sign_out_token(db: Session, token: str) -> None:
    row = db.scalars(
        select(ChatbotPanelSession).where(ChatbotPanelSession.token_hash == _hash(token or ""))
    ).first()
    if row is not None and row.revoked_at is None:
        row.revoked_at = clock.now()


# ------------------------------------------------------------------ the person's Chatwoot token


def agent_token(db: Session, actor: Actor) -> ChatbotAgentToken | None:
    return db.scalars(
        select(ChatbotAgentToken).where(ChatbotAgentToken.user_id == actor.user_id)
    ).first()


def save_token(db: Session, actor: Actor, token: str) -> ChatbotAgentToken:
    """Check the token with Chatwoot (who is it?), then keep it encrypted."""
    common.require(db, actor, common.PANEL)
    return keep_token(db, actor, token)


def keep_token(db: Session, actor: Actor, token: str) -> ChatbotAgentToken:
    """`save_token` without the panel's permission: the caller has checked its own
    (replying in Customer conversations, ADR 0042)."""
    token = token.strip()
    if len(token) < 8 or len(token) > 500 or any(c.isspace() for c in token):
        raise ValidationFailed(
            field_errors={"token": "Paste the whole access token from Chatwoot."}
        )
    row = common.settings(db)
    if not (row.chatwoot_url and row.chatwoot_account_id):
        raise Conflict("Chatwoot isn't connected yet. A Bot Manager connects it in Settings.")
    try:
        with chatwoot.Client(row.chatwoot_url, row.chatwoot_account_id, token) as client:
            profile = client.get_profile()
    except chatwoot.ChatwootError as exc:
        raise ValidationFailed(
            field_errors={"token": "Chatwoot didn't accept that token. Copy it again."}
        ) from exc
    found = agent_token(db, actor) or ChatbotAgentToken(user_id=actor.user_id)
    found.token_encrypted, found.token_hint = encrypt(token), token[-4:]
    found.chatwoot_user_id = profile.get("id") if isinstance(profile.get("id"), int) else None
    found.chatwoot_name = str(profile.get("name") or "")[:255] or None
    db.add(found)
    db.flush()
    common.audit(
        db,
        actor,
        "panel.token",
        "chatbot_agent_token",
        found.id,
        chatwoot_user=found.chatwoot_user_id,
    )
    return found


def remove_token(db: Session, actor: Actor) -> None:
    common.require(db, actor, common.PANEL)
    found = agent_token(db, actor)
    if found is not None:
        common.audit(db, actor, "panel.token_removed", "chatbot_agent_token", found.id)
        db.delete(found)
        db.flush()


def agent_client(db: Session, actor: Actor) -> chatwoot.Client:
    """Chatwoot as this person, with their own token."""
    found = agent_token(db, actor)
    row = common.settings(db)
    if found is None:
        raise Conflict("Save your Chatwoot access token on Chat bot → Chatwoot panel first.")
    if not (row.chatwoot_url and row.chatwoot_account_id):
        raise Conflict("Chatwoot isn't connected.")
    try:
        token = decrypt(found.token_encrypted)
    except DecryptionFailed as exc:
        raise Conflict("Your Chatwoot token can't be read. Save it again.") from exc
    return chatwoot.Client(row.chatwoot_url, row.chatwoot_account_id, token)


# ------------------------------------------------------------------ a conversation


@dataclass
class View:
    conversation_id: int
    chatwoot_status: str | None
    state: ChatbotConversation | None
    branch: str
    latest: ChatbotTurn | None
    transcript: list[ChatbotMessage]
    contact: ChatbotContact | None
    contact_name: str
    user: str
    red_flag: bool
    label: str
    spend_cap_reached: bool
    switch: str


def view(db: Session, actor: Actor, conversation_id: int, contact_name: str = "") -> View:
    """What the panel shows for a conversation, after checking with the person's own
    Chatwoot token that they may see it."""
    with agent_client(db, actor) as client:
        try:
            conversation = client.get_conversation(conversation_id)
        except chatwoot.ChatwootError as exc:
            raise PermissionDenied("Chatwoot says you can't see this conversation.") from exc
    state = db.scalars(
        select(ChatbotConversation).where(ChatbotConversation.conversation_id == conversation_id)
    ).first()
    latest = db.scalars(
        select(ChatbotTurn)
        .where(ChatbotTurn.conversation_id == conversation_id, ChatbotTurn.dry_run.is_(False))
        .order_by(ChatbotTurn.created_at.desc())
        .limit(1)
    ).first()
    transcript = list(
        db.scalars(
            select(ChatbotMessage)
            .where(ChatbotMessage.conversation_id == conversation_id)
            .order_by(
                ChatbotMessage.created_at.desc(),
                ChatbotMessage.chatwoot_message_id.desc().nulls_first(),
            )
            .limit(12)
        )
    )[::-1]
    person = (
        db.scalars(
            select(ChatbotContact).where(ChatbotContact.contact_id == state.contact_id)
        ).first()
        if state and state.contact_id
        else None
    )
    category = (state.handoff_category if state else None) or ""
    place = pipeline.where(db, state.branch_id if state else None)
    shared = bool(state and pipeline.choices(db, state.inbox_id))  # ADR 0039
    return View(
        conversation_id=conversation_id,
        chatwoot_status=str(conversation.get("status") or "") or None,
        state=state,
        branch=place.branch or ("Branch not chosen yet" if shared else ""),
        latest=latest,
        transcript=transcript,
        contact=person,
        contact_name=(person.name if person and person.name else contact_name)[:255],
        user=actor.full_name or actor.email,
        red_flag=category in handoff.RED_FLAGS,
        label=handoff.LABELS.get(category, category),
        spend_cap_reached=spend.cap_reached(db),
        switch=common.settings(db).switch,
    )


def note_status(state: ChatbotConversation, status: str, reason: str) -> None:
    """A person set the chat's status: `open` means they took it over from the bot."""
    if state.last_status == "resolved" and status != "resolved":
        state.summarized_at = None  # reopened: summarise again when it closes
    taken = status == "open" and state.last_status != "open"
    state.last_status = status
    if taken:
        state.bot_state, state.handoff_category = "handed_off", "human_request"
        state.handoff_reason, state.handoff_at = reason, clock.now()


def set_status(db: Session, actor: Actor, conversation_id: int, status: str) -> None:
    """Take over (open) or return to the bot (pending), as the person."""
    if status not in ("open", "pending"):
        raise ValidationFailed(field_errors={"status": "Choose take over or return to the bot."})
    with agent_client(db, actor) as client:
        try:
            client.toggle_status(conversation_id, status)
        except chatwoot.ChatwootError as exc:
            raise Conflict(exc.message) from exc
    note_status(pipeline.state_of(db, conversation_id), status, "Taken over in the panel")
    common.audit(db, actor, "panel.status", "chatbot_conversation", conversation_id, status=status)


def send(db: Session, actor: Actor, conversation_id: int, content: str, *, private: bool) -> None:
    text = content.strip()
    if not text:
        raise ValidationFailed(field_errors={"content": "Write the message."})
    if len(text) > 4000:
        raise ValidationFailed(field_errors={"content": "Keep it under 4,000 characters."})
    with agent_client(db, actor) as client:
        try:
            sent = client.send_message(conversation_id, text, private=private)
        except chatwoot.ChatwootError as exc:
            raise Conflict(exc.message) from exc
    message_id = (
        sent.get("id") if isinstance(sent, dict) and isinstance(sent.get("id"), int) else None
    )
    pipeline.keep_message(db, conversation_id, message_id, "outgoing", "user", private, text)
    common.audit(
        db,
        actor,
        "panel.send",
        "chatbot_conversation",
        conversation_id,
        private=private,
        length=len(text),
    )


def draft(db: Session, actor: Actor, conversation_id: int) -> str:
    """A suggested reply to the customer's latest message, from the knowledge and tools.
    Orders are never sent from a draft."""
    state = pipeline.state_of(db, conversation_id)
    past = pipeline.history(db, conversation_id, None)
    question = next((h["content"] for h in reversed(past) if h["role"] == "user"), "")
    if not question:
        raise Conflict("There's no customer message to answer yet.")
    person = (
        db.scalars(
            select(ChatbotContact).where(ChatbotContact.contact_id == state.contact_id)
        ).first()
        if state.contact_id
        else None
    )
    place = pipeline.where(db, state.branch_id, state.inbox_id)
    options = pipeline.choices(db, state.inbox_id)  # ADR 0039: a shared inbox
    ctx = tools.ToolContext(
        db,
        state.branch_id,
        person.phone if person else None,
        conversation_id,
        dry_run=True,
        choices=options,
    )
    text = copilot.draft(
        db,
        question,
        past[:-1],
        memory.profile(person),
        ctx,
        restaurant=place.restaurant,
        branch=place.branch,
        branches=answer.branches_section(options, place.branch),
    )
    common.audit(
        db, actor, "panel.draft", "chatbot_conversation", conversation_id, drafted=bool(text)
    )
    return text


def translate(db: Session, actor: Actor, conversation_id: int, text: str, target: str) -> str:
    if target not in copilot.LANGUAGES:
        raise ValidationFailed(field_errors={"target": "Choose English, Pidgin or Yoruba."})
    if not text.strip():
        raise ValidationFailed(field_errors={"text": "There's nothing to translate."})
    out = copilot.translate(db, text, target, conversation_id)
    common.audit(
        db, actor, "panel.translate", "chatbot_conversation", conversation_id, target=target
    )
    return out


def save_memory(db: Session, actor: Actor, conversation_id: int, fields: dict[str, Any]) -> None:
    state = pipeline.state_of(db, conversation_id)
    if not state.contact_id:
        raise Conflict("This conversation has no customer the bot knows yet.")
    person = memory.contact(db, state.contact_id)
    assert person is not None  # noqa: S101  (made when missing)
    language = str(fields.get("preferred_language") or "")
    if language not in ("", *copilot.LANGUAGES):
        raise ValidationFailed(field_errors={"preferred_language": "Choose a language."})
    person.name = " ".join(str(fields.get("name") or "").split())[:255]
    person.preferred_language = language
    person.preferences = str(fields.get("preferences") or "").strip()[:1000]
    person.notes = str(fields.get("notes") or "").strip()[:1000]
    db.flush()
    common.audit(
        db,
        actor,
        "panel.memory",
        "chatbot_contact",
        person.id,
        fields=["name", "language", "preferences", "notes"],
    )
