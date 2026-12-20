"""The bot's pipeline (ADR 0038), ported from bott: what the webhook keeps from each
Chatwoot event, and the worker's reply to a customer's message (answer, or hand off to
people). The rules live in `decide`, which the Playground runs too."""

import hashlib
import hmac
import logging
import time as timer
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import Conflict
from app.core.secrets import DecryptionFailed, decrypt
from app.modules.assistant import service as assistant
from app.modules.chatbot import answer, chatwoot, common, copilot, handoff, memory, spend, tools
from app.modules.chatbot.models import (
    ChatbotConversation,
    ChatbotInbox,
    ChatbotInboxBranch,
    ChatbotMessage,
    ChatbotTurn,
    ChatbotWebhookEvent,
)
from app.modules.finance import service as finance
from app.modules.pos import service as pos

log = logging.getLogger(__name__)
MAX_SKEW_SECONDS = 300
HANDOFF_RACE_GUARD = timedelta(seconds=20)
STATUS_EVENTS = (
    "conversation_status_changed",
    "conversation_updated",
    "conversation_resolved",
    "conversation_opened",
)
RATE_WINDOW = timedelta(minutes=1)
RATE_LIMIT = 12  # incoming messages a minute per conversation (confirm)
SPEND_CAP_REASON = "The daily AI spend cap is reached (handoff-only)"


# ------------------------------------------------------------------ the signature


def signature(secret: str, timestamp: str, body: bytes) -> str:
    mac = hmac.new(secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256)
    return "sha256=" + mac.hexdigest()


def verify(db: Session, timestamp: str | None, body: bytes, sent: str | None) -> str:  # noqa: PLR0911
    """'ok', or why the webhook is refused (safe to log): an HMAC-SHA256 of
    "{timestamp}.{raw body}" with the agent bot's secret, within five minutes."""
    row = common.settings(db)
    if not row.webhook_secret_encrypted:
        return "secret_not_configured"
    try:
        secret = decrypt(row.webhook_secret_encrypted)
    except DecryptionFailed:
        return "secret_unreadable"
    if not timestamp or not sent:
        return "missing_headers"
    if not timestamp.strip().isdigit():
        return "bad_timestamp"
    if abs(clock.now().timestamp() - int(timestamp.strip())) > MAX_SKEW_SECONDS:
        return "stale_timestamp"
    expected = signature(secret, timestamp.strip(), body)
    if not hmac.compare_digest(expected.encode(), sent.strip().lower().encode()):
        return "signature_mismatch"
    return "ok"


def bot_client(db: Session) -> chatwoot.Client:
    row = common.settings(db)
    if not (row.chatwoot_url and row.chatwoot_account_id and row.bot_token_encrypted):
        raise Conflict("Chatwoot isn't connected.")
    try:
        token = decrypt(row.bot_token_encrypted)
    except DecryptionFailed as exc:
        raise Conflict("The bot token can't be read. Save it again.") from exc
    return chatwoot.Client(row.chatwoot_url, row.chatwoot_account_id, token)


# ------------------------------------------------------------------ the payload


@dataclass(frozen=True, slots=True)
class Incoming:
    conversation_id: int
    message_id: int | None
    content: str
    contact_id: int | None
    contact_name: str
    contact_phone: str
    status: str | None
    inbox_id: int | None


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def conversation_id_of(payload: dict[str, Any]) -> int | None:
    conv = payload.get("conversation")
    if isinstance(conv, dict):  # API paths use the display id
        return _int(conv.get("display_id")) or _int(conv.get("id"))
    return _int(payload.get("display_id")) or _int(payload.get("id"))


def _sender(payload: dict[str, Any]) -> dict[str, Any]:
    meta = _dict(_dict(payload.get("conversation")).get("meta"))
    for candidate in (payload.get("sender"), payload.get("contact"), meta.get("sender")):
        if isinstance(candidate, dict) and candidate:
            return candidate
    return {}


