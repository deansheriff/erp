"""The chat bot's AI spend (ADR 0038): a price per model, each call's cost recorded, and
the daily cap in US dollars (Lagos time). At the cap the bot hands every new message to
people. Every call is audited with the provider, model and kind of data, never the text."""

from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.service import record_by
from app.core import clock
from app.core.config import get_settings
from app.modules.assistant import service as assistant
from app.modules.chatbot import common
from app.modules.chatbot.models import ChatbotUsage

# US dollars per million tokens (input, output), from each provider's published prices
# on 2026-12-06 (confirm). Dated snapshots match by prefix; an unknown model is priced
# high on purpose, so the cap errs on the safe side.
PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-fable-5-2": (Decimal("8.00"), Decimal("40.00")),
    "claude-opus-5-5": (Decimal("4.00"), Decimal("20.00")),
    "claude-opus-5": (Decimal("5.00"), Decimal("25.00")),
    "claude-sonnet-5-5": (Decimal("2.00"), Decimal("10.00")),
    "claude-sonnet-5": (Decimal("2.00"), Decimal("10.00")),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
    "gpt-4o-mini": (Decimal("0.15"), Decimal("0.60")),
    "gpt-4o": (Decimal("2.50"), Decimal("10.00")),
    "gpt-4.1-mini": (Decimal("0.40"), Decimal("1.60")),
    "gpt-4.1-nano": (Decimal("0.10"), Decimal("0.40")),
    "gpt-4.1": (Decimal("2.00"), Decimal("8.00")),
    "gemini-3.5-flash-lite": (Decimal("0.30"), Decimal("2.50")),
    "gemini-3.1-flash-lite": (Decimal("0.25"), Decimal("1.50")),
    "gemini-3.6-flash": (Decimal("1.50"), Decimal("7.50")),
    "gemini-3.8-flash": (Decimal("1.50"), Decimal("7.50")),
}
UNKNOWN_PRICE = (Decimal("10.00"), Decimal("50.00"))
MILLION = Decimal(1_000_000)


class CapReached(Exception):
    """Today's AI spend has reached the cap."""


def price_for(model: str) -> tuple[Decimal, Decimal]:
    for name in sorted(PRICES, key=len, reverse=True):
        if model == name or model.startswith(name + "-"):
            return PRICES[name]
    return UNKNOWN_PRICE


def cost(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    pin, pout = price_for(model)
    return ((input_tokens * pin + output_tokens * pout) / MILLION).quantize(Decimal("0.000001"))


def day_bounds(day: datetime | None = None) -> tuple[datetime, datetime]:
    zone = ZoneInfo(get_settings().timezone)
    local = (day or clock.now()).astimezone(zone)
    start = datetime.combine(local.date(), time.min, tzinfo=zone)
    return start, start + timedelta(days=1)


def spent_today(db: Session) -> Decimal:
    start, end = day_bounds()
    total = db.scalar(
        select(func.coalesce(func.sum(ChatbotUsage.cost_usd), 0)).where(
            ChatbotUsage.created_at >= start, ChatbotUsage.created_at < end
        )
    )
    return Decimal(total or 0)


def cap_reached(db: Session) -> bool:
    cap = common.settings(db).daily_cap_usd
    return cap <= 0 or spent_today(db) >= cap


def converse(
    db: Session,
    purpose: str,
    *,
    system: str,
    messages: list[assistant.Message],
    tools: list[assistant.ToolSpec] | None = None,
    json_reply: bool = False,
    conversation_id: int | None = None,
    max_tokens: int = 8000,
) -> tuple[assistant.Turn, Decimal]:
    """One AI call if today's cap allows: recorded with its cost, and audited. Raises
    CapReached, or Conflict / ProviderError when the provider can't be used."""
    if cap_reached(db):
        raise CapReached()
    bot = assistant.customer_chats_provider(db)
    turn = bot.provider.converse(
        system=system,
        messages=messages,
        tools=tools,
        json_reply=json_reply,
        max_tokens=max_tokens,
    )
    model = turn.model or bot.model
    amount = cost(model, turn.input_tokens, turn.output_tokens)
    db.add(
        ChatbotUsage(
            provider=bot.name,
            model=model[:80],
            purpose=purpose[:20],
            input_tokens=turn.input_tokens,
            output_tokens=turn.output_tokens,
            cost_usd=amount,
            conversation_id=conversation_id,
        )
    )
    record_by(
        db,
        None,
        "chatbot.ai.call",
        entity_type="chatbot_usage",
        entity_id=str(conversation_id or ""),
        changes={
            "feature": "customer_bot",
            "purpose": purpose,
            "provider": bot.name,
            "model": model,
            "kinds": [assistant.CUSTOMER_CHATS],
            "tools": len(tools or []),
            "refused": turn.refused,
        },
    )
    db.flush()
    return turn, amount


def usage_today(db: Session) -> dict[str, Any]:
    cap = common.settings(db).daily_cap_usd
    spent = spent_today(db)
    return {"spent": spent, "cap": cap, "share": min(Decimal(1), spent / cap) if cap else 1}
