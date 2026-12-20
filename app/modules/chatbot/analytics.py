"""Chat bot analytics (ADR 0038, 16e): for a period (Lagos days) and a branch, the chats,
what the bot answered and handed off (by reason), unanswered questions, orders taken,
AI spend by day, and each branch; each table as CSV. Playground runs aren't counted.
Only what's kept is counted: transcripts and turns go after the keeping period."""

import csv
import io
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.config import get_settings
from app.identity.schemas import Actor
from app.modules.chatbot import common, handoff
from app.modules.chatbot.models import ChatbotTurn, ChatbotUsage
from app.modules.pos import service as pos

PERIODS = {
    "today": "Today",
    "week": "This week",
    "month": "This month",
    "last_month": "Last month",
    "custom": "Custom",
}


@dataclass(frozen=True, slots=True)
class Filters:
    period: str
    start: date
    end: date  # inclusive
    branch_id: uuid.UUID | None = None


def filters(period: str, start: str = "", end: str = "", branch: str = "") -> Filters:
    today = clock.today()
    if period == "today":
        low, high = today, today
    elif period == "week":
        low, high = today - timedelta(days=today.weekday()), today
    elif period == "last_month":
        high = today.replace(day=1) - timedelta(days=1)
        low = high.replace(day=1)
    elif period == "custom":
        try:
            low, high = date.fromisoformat(start), date.fromisoformat(end)
        except ValueError:
            low, high = today.replace(day=1), today
        if high < low:
            low, high = high, low
        low = max(low, high - timedelta(days=366))
    else:
        period, low, high = "month", today.replace(day=1), today
    try:
        branch_id = uuid.UUID(branch) if branch else None
    except ValueError:
        branch_id = None
    return Filters(period, low, high, branch_id)


def _bounds(f: Filters) -> tuple[datetime, datetime]:
    zone = ZoneInfo(get_settings().timezone)
    return (
        datetime.combine(f.start, time.min, zone),
        datetime.combine(f.end + timedelta(days=1), time.min, zone),
    )


@dataclass(frozen=True, slots=True)
class Report:
    filters: Filters
    chats: int
    answered: int
    handed_off: int
    orders: int
    accepted: int
    rejected: int
    waiting: int
    spend: Decimal
    cap: Decimal
    reasons: list[tuple[str, str, bool, int]]  # category, label, red flag, count
    unanswered: list[tuple[str, str, datetime]]  # question, branch, when
    by_day: list[tuple[date, int, Decimal]]  # day, AI calls, spend
    branches: list[tuple[str, int, int, int, int]]  # branch, chats, answered, orders, accepted

    @property
    def answered_share(self) -> int:
        seen = self.answered + self.handed_off
        return round(100 * self.answered / seen) if seen else 0

    @property
    def peak(self) -> Decimal:
        return max([self.cap, *(s for _, _, s in self.by_day)], default=Decimal(1)) or Decimal(1)


