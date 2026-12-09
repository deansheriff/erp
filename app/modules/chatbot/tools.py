"""The tools the model may call (ADR 0038). Prices, availability, fees, hours and order
status come only from here, read from the POS for the branch linked to the chat's inbox,
as the Restaurant bot service account. Ported from bott's tools."""

import json
import re
import time as timer
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core import clock
from app.core.config import get_settings
from app.core.errors import NotFound, PermissionDenied
from app.core.formatting import format_money
from app.identity.schemas import Actor
from app.modules.assistant import service as assistant
from app.modules.pos import service as pos

MAX_ITEMS = 12
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_WORD = re.compile(r"\w+", re.UNICODE)
STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "can",
        "do",
        "does",
        "for",
        "from",
        "have",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "please",
        "so",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "to",
        "us",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "you",
        "your",
        "yours",
        "hi",
        "hello",
        "hey",
    ]
)


@dataclass
class ToolContext:
    db: Session
    branch_id: uuid.UUID | None
    contact_phone: str | None = None
    conversation_id: int | None = None
    calls: list[dict[str, Any]] = field(default_factory=list)  # every call made this turn


SPECS = [
    assistant.ToolSpec(
        "menu_lookup",
        "Look up menu items, their prices and whether they're available now. Always use "
        "this before mentioning any item or price.",
        {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Dish name or keywords, e.g. 'jollof rice'. Empty to list.",
                },
                "section": {"type": "string", "description": "Optional section, e.g. 'drinks'."},
            },
            "additionalProperties": False,
        },
    ),
    assistant.ToolSpec(
        "order_status",
        "The status of this customer's recent orders, placed through this chat, found by "
        "the phone on the conversation. Optionally one order by its number, e.g. BOT-00012.",
        {
            "type": "object",
            "properties": {"order_number": {"type": "string", "description": "Optional."}},
            "additionalProperties": False,
        },
    ),
    assistant.ToolSpec(
        "delivery_check",
        "Whether we deliver to an address or area, with the delivery fee and minimum order.",
        {
            "type": "object",
            "properties": {
                "area": {"type": "string", "description": "Address, street or area name."}
            },
            "required": ["area"],
            "additionalProperties": False,
        },
    ),
    assistant.ToolSpec(
        "opening_status",
        "Whether the branch is open right now, today's hours, closed dates ahead and when "
        "it next opens.",
        {"type": "object", "properties": {}, "additionalProperties": False},
    ),
]
ALLOWED_ARGS = {
    "menu_lookup": {"query", "section"},
    "order_status": {"order_number"},
    "delivery_check": {"area"},
    "opening_status": set(),
}


def _stem(token: str) -> str:
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith("es") and token[-3] in "sxz":
        return token[:-2]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def tokenize(text: str) -> list[str]:
    return [
        _stem(t)
        for t in _WORD.findall((text or "").lower())
        if t not in STOPWORDS and (len(t) > 1 or t.isdigit())
    ]


def naira(amount: Decimal) -> str:
    """₦4,500 or ₦4,500.50: whole amounts without kobo, as people write them."""
    text = format_money(amount)
    return text[:-3] if text.endswith(".00") else text


class ToolUnavailable(Exception):
    """The tool can't run here (no branch, or the POS bot account isn't set up)."""


def _actor(ctx: ToolContext) -> tuple[Actor, uuid.UUID]:
    if ctx.branch_id is None:
        raise ToolUnavailable("This chat's inbox isn't linked to a branch.")
    actor = pos.bot_actor(ctx.db)
    if actor is None:
        raise ToolUnavailable("The restaurant bot isn't set up in POS.")
    return actor, ctx.branch_id


# ------------------------------------------------------------------ the tools


def menu_lookup(ctx: ToolContext, query: str = "", section: str = "") -> dict[str, Any]:
    actor, branch_id = _actor(ctx)
    menu = pos.menu(ctx.db, actor, branch_id)
    sections = {s["id"]: s["name"] for s in menu["sections"]}
    groups = {g["id"]: g for g in menu["option_groups"]}
    items = menu["products"]
    if section.strip():
        wanted = section.strip().lower()
        items = [i for i in items if wanted in sections.get(i["section_id"] or "", "").lower()]
    words = set(tokenize(query))
    if words:
        scored = []
        for item in items:
            name = set(tokenize(item["name"]))
            other = set(tokenize(sections.get(item["section_id"] or "", "")))
            score = 3 * len(words & name) + len(words & other)
            if score:
                scored.append((score, item))
        scored.sort(key=lambda pair: -pair[0])
        items = [item for _, item in scored]
    out = []
    for item in items[:MAX_ITEMS]:
        price = Decimal(item["price"])
        options = []
        for group_id in item["option_groups"]:
            group = groups.get(group_id)
            if group:
                options.append(
                    {
                        "group": group["name"],
                        "choose": f"{group['min']} to {group['max']}",
                        "options": [
                            {
                                "name": o["name"],
                                "extra": float(Decimal(o["price"])),
                                "extra_display": naira(Decimal(o["price"])),
                            }
                            for o in group["options"]
                        ],
                    }
                )
        out.append(
            {
                "name": item["name"],
                "section": sections.get(item["section_id"] or "", ""),
                "price": float(price),
                "price_display": naira(price),
                "available": bool(item["available"]),
                "options": options,
            }
        )
    return {
        "query": query,
        "count": len(out),
        "items": out,
        "note": "Prices include VAT. Only items listed here exist; if count is 0 it isn't on "
        "the menu.",
    }


