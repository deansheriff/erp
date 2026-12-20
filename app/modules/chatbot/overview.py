"""The chat bot's overview (ADR 0038, 16b): today's chats, what the bot answered and
handed to people (by reason), unanswered questions, each branch, the webhook's health,
the AI spend against the cap, and the latest turns. Playground runs aren't counted."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.identity.schemas import Actor
from app.modules.chatbot import common, handoff, spend
from app.modules.chatbot.models import (
    ChatbotInbox,
    ChatbotInboxBranch,
    ChatbotTurn,
    ChatbotWebhookEvent,
)
from app.modules.pos import service as pos


@dataclass(frozen=True, slots=True)
class TurnRow:
    at: datetime
    branch: str
    question: str
    handoff: bool
    category: str | None
    label: str
    red_flag: bool


@dataclass(frozen=True, slots=True)
class BranchRow:
    branch: str
    inboxes: str
    chats: int
    answered: int


@dataclass(frozen=True, slots=True)
class Overview:
    chats: int
    answered: int
    handed_off: int
    spent: Decimal
    cap: Decimal
    reasons: list[tuple[str, str, bool, int]]  # category, label, red flag, count
    unanswered: list[TurnRow]
    branches: list[BranchRow]
    last_received: datetime | None
    rejected: int
    duplicates: int
    recent: list[TurnRow]

    @property
    def answered_share(self) -> int:
        return (
            round(100 * self.answered / (self.answered + self.handed_off))
            if (self.answered + self.handed_off)
            else 0
        )

    @property
    def spend_share(self) -> int:
        return min(100, round(100 * self.spent / self.cap)) if self.cap else 100


def _row(t: ChatbotTurn, names: dict[uuid.UUID, str]) -> TurnRow:
    label = (
        "Answered"
        if not t.handoff
        else f"Handed off · {handoff.LABELS.get(t.handoff_category or '', 'Other')}"
    )
    return TurnRow(
        t.created_at,
        names.get(t.branch_id, "") if t.branch_id else "",
        t.question[:140],
        t.handoff,
        t.handoff_category,
        label,
        (t.handoff_category or "") in handoff.RED_FLAGS,
    )


def today(db: Session, actor: Actor) -> Overview:
    common.require(db, actor, common.REPORT)
    start, end = spend.day_bounds()
    live = (
        ChatbotTurn.created_at >= start,
        ChatbotTurn.created_at < end,
        ChatbotTurn.dry_run.is_(False),
    )
    names = {b.id: b.name for b in pos.restaurant_branches(db)}
    turns = list(
        db.scalars(select(ChatbotTurn).where(*live).order_by(ChatbotTurn.created_at.desc()))
    )
    chats = len({t.conversation_id for t in turns if t.conversation_id})
    answered = sum(1 for t in turns if not t.handoff)
    reasons: dict[str, int] = {}
    for t in turns:
        if t.handoff:
            reasons[t.handoff_category or "error"] = (
                reasons.get(t.handoff_category or "error", 0) + 1
            )
    by_branch: dict[uuid.UUID, tuple[set[int], int]] = {}
    for t in turns:
        if t.branch_id is None:
            continue
        seen, done = by_branch.get(t.branch_id, (set(), 0))
        if t.conversation_id:
            seen.add(t.conversation_id)
        by_branch[t.branch_id] = (seen, done + (0 if t.handoff else 1))
    inboxes: dict[uuid.UUID, list[str]] = {}
    for branch_id, number in db.execute(
        select(ChatbotInboxBranch.branch_id, ChatbotInbox.inbox_id)
        .join(ChatbotInbox, ChatbotInbox.id == ChatbotInboxBranch.chatbot_inbox_id)
        .order_by(ChatbotInbox.inbox_id)
    ):
        inboxes.setdefault(branch_id, []).append(str(number))
    branches = [
        BranchRow(
            name,
            ", ".join(inboxes.get(branch_id, [])),
            len(by_branch.get(branch_id, (set(), 0))[0]),
            by_branch.get(branch_id, (set(), 0))[1],
        )
        for branch_id, name in names.items()
        if branch_id in inboxes or branch_id in by_branch
    ]
    events = (ChatbotWebhookEvent.received_at >= start, ChatbotWebhookEvent.received_at < end)

    def count(outcome: str) -> int:
        return int(
            db.scalar(
                select(func.count())
                .select_from(ChatbotWebhookEvent)
                .where(*events, ChatbotWebhookEvent.outcome == outcome)
            )
            or 0
        )

    last = db.scalar(
        select(func.max(ChatbotWebhookEvent.received_at)).where(
            ChatbotWebhookEvent.outcome.in_(("accepted", "ignored", "duplicate"))
        )
    )
    usage = spend.usage_today(db)
    return Overview(
        chats=chats,
        answered=answered,
        handed_off=len(turns) - answered,
        spent=usage["spent"],
        cap=usage["cap"],
        reasons=sorted(
            ((c, handoff.LABELS.get(c, c), c in handoff.RED_FLAGS, n) for c, n in reasons.items()),
            key=lambda r: (-r[3], r[1]),
        ),
        unanswered=[_row(t, names) for t in turns if t.unanswered][:6],
        branches=branches,
        last_received=last,
        rejected=count("rejected"),
        duplicates=count("duplicate"),
        recent=[_row(t, names) for t in turns[:8]],
    )