def sender_type(payload: dict[str, Any]) -> str:
    kind = str(_dict(payload.get("sender")).get("type") or payload.get("sender_type") or "")
    kind = kind.lower().replace(" ", "")
    return {"agentbot": "agent_bot", "agent_bot": "agent_bot"}.get(kind, kind)


def direction(payload: dict[str, Any]) -> str:
    kind = payload.get("message_type")
    if kind in ("incoming", 0, "0"):
        return "incoming"
    if kind in ("outgoing", 1, "1", "template", 3, "3"):
        return "outgoing"
    return str(kind or "")[:10]


def should_answer(payload: dict[str, Any]) -> tuple[bool, str]:  # noqa: PLR0911
    if payload.get("event") != "message_created":
        return False, "not_message_created"
    if direction(payload) != "incoming":
        return False, "not_incoming"
    if payload.get("private") is True:
        return False, "private_note"
    if sender_type(payload) != "contact":
        return False, "sender_not_contact"
    if not str(payload.get("content") or "").strip() and not attachments_of(payload):
        return False, "empty_content"
    if conversation_id_of(payload) is None:
        return False, "no_conversation_id"
    return True, "ok"


def attachments_of(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """What Chatwoot says is attached: the kind, the address to fetch it and its size."""
    out = []
    for item in payload.get("attachments") or []:
        if isinstance(item, dict) and isinstance(item.get("data_url"), str):
            out.append(
                {
                    "file_type": str(item.get("file_type") or "")[:20],
                    "data_url": item["data_url"][:1000],
                    "file_size": _int(item.get("file_size")),
                }
            )
    return out[:5]


def content_of(payload: dict[str, Any]) -> str:
    """The text, or a note for the model when the customer only sent a file."""
    text = str(payload.get("content") or "").strip()
    if not text and attachments_of(payload):
        kinds = sorted({a["file_type"] or "file" for a in attachments_of(payload)})
        text = f"(The customer sent {', '.join(kinds)} without text.)"
    return text[:4000]


def parse(payload: dict[str, Any]) -> Incoming:
    sender = _sender(payload)
    conv = _dict(payload.get("conversation"))
    status = conv.get("status")
    return Incoming(
        conversation_id=conversation_id_of(payload) or 0,
        message_id=_int(payload.get("id")),
        content=content_of(payload),
        contact_id=_int(sender.get("id")),
        contact_name=str(sender.get("name") or "")[:255],
        contact_phone=str(sender.get("phone_number") or "")[:32],
        status=status if isinstance(status, str) else None,
        inbox_id=_int(conv.get("inbox_id")) or _int(_dict(payload.get("inbox")).get("id")),
    )


# ------------------------------------------------------------------ storage


def keep_message(  # noqa: PLR0917  (a transcript row's fields)
    db: Session,
    conversation_id: int,
    message_id: int | None,
    way: str,
    kind: str,
    private: bool,
    content: str,
    attachments: list[dict[str, Any]] | None = None,
) -> bool:
    """Into the transcript. False when this Chatwoot message was kept already."""
    if (
        message_id is not None
        and db.scalars(
            select(ChatbotMessage.id).where(ChatbotMessage.chatwoot_message_id == message_id)
        ).first()
    ):
        return False
    db.add(
        ChatbotMessage(
            conversation_id=conversation_id,
            chatwoot_message_id=message_id,
            direction=way,
            sender_type=kind[:12],
            private=private,
            content=content[:4000],
            attachments=attachments or [],
        )
    )
    db.flush()
    return True


def state_of(
    db: Session, conversation_id: int, contact_id: int | None = None, inbox_id: int | None = None
) -> ChatbotConversation:
    row = db.scalars(
        select(ChatbotConversation).where(ChatbotConversation.conversation_id == conversation_id)
    ).first()
    if row is None:
        row = ChatbotConversation(conversation_id=conversation_id, bot_state="active", bot_turns=0)
        db.add(row)
    if contact_id and not row.contact_id:
        row.contact_id = contact_id
    if inbox_id and row.inbox_id != inbox_id:
        row.inbox_id = inbox_id
        served = [b.branch_id for b in inbox_branches(db, inbox_id)]
        # One branch: that one. Several: the customer chooses (ADR 0039).
        row.branch_id = served[0] if len(served) == 1 else None
    db.flush()
    return row


def history(db: Session, conversation_id: int, skip_message: int | None) -> list[dict[str, str]]:
    query = select(ChatbotMessage).where(
        ChatbotMessage.conversation_id == conversation_id, ChatbotMessage.private.is_(False)
    )
    if skip_message is not None:
        query = query.where(
            (ChatbotMessage.chatwoot_message_id.is_(None))
            | (ChatbotMessage.chatwoot_message_id != skip_message)
        )
    rows = list(
        db.scalars(
            query.order_by(
                ChatbotMessage.created_at.desc(),
                ChatbotMessage.chatwoot_message_id.desc().nulls_first(),
            ).limit(answer.HISTORY)
        )
    )
    return [
        {"role": "user" if r.direction == "incoming" else "assistant", "content": r.content}
        for r in reversed(rows)
        if r.content
    ]


def _status(state: ChatbotConversation, status: str | None) -> None:
    if not status:
        return
    if state.last_status == "resolved" and status != "resolved":
        state.summarized_at = None  # reopened: summarise again when it closes
    state.last_status = status[:10]


def _too_fast(db: Session, conversation_id: int) -> bool:
    since = clock.now() - RATE_WINDOW
    count = db.scalar(
        select(func.count())
        .select_from(ChatbotMessage)
        .where(
            ChatbotMessage.conversation_id == conversation_id,
            ChatbotMessage.direction == "incoming",
            ChatbotMessage.created_at >= since,
        )
    )
    return int(count or 0) > RATE_LIMIT


def reject(db: Session, reason: str) -> None:
    db.add(ChatbotWebhookEvent(event="", outcome="rejected", reason=reason[:64]))


def ingest(db: Session, payload: dict[str, Any]) -> tuple[str, int | None]:
    """The webhook's part: keep the message and the conversation's status, and say what
    the worker should do: process, summarise, or nothing."""
    event = str(payload.get("event") or "")[:64]
    conv_id = conversation_id_of(payload)
    action, reason = "ignored", "unhandled_event"
    if event == "message_created" and conv_id:
        kind = sender_type(payload)
        new = keep_message(
            db,
            conv_id,
            _int(payload.get("id")),
            direction(payload),
            kind,
            payload.get("private") is True,
            content_of(payload),
            attachments_of(payload),
        )
        conv = _dict(payload.get("conversation"))
        state = state_of(
            db,
            conv_id,
            _int(_sender(payload).get("id")) if kind == "contact" else None,
            _int(conv.get("inbox_id")),
        )
        status = conv.get("status")
        _status(state, status if isinstance(status, str) else None)
        state.last_message_at = clock.now()
        ok, reason = should_answer(payload)
        if not new:
            action, reason = "duplicate", "already_seen"
        elif ok and _too_fast(db, conv_id):
            action, reason = "ignored", "rate_limited"
        elif ok:
            action = "process"
        if state.last_status == "resolved" and state.summarized_at is None and action != "process":
            action = "summarize"
    elif event in STATUS_EVENTS and conv_id:
        state = state_of(db, conv_id)
        status = payload.get("status")
        _status(state, status if isinstance(status, str) else None)
        action, reason = (
            ("summarize", "resolved") if status == "resolved" else ("ignored", "status")
        )
    outcome = "accepted" if action in ("process", "summarize") else action
    db.add(
        ChatbotWebhookEvent(event=event, conversation_id=conv_id, outcome=outcome, reason=reason)
    )
    db.flush()
    return action, conv_id


# ------------------------------------------------------------------ deciding (shared)


@dataclass(frozen=True, slots=True)
class Where:
    """Who the bot speaks for in this chat."""

    restaurant: str
    branch_id: Any  # uuid.UUID | None
    branch: str
    transfer: str | None = None  # the account customers pay into, as they'd read it


def inbox_branches(db: Session, inbox_id: int | None) -> list[ChatbotInboxBranch]:
    """The branches a Chatwoot inbox answers for, in the order the bot lists them."""
    if not inbox_id:
        return []
    return list(
        db.scalars(
            select(ChatbotInboxBranch)
            .join(ChatbotInbox, ChatbotInbox.id == ChatbotInboxBranch.chatbot_inbox_id)
            .where(ChatbotInbox.inbox_id == inbox_id)
            .order_by(ChatbotInboxBranch.position)
        )
    )


def choices(db: Session, inbox_id: int | None) -> list[tools.Choice]:
    """The branches the customer chooses from (ADR 0039): only for an inbox that serves
    several; one branch needs no choosing."""
    rows = inbox_branches(db, inbox_id)
    if len(rows) < 2:
        return []
    names = {b.id: b.name for b in pos.restaurant_branches(db)}
    out = []
    for r in rows:
        if r.branch_id not in names:
            continue
        account = (
            finance.transfer_account(db, r.transfer_account_id) if r.transfer_account_id else None
        )
        out.append(
            tools.Choice(r.branch_id, names[r.branch_id], account.label if account else None)
        )
    return out


def team_for(db: Session, inbox_id: int | None, branch_id: Any) -> int | None:
    """The Chatwoot team a handoff goes to: the chat's branch's, in its inbox."""
    if not branch_id:
        return None
    return next((r.team_id for r in inbox_branches(db, inbox_id) if r.branch_id == branch_id), None)


def where(db: Session, branch_id: Any, inbox_id: int | None = None) -> Where:
    """The branch, and its transfer account in the chat's inbox (or, without an inbox,
    the first of the branch's inbox rows that has an account)."""
    found = pos.restaurant_branch(db, branch_id) if branch_id else None
    links = (
        list(
            db.execute(
                select(ChatbotInboxBranch, ChatbotInbox.inbox_id)
                .join(ChatbotInbox, ChatbotInbox.id == ChatbotInboxBranch.chatbot_inbox_id)
                .where(ChatbotInboxBranch.branch_id == branch_id)
                .order_by(ChatbotInbox.inbox_id, ChatbotInboxBranch.position)
            ).all()
        )
        if branch_id
        else []
    )
    link = next((x for x, n in links if n == inbox_id), None) if inbox_id else None
    link = link or next((x for x, _ in links if x.transfer_account_id), None)
    account = (
        finance.transfer_account(db, link.transfer_account_id)
        if link and link.transfer_account_id
        else None
    )
    return Where(
        finance.organisation_name(db) or "the restaurant",
        branch_id,
        found.name if found else "",
        account.label if account else None,
    )


def decide(  # noqa: PLR0911, PLR0917  (each rule hands off on its own)
    db: Session,
    question: str,
    past: list[dict[str, str]],
    profile: dict[str, Any],
    ctx: tools.ToolContext,
    place: Where,
    *,
    turns: int,
    purpose: str = "answer",
    last_branch: str = "",
) -> tuple[handoff.Decision | None, answer.Answer | None]:
    """Every handoff rule and, when none fires first, the model. (decision, answer). In an
    inbox that serves several branches, the model may run before a branch is chosen."""
    row = common.settings(db)
    if (place.branch_id is None or not place.branch) and not ctx.choices:
        return handoff.Decision("This chat's inbox isn't linked to a branch", "no_branch"), None
    if spend.cap_reached(db):
        return handoff.Decision(SPEND_CAP_REASON, "spend_cap"), None
    early = handoff.before_answer(
        question, turns, row.max_turns, row.handoff_keywords or {}, row.human_phrases or []
    )
    if early is not None:
        return early, None
    try:
        reply = answer.generate(
            db,
            question,
            past,
            profile,
            ctx,
            restaurant=place.restaurant,
            branch=place.branch,
            transfer=place.transfer,
            purpose=purpose,
            branches=answer.branches_section(ctx.choices, place.branch, last_branch),
        )
    except spend.CapReached:
        return handoff.Decision(SPEND_CAP_REASON, "spend_cap"), None
    except (Conflict, assistant.ProviderError):
        return handoff.Decision("The AI provider couldn't be used", "error"), None
    if ctx.change_after_order:
        return handoff.Decision("Wants to change branch after ordering", "branch_change"), reply
    late = handoff.after_answer(
        reply.confidence,
        reply.needs_human,
        reply.unverified_amounts,
        float(row.confidence),
        reply.reason,
    )
    return late, reply


def greet(db: Session, reply: str, turns: int, past: list[dict[str, str]]) -> str:
    """The greeting goes before the bot's first reply in a chat."""
    greeting = common.settings(db).greeting.strip()
    if greeting and turns == 0 and not any(h["role"] == "assistant" for h in past):
        return f"{greeting}\n\n{reply}"
    return reply


def record(turn: ChatbotTurn, reply: answer.Answer) -> None:
    turn.confidence = round(reply.confidence, 2)  # type: ignore[assignment]
    turn.passages = [
        {"source": h.filename, "heading": h.heading, "score": h.score} for h in reply.passages
    ]
    turn.tool_calls = [
        {"name": c["name"], "args": c["args"], "output": c["output"], "ok": c["ok"]}
        for c in reply.tool_calls
    ]
    turn.cost_usd, turn.model = reply.cost_usd, reply.model[:80]


def prepare_handoff(  # noqa: PLR0917
    db: Session,
    decision: handoff.Decision,
    reply: answer.Answer | None,
    past: list[dict[str, str]],
    question: str,
    profile: dict[str, Any],
    ctx: tools.ToolContext,
    place: Where,
    *,
    name: str,
    turns: int,
) -> tuple[list[str], str | None]:
    """The copilot's part of a handoff: (three summary lines, suggested reply or None)."""
    lines, suggestion = None, None
    if decision.category not in ("spend_cap", "error", "bot_off", "no_branch"):
        try:
            lines = copilot.handoff_summary(db, past, question, ctx.conversation_id)
            if (
                reply is not None
                and reply.answered_from_knowledge
                and reply.reply
                and not reply.unverified_amounts
            ):
                suggestion = reply.reply  # already grounded: no second call
            else:
                suggestion = copilot.draft(
                    db,
                    question,
                    past,
                    profile,
                    tools.ToolContext(
                        db,
                        ctx.branch_id,
                        ctx.contact_phone,
                        ctx.conversation_id,
                        dry_run=True,
                        choices=ctx.choices,
                    ),
                    restaurant=place.restaurant,
                    branch=place.branch,
                    branches=answer.branches_section(ctx.choices, place.branch),
                )
        except (spend.CapReached, Conflict, assistant.ProviderError):
            pass
    return lines or handoff.fallback_summary(name, past, question, turns), suggestion or None


def hand_off(  # noqa: PLR0917
    client: chatwoot.Client,
    state: ChatbotConversation,
    question: str,
    decision: handoff.Decision,
    lines: list[str],
    suggestion: str | None,
    holding: str | None,
    *,
    branch: str = "",
    team: int | None = None,
) -> None:
    """Tell the customer, set the chat open, give it to the branch's team (ADR 0039), then
    post the private notes. `branch` names the branch in the note."""
    conv_id = state.conversation_id
    if holding:
        client.send_message(conv_id, holding)
    client.toggle_status(conv_id, "open")
    note = handoff.summary_note(lines, question, decision, branch)
    if team:
        try:
            client.assign_team(conv_id, team)
        except chatwoot.ChatwootError as exc:  # some versions don't let a bot assign teams
            note += f"\nCouldn't assign the team: {exc.message[:200]}"
    client.send_message(conv_id, note, private=True)
    if suggestion:
        client.send_message(conv_id, handoff.suggestion_note(suggestion), private=True)
    state.bot_state = "handed_off"
    state.handoff_reason = decision.reason[:300]
    state.handoff_category = decision.category
    state.handoff_at = clock.now()
    state.last_status = "open"


# ------------------------------------------------------------------ the worker's part


def process(db: Session, payload: dict[str, Any]) -> None:  # noqa: PLR0915
    """Answer one customer message, or hand the chat to people."""
    msg = parse(payload)
    started = timer.perf_counter()
    row = common.settings(db)
    if row.switch == "paused":
        return
    state = state_of(db, msg.conversation_id, msg.contact_id, msg.inbox_id)
    with bot_client(db) as client:
        status = msg.status
        if not status:
            try:
                status = str(client.get_conversation(msg.conversation_id).get("status") or "")
            except chatwoot.ChatwootError:
                status = None
        _status(state, status)
        if status != "pending":
            return  # a person owns this chat: stay silent
        if state.bot_state == "handed_off":
            if state.handoff_at and clock.now() - state.handoff_at < HANDOFF_RACE_GUARD:
                return
            # People set it back to pending: the bot starts again with a fresh count.
            state.bot_state, state.bot_turns = "active", 0
            state.handoff_reason = state.handoff_category = None
        person = memory.contact(db, msg.contact_id, msg.contact_name, msg.contact_phone)
        profile = memory.profile(person)
        past = history(db, msg.conversation_id, msg.message_id)
        turn = ChatbotTurn(
            conversation_id=msg.conversation_id,
            branch_id=state.branch_id,
            message_id=msg.message_id,
            question=msg.content,
        )
        db.add(turn)
        db.flush()
        if row.switch == "off":
            client.toggle_status(msg.conversation_id, "open")
            state.bot_state, state.handoff_category = "handed_off", "bot_off"
            state.handoff_reason, state.handoff_at = "The bot is switched off", clock.now()
            turn.handoff, turn.handoff_category = True, "bot_off"
            turn.handoff_reason = "The bot is switched off"
            return
        phone = person.phone if person and person.phone else msg.contact_phone
        options = choices(db, state.inbox_id)
        ctx = tools.ToolContext(
            db,
            state.branch_id,
            phone,
            msg.conversation_id,
            contact_name=msg.contact_name,
            choices=options,
            orders_placed=state.orders_placed,
        )
        place = where(db, state.branch_id, state.inbox_id)
        last = person.last_branch_id if person else None
        decision, reply = decide(
            db,
            msg.content,
            past,
            profile,
            ctx,
            place,
            turns=state.bot_turns,
            last_branch=next((c.name for c in options if c.branch_id == last), ""),
        )
        if ctx.chosen is not None:  # the customer chose (or changed) the branch
            state.branch_id = turn.branch_id = ctx.chosen
            if person is not None:
                person.last_branch_id = ctx.chosen
            place = where(db, state.branch_id, state.inbox_id)
        if reply is not None:
            record(turn, reply)
        if decision is None and reply is not None:
            text = greet(db, reply.reply, state.bot_turns, past)
            sent = client.send_message(msg.conversation_id, text)
            keep_message(
                db,
                msg.conversation_id,
                _int(_dict(sent).get("id")),
                "outgoing",
                "agent_bot",
                False,
                text,
            )
            state.bot_turns += 1
            if person is not None and reply.language and not person.preferred_language:
                person.preferred_language = reply.language
            turn.reply = text
            turn.latency_ms = int((timer.perf_counter() - started) * 1000)
            return
        assert decision is not None  # noqa: S101  (no reply means a decision)
        lines, suggestion = prepare_handoff(
            db,
            decision,
            reply,
            past,
            msg.content,
            profile,
            ctx,
            place,
            name=msg.contact_name,
            turns=state.bot_turns,
        )
        hand_off(
            client,
            state,
            msg.content,
            decision,
            lines,
            suggestion,
            row.holding_message,
            branch=place.branch or ("Branch not chosen yet" if options else ""),
            team=team_for(db, state.inbox_id, state.branch_id),
        )
        turn.handoff, turn.handoff_category = True, decision.category
        turn.handoff_reason = decision.reason[:300]
        turn.unanswered = decision.category in handoff.UNANSWERED
        turn.reply = suggestion or ""
        turn.latency_ms = int((timer.perf_counter() - started) * 1000)


def failed(db: Session, conversation_id: int | None) -> None:
    db.add(
        ChatbotWebhookEvent(
            event="message_created",
            conversation_id=conversation_id,
            outcome="error",
            reason="processing_failed",
        )
    )