def _norm(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip() + " "


def delivery_check(ctx: ToolContext, area: str = "") -> dict[str, Any]:
    actor, branch_id = _actor(ctx)
    target = _norm(area)
    if not target.strip():
        return {"deliverable": False, "message": "Ask for the area or address."}
    best: tuple[int, dict[str, Any]] | None = None
    for zone in pos.zones(ctx.db, actor, branch_id):
        names = [zone["name"], *re.split(r"[,;\n]", zone["areas"] or "")]
        for name in names:
            n = _norm(name)
            if n.strip() and n in target and (best is None or len(n) > best[0]):
                best = (len(n), zone)
    if best is None:
        return {"deliverable": False, "area": area, "message": "Not in our delivery zones."}
    zone = best[1]
    fee, minimum = Decimal(zone["fee"]), Decimal(zone["minimum"])
    return {
        "deliverable": True,
        "zone": zone["name"],
        "fee": float(fee),
        "fee_display": naira(fee),
        "minimum_order": float(minimum),
        "minimum_order_display": naira(minimum),
    }


def _span(day: date, hours: dict[str, Any], zone: ZoneInfo) -> tuple[datetime, datetime] | None:
    if not hours.get("opens") or not hours.get("closes"):
        return None
    start = datetime.combine(day, time.fromisoformat(hours["opens"]), zone)
    end = datetime.combine(day, time.fromisoformat(hours["closes"]), zone)
    if end <= start:  # closes after midnight
        end += timedelta(days=1)
    return start, end


def opening_status(ctx: ToolContext) -> dict[str, Any]:
    actor, branch_id = _actor(ctx)
    branch = pos.branch_hours(ctx.db, actor, branch_id)
    if branch is None:
        return {"configured": False, "message": "Opening hours aren't set for this branch."}
    zone = ZoneInfo(get_settings().timezone)
    now = clock.now().astimezone(zone)
    by_day = {h["day"]: h for h in branch["hours"]}
    closed = {c["date"]: c["reason"] for c in branch["closed_dates"]}

    def spans(day: date) -> list[tuple[datetime, datetime]]:
        if day.isoformat() in closed:
            return []
        span = _span(day, by_day.get(WEEKDAYS[day.weekday()], {}), zone)
        return [span] if span else []

    today = now.date()
    today_spans = spans(today)
    next_open = None
    if not branch["open_now"]:
        for offset in range(8):
            later = [s for s, _ in spans(today + timedelta(days=offset)) if s > now]
            if later:
                next_open = min(later)
                break
    closes_at = next(
        (e for s, e in [*spans(today - timedelta(days=1)), *today_spans] if s <= now < e), None
    )
    return {
        "open_now": bool(branch["open_now"]),
        "local_time": now.strftime("%A %H:%M"),
        "branch": branch["name"],
        "today_hours": ", ".join(f"{s:%H:%M}-{e:%H:%M}" for s, e in today_spans) or "closed",
        "closed_today_because": closed.get(today.isoformat()),
        "closes_at": closes_at.strftime("%H:%M") if closes_at else None,
        "next_open": next_open.strftime("%A %d %B %H:%M") if next_open else None,
        "closed_dates_ahead": [{"date": d, "reason": r} for d, r in sorted(closed.items())][:5],
    }


def order_status(ctx: ToolContext, order_number: str = "") -> dict[str, Any]:
    actor, _ = _actor(ctx)
    if not ctx.contact_phone:
        return {"found": False, "message": "This chat has no phone number to look orders up by."}
    orders = pos.orders_for_phone(ctx.db, actor, ctx.contact_phone, limit=5)
    wanted = re.sub(r"[^A-Za-z0-9-]", "", order_number).upper()
    if wanted:
        orders = [o for o in orders if o["number"].upper() == wanted]
    if not orders:
        return {"found": False, "message": "No orders through this chat for this phone."}
    return {
        "found": True,
        "orders": [
            {
                "number": o["number"],
                "status": o["status"],
                "reason": o["reason"],
                "total": float(Decimal(o["total"])),
                "total_display": naira(Decimal(o["total"])),
                "payment": o["payment"],
            }
            for o in orders[:3]
        ],
    }


REGISTRY: dict[str, Callable[..., dict[str, Any]]] = {
    "menu_lookup": menu_lookup,
    "order_status": order_status,
    "delivery_check": delivery_check,
    "opening_status": opening_status,
}


def run(ctx: ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Run one tool call. Unknown tools and failures come back as an error the model reads;
    the call is kept on the context for the turn's record and the price check."""
    started = timer.perf_counter()
    clean = {k: str(v)[:200] for k, v in (args or {}).items() if k in ALLOWED_ARGS.get(name, set())}
    fn = REGISTRY.get(name)
    ok = True
    if fn is None:
        out: dict[str, Any] = {"error": f"There's no tool called {name[:40]}."}
        ok = False
    else:
        try:
            out = fn(ctx, **clean)
        except ToolUnavailable as exc:
            out, ok = {"error": exc.args[0]}, False
        except (NotFound, PermissionDenied):
            out, ok = {"error": "The restaurant's system couldn't answer this just now."}, False
    ctx.calls.append(
        {
            "name": name[:40],
            "args": clean,
            "output": out,
            "ok": ok,
            "ms": int((timer.perf_counter() - started) * 1000),
        }
    )
    return out


def output_text(out: dict[str, Any]) -> str:
    return json.dumps(out, default=str, ensure_ascii=False)