def report(db: Session, actor: Actor, f: Filters) -> Report:
    common.require(db, actor, common.REPORT)
    low, high = _bounds(f)
    zone = ZoneInfo(get_settings().timezone)
    names = {b.id: b.name for b in pos.restaurant_branches(db)}
    query = select(ChatbotTurn).where(
        ChatbotTurn.created_at >= low, ChatbotTurn.created_at < high, ChatbotTurn.dry_run.is_(False)
    )
    if f.branch_id:
        query = query.where(ChatbotTurn.branch_id == f.branch_id)
    turns = list(db.scalars(query.order_by(ChatbotTurn.created_at.desc())))
    answered = sum(1 for t in turns if not t.handoff)
    reasons: dict[str, int] = {}
    # None: turns before the customer chose a branch in a shared inbox (ADR 0039).
    per_branch: dict[uuid.UUID | None, list[Any]] = {}
    for t in turns:
        if t.handoff:
            key = t.handoff_category or "error"
            reasons[key] = reasons.get(key, 0) + 1
        entry = per_branch.setdefault(t.branch_id, [set(), 0, 0, 0])
        if t.conversation_id:
            entry[0].add(t.conversation_id)
        entry[1] += 0 if t.handoff else 1
    if None in per_branch:  # a chat that went on to choose counts under its branch
        chose = set().union(*(e[0] for b, e in per_branch.items() if b is not None))
        per_branch[None][0] -= chose
    bot = pos.bot_actor(db)
    orders = pos.bot_orders_between(db, bot, low, high) if bot else []
    if f.branch_id:
        orders = [o for o in orders if o[0] == f.branch_id]
    for branch_id, status in orders:
        entry = per_branch.setdefault(branch_id, [set(), 0, 0, 0])
        entry[2] += 1
        entry[3] += 1 if status == "accepted" else 0
    days: dict[date, list[Any]] = {}
    for created, cost in db.execute(
        select(ChatbotUsage.created_at, ChatbotUsage.cost_usd).where(
            ChatbotUsage.created_at >= low, ChatbotUsage.created_at < high
        )
    ).all():
        day = created.astimezone(zone).date()
        entry = days.setdefault(day, [0, Decimal(0)])
        entry[0] += 1
        entry[1] += Decimal(cost or 0)
    span = (f.end - f.start).days + 1
    by_day = [
        (d, int(days.get(d, [0])[0]), Decimal(days.get(d, [0, 0])[1]))
        for d in (f.start + timedelta(days=i) for i in range(span))
        if span <= 62 or d in days
    ]
    return Report(
        filters=f,
        chats=len({t.conversation_id for t in turns if t.conversation_id}),
        answered=answered,
        handed_off=len(turns) - answered,
        orders=len(orders),
        accepted=sum(1 for _, s in orders if s == "accepted"),
        rejected=sum(1 for _, s in orders if s == "rejected"),
        waiting=sum(1 for _, s in orders if s == "incoming"),
        spend=sum((s for _, _, s in by_day), Decimal(0)),
        cap=common.settings(db).daily_cap_usd,
        reasons=sorted(
            ((c, handoff.LABELS.get(c, c), c in handoff.RED_FLAGS, n) for c, n in reasons.items()),
            key=lambda r: (-r[3], r[1]),
        ),
        unanswered=[
            (t.question[:300], names.get(t.branch_id, "") if t.branch_id else "", t.created_at)
            for t in turns
            if t.unanswered
        ][:50],
        by_day=by_day,
        branches=sorted(
            (
                (
                    names.get(b, "A former branch") if b else NOT_CHOSEN,
                    len(e[0]),
                    e[1],
                    e[2],
                    e[3],
                )
                for b, e in per_branch.items()
            ),
            key=lambda r: (r[0] == NOT_CHOSEN, r[0]),
        ),
    )


# ------------------------------------------------------------------ CSV

NOT_CHOSEN = "Branch not chosen"  # ADR 0039

TABLES = ("reasons", "unanswered", "spend", "branches")
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def cell(value: Any) -> str:
    """Text a spreadsheet won't run as a formula (customers' questions are in here)."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA) else text


def as_csv(r: Report, table: str) -> bytes:
    if table == "reasons":
        header = ["Reason", "Red flag", "Count"]
        rows: list[list[Any]] = [
            [label, "yes" if flag else "", n] for _, label, flag, n in r.reasons
        ]
    elif table == "unanswered":
        header = ["Question", "Branch", "When"]
        rows = [[q, b, w.isoformat(timespec="minutes")] for q, b, w in r.unanswered]
    elif table == "spend":
        header = ["Day", "AI calls", "Spend (US$)"]
        rows = [[d.isoformat(), n, f"{s:.4f}"] for d, n, s in r.by_day]
    else:
        header = ["Branch", "Chats", "Answered", "Orders", "Accepted"]
        rows = [list(b) for b in r.branches]
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    writer.writerows([[cell(v) for v in row] for row in rows])
    return out.getvalue().encode("utf-8-sig")
