"""The Playground (ADR 0038), ported from bott: ask the bot a question for a branch, or
simulate a handoff from a short made-up conversation. It runs the live code (the same
rules, price check and cap), with real AI calls, and never calls Chatwoot."""

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.core.errors import ValidationFailed
from app.identity.schemas import Actor
from app.modules.chatbot import answer, common, handoff, pipeline, tools
from app.modules.chatbot.models import ChatbotTurn
from app.modules.pos import service as pos

MAX_MESSAGES = 20
MAX_CHARS = 8000
_PREFIX = re.compile(r"^\s*(customer|cust|c|user|bot|b|agent|restaurant)\s*[:>\-]\s*(.*)$", re.I)
_ROLES = {
    "customer": "user",
    "cust": "user",
    "c": "user",
    "user": "user",
    "bot": "assistant",
    "b": "assistant",
    "agent": "assistant",
    "restaurant": "assistant",
}


def parse_transcript(text: str) -> list[dict[str, str]]:
    """One message per line, starting Customer: or Bot: (C: and B: work). A line with no
    prefix continues the one before. The last message must be the customer's."""
    if len(text) > MAX_CHARS:
        raise ValidationFailed(
            field_errors={"transcript": f"Keep it under {MAX_CHARS:,} characters."}
        )
    messages: list[dict[str, str]] = []
    for line in text.splitlines():
        m = _PREFIX.match(line)
        if m:
            messages.append({"role": _ROLES[m.group(1).lower()], "content": m.group(2).strip()})
        elif line.strip():
            if messages:
                messages[-1]["content"] = (messages[-1]["content"] + "\n" + line.strip()).strip()
            else:
                messages.append({"role": "user", "content": line.strip()})
    messages = [m for m in messages if m["content"]]
    if not messages:
        raise ValidationFailed(field_errors={"transcript": "Write at least one customer message."})
    if len(messages) > MAX_MESSAGES:
        raise ValidationFailed(field_errors={"transcript": f"Use {MAX_MESSAGES} messages at most."})
    if messages[-1]["role"] != "user":
        raise ValidationFailed(
            field_errors={
                "transcript": "End with a customer's message: it's what the bot reacts to."
            }
        )
    return messages


@dataclass
class Result:
    question: str
    decision: handoff.Decision | None
    reply: answer.Answer | None
    forced: bool = False
    sent: str = ""  # what the customer would get when the bot answers
    holding: str = ""
    lines: list[str] = field(default_factory=list)
    suggestion: str | None = None
    notes: list[str] = field(default_factory=list)
    order: dict[str, Any] | None = None  # what place_order would have sent
    branch: str = ""  # ADR 0039: in a shared inbox, the branch chosen (or not yet)

    @property
    def handed_off(self) -> bool:
        return self.decision is not None

    @property
    def every_amount_checked(self) -> bool:
        return (
            self.reply is not None
            and not self.reply.unverified_amounts
            and bool(answer.amounts(self.reply.reply))
        )


def _shared_inbox(db: Session, value: str) -> tuple[int, list[tools.Choice]] | None:
    """ADR 0039: "inbox:12" runs as a chat in inbox 12 before the customer chose a branch."""
    if not value.startswith("inbox:") or not value[6:].isdigit():
        return None
    options = pipeline.choices(db, int(value[6:]))
    if not options:
        raise ValidationFailed(field_errors={"branch_id": "That inbox serves one branch."})
    return int(value[6:]), options


def _branch(db: Session, value: str) -> uuid.UUID:
    branch_id: uuid.UUID | None
    try:
        branch_id = uuid.UUID(value)
    except ValueError:
        branch_id = None
    if branch_id is None or pos.restaurant_branch(db, branch_id) is None:
        raise ValidationFailed(field_errors={"branch_id": "Choose a restaurant branch."})
    return branch_id


def run(
    db: Session,
    actor: Actor,
    branch: str,
    transcript: str,
    *,
    name: str = "",
    phone: str = "",
    force_handoff: bool = False,
    receipt_sent: bool = False,
) -> Result:
    common.require(db, actor, common.PLAYGROUND)
    shared = _shared_inbox(db, branch)
    branch_id = None if shared else _branch(db, branch)
    messages = parse_transcript(transcript)
    past, question = messages[:-1], messages[-1]["content"]
    turns = sum(1 for m in past if m["role"] == "assistant")
    profile: dict[str, Any] = {"name": name[:120]} if name.strip() else {}
    ctx = tools.ToolContext(
        db,
        branch_id,
        phone.strip()[:32] or None,
        None,
        contact_name=name.strip()[:120],
        dry_run=True,  # orders are priced and checked, never sent
        receipt_sent=receipt_sent,
        choices=shared[1] if shared else [],
    )
    place = pipeline.where(db, branch_id, shared[0] if shared else None)
    turn = ChatbotTurn(branch_id=branch_id, question=question[:4000], dry_run=True)
    db.add(turn)
    db.flush()
    decision, reply = pipeline.decide(
        db, question, past, profile, ctx, place, turns=turns, purpose="playground"
    )
    if reply is not None:
        pipeline.record(turn, reply)
        turn.reply = reply.reply
    result = Result(question, decision, reply, order=ctx.placed[-1] if ctx.placed else None)
    if shared:
        chosen = next((c.name for c in shared[1] if c.branch_id == ctx.chosen), "")
        result.branch = chosen or "Branch not chosen yet"
        result.notes.append(
            f"The customer chose {chosen}." if chosen else "The customer hasn't chosen a branch."
        )
        if ctx.chosen:
            turn.branch_id = ctx.chosen
            place = pipeline.where(db, ctx.chosen, shared[0])
    if decision is None and force_handoff:
        decision = handoff.Decision("Simulated in the Playground", "forced")
        result.decision, result.forced = decision, True
        result.notes.append(
            "The bot would have answered; the handoff was forced so you can see the copilot."
        )
    if decision is None and reply is not None:
        result.sent = pipeline.greet(db, reply.reply, turns, past)
    elif decision is not None:
        lines, suggestion = pipeline.prepare_handoff(
            db, decision, reply, past, question, profile, ctx, place, name=name, turns=turns
        )
        result.lines, result.suggestion = lines, suggestion
        result.holding = common.settings(db).holding_message
        if decision.category in ("spend_cap", "error", "no_branch", "branch_change"):
            result.notes.append(
                "No AI calls this time: the summary is the plain one, with no suggestion."
            )
        elif not suggestion:
            result.notes.append(
                "No suggested reply: the knowledge and tools don't cover this, or the draft "
                "quoted a price no tool gave."
            )
        turn.handoff, turn.handoff_category = True, decision.category
        turn.handoff_reason = decision.reason[:300]
        turn.unanswered = decision.category in handoff.UNANSWERED
    common.audit(
        db,
        actor,
        "playground.run",
        "chatbot_turn",
        turn.id,
        branch_id=str(turn.branch_id) if turn.branch_id else None,
        inbox=shared[0] if shared else None,
        handoff=result.handed_off,
        forced=result.forced,
    )
    return result


def summary_note(result: Result) -> str:
    return (
        handoff.summary_note(result.lines, result.question, result.decision, result.branch)
        if result.decision
        else ""
    )
