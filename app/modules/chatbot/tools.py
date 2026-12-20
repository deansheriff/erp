"""The tools the model may call (ADR 0038). Prices, availability, fees, hours and order
status come only from here, read from the POS for the chat's branch, as the Restaurant
bot service account. Ported from bott's tools. In an inbox that serves several branches,
the customer chooses one with `choose_branch` first (ADR 0039)."""

import json
import re
import time as timer
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import clock
from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.core.formatting import format_money
from app.files import detect
from app.identity.schemas import Actor
from app.modules.assistant import service as assistant
from app.modules.chatbot import chatwoot, common
from app.modules.chatbot.models import ChatbotConversation, ChatbotMessage
from app.modules.pos import service as pos

MAX_ITEMS = 12
RECEIPT_MAX_BYTES = 10 * 1024 * 1024
RECEIPT_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg", "image/webp"})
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


@dataclass(frozen=True, slots=True)
class Choice:
    """A branch the chat's inbox serves, as the customer chooses it (ADR 0039)."""

    branch_id: uuid.UUID
    name: str
    transfer: str | None  # the account customers pay into for this branch, or None


@dataclass
class ToolContext:
    db: Session
    branch_id: uuid.UUID | None
    contact_phone: str | None = None
    conversation_id: int | None = None
    calls: list[dict[str, Any]] = field(default_factory=list)  # every call made this turn
    contact_name: str = ""
    # The Playground prices orders without sending them, and may say a receipt was sent.
    dry_run: bool = False
    receipt_sent: bool = False
    placed: list[dict[str, Any]] = field(default_factory=list)  # orders placed this turn
    # ADR 0039: the branches to choose from (only when the inbox serves several), the one
    # chosen this turn, the orders already placed in the chat (a change after one goes to
    # people), and whether the customer asked for that.
    choices: list[Choice] = field(default_factory=list)
    chosen: uuid.UUID | None = None
    orders_placed: int = 0
    change_after_order: bool = False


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
SPECS.append(
    assistant.ToolSpec(
        "place_order",
        "Send the customer's order to the restaurant, ONLY after you read it back (items, "
        "prices, any delivery fee and the total) and the customer clearly said yes. For a bank "
        "transfer, the customer must have sent the transfer receipt in this chat first.",
        {
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": ["takeaway", "delivery"]},
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "As menu_lookup named it."},
                            "quantity": {"type": "integer"},
                            "options": {"type": "array", "items": {"type": "string"}},
                            "note": {"type": "string"},
                        },
                        "required": ["name", "quantity"],
                    },
                },
                "delivery_area": {"type": "string", "description": "For delivery."},
                "address": {"type": "string", "description": "Full address, for delivery."},
                "payment": {"type": "string", "enum": ["collection", "transfer"]},
                "customer_name": {"type": "string"},
                "phone": {"type": "string", "description": "Only if the chat has no phone."},
            },
            "required": ["type", "items", "payment"],
            "additionalProperties": False,
        },
    )
)

CHOOSE_BRANCH = assistant.ToolSpec(
    "choose_branch",
    "Set the branch the customer wants, from the BRANCHES list: its name or number. Call it "
    "as soon as they say which; the other tools then answer for that branch. It returns the "
    "branch's transfer account.",
    {
        "type": "object",
        "properties": {
            "branch": {"type": "string", "description": "The branch's name or its number."}
        },
        "required": ["branch"],
        "additionalProperties": False,
    },
)


def specs(ctx: ToolContext) -> list[assistant.ToolSpec]:
    """The tools for this chat: choose_branch only where the inbox serves several."""
    return [*SPECS, CHOOSE_BRANCH] if ctx.choices else SPECS


ALLOWED_ARGS = {
    "choose_branch": {"branch"},
    "menu_lookup": {"query", "section"},
    "order_status": {"order_number"},
    "delivery_check": {"area"},
    "opening_status": set(),
    "place_order": {
        "type",
        "items",
        "delivery_area",
        "address",
        "payment",
        "customer_name",
        "phone",
    },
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


def _listed(choices: list[Choice]) -> str:
    return ", ".join(f"{i}. {c.name}" for i, c in enumerate(choices, 1))


def _bot(ctx: ToolContext) -> Actor:
    actor = pos.bot_actor(ctx.db)
    if actor is None:
        raise ToolUnavailable("The restaurant bot isn't set up in POS.")
    return actor


def _actor(ctx: ToolContext) -> tuple[Actor, uuid.UUID]:
    if ctx.branch_id is None:
        if ctx.choices:
            raise ToolUnavailable(
                f"Ask the customer which branch first ({_listed(ctx.choices)}), then call "
                "choose_branch."
            )
        raise ToolUnavailable("This chat's inbox isn't linked to a branch.")
    return _bot(ctx), ctx.branch_id


def _match(choices: list[Choice], text: str) -> Choice | None:
    wanted = _norm(text)  # padded with spaces, so "in" matches whole words
    if not wanted.strip():
        return None
    number = wanted.strip()
    if number.isdigit() and 1 <= int(number) <= len(choices):
        return choices[int(number) - 1]
    exact = [c for c in choices if _norm(c.name) == wanted]
    if exact:
        return exact[0]
    near = [c for c in choices if wanted in _norm(c.name) or _norm(c.name) in wanted]
    return near[0] if len(near) == 1 else None


def choose_branch(ctx: ToolContext, branch: str = "") -> dict[str, Any]:
    """ADR 0039: the customer's branch, while the chat has placed no order (a change after
    one goes to people)."""
    if not ctx.choices:
        return {"error": "This chat's branch is already set; there's nothing to choose."}
    found = _match(ctx.choices, branch)
    if found is None:
        return {"error": f"That isn't one of the branches. Ask again: {_listed(ctx.choices)}."}
    if ctx.branch_id is not None and found.branch_id != ctx.branch_id and ctx.orders_placed:
        ctx.change_after_order = True
        return {
            "error": "The customer has already ordered from another branch in this chat. Tell "
            "them a team member will help them change branch."
        }
    ctx.branch_id = ctx.chosen = found.branch_id
    return {
        "branch": found.name,
        "transfer_account": found.transfer
        or "None: this branch takes pay on collection only, for takeaway.",
        "next": "Carry on: the other tools now answer for this branch.",
    }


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


def _zone_for(zones: list[dict[str, Any]], area: str) -> dict[str, Any] | None:
    """The zone whose name or one of whose areas appears in the address (the longest)."""
    target = _norm(area)
    best: tuple[int, dict[str, Any]] | None = None
    for zone in zones:
        for name in [zone["name"], *re.split(r"[,;\n]", zone["areas"] or "")]:
            n = _norm(name)
            if n.strip() and n in target and (best is None or len(n) > best[0]):
                best = (len(n), zone)
    return best[1] if best else None


def delivery_check(ctx: ToolContext, area: str = "") -> dict[str, Any]:
    actor, branch_id = _actor(ctx)
    if not _norm(area).strip():
        return {"deliverable": False, "message": "Ask for the area or address."}
    zone = _zone_for(pos.zones(ctx.db, actor, branch_id), area)
    if zone is None:
        return {"deliverable": False, "area": area, "message": "Not in our delivery zones."}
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
    actor = _bot(ctx)  # by the chat's phone, whatever the branch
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


def _refused(message: str) -> dict[str, Any]:
    return {"placed": False, "error": message}


def _product(products: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    """The menu product a name means: the exact name, or the single best word match."""
    wanted = " ".join(name.lower().split())
    exact = [p for p in products if p["name"].lower() == wanted]
    if exact:
        return exact[0]
    words = set(tokenize(name))
    scored = sorted(
        ((len(words & set(tokenize(p["name"]))), p) for p in products), key=lambda s: -s[0]
    )
    if scored and scored[0][0] and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        return scored[0][1]
    return None


def _lines(menu: dict[str, Any], items: list[Any]) -> list[dict[str, Any]] | str:
    """The order's lines for the POS, or what's wrong with them."""
    groups = {g["id"]: g for g in menu["option_groups"]}
    lines = []
    for item in items[:30]:
        if not isinstance(item, dict):
            return "Send each item with its name and quantity."
        product = _product(menu["products"], str(item.get("name") or ""))
        if product is None:
            return f"'{str(item.get('name'))[:60]}' isn't on the menu: check with menu_lookup."
        try:
            raw = item.get("quantity")
            quantity = 1 if raw is None or raw == "" else int(raw)
        except (TypeError, ValueError):
            quantity = 0
        if not 1 <= quantity <= 50:
            return f"Give a quantity from 1 to 50 for {product['name']}."
        offered = {
            o["name"].lower(): o["id"]
            for group_id in product["option_groups"]
            for o in groups.get(group_id, {}).get("options", [])
        }
        chosen = []
        for option in item.get("options") or []:
            found = offered.get(" ".join(str(option).lower().split()))
            if found is None:
                return f"'{str(option)[:60]}' isn't an option for {product['name']}."
            chosen.append(found)
        lines.append(
            {
                "product_id": product["id"],
                "quantity": str(quantity),
                "modifiers": chosen,
                "note": str(item.get("note") or "")[:120],
            }
        )
    return lines or "The order has nothing in it."


def _receipt(ctx: ToolContext) -> ChatbotMessage | None:
    """The newest file the customer sent in this chat that hasn't gone with an order."""
    rows = ctx.db.scalars(
        select(ChatbotMessage)
        .where(
            ChatbotMessage.conversation_id == ctx.conversation_id,
            ChatbotMessage.direction == "incoming",
        )
        .order_by(
            ChatbotMessage.created_at.desc(),
            ChatbotMessage.chatwoot_message_id.desc().nulls_last(),
        )
        .limit(30)
    )
    for row in rows:
        if any(not a.get("used") for a in row.attachments or []):
            return row
    return None


def _fetch_receipt(ctx: ToolContext, row: ChatbotMessage) -> chatwoot.Fetched | str:
    """The receipt's bytes from Chatwoot, checked to be an image or PDF, or what's wrong."""
    settings = common.settings(ctx.db)
    hosts = {
        urlsplit(u).hostname or ""
        for u in (settings.chatwoot_url, settings.chatwoot_public_url)
        if u
    }
    attachment = next(a for a in row.attachments if not a.get("used"))

    def set_aside() -> None:  # an unreadable file isn't tried again; they send another
        row.attachments = [
            {**a, "used": True} if a is attachment else a for a in row.attachments or []
        ]

    try:
        got = chatwoot.fetch(attachment["data_url"], hosts, RECEIPT_MAX_BYTES)
    except chatwoot.ChatwootError:
        set_aside()
        return "The receipt couldn't be read. Ask the customer to send it again."
    if detect.detect(got.data) not in RECEIPT_TYPES:
        set_aside()
        return "The receipt must be a photo, screenshot or PDF. Ask the customer to send one."
    return got


def place_order(  # noqa: PLR0911, PLR0912, PLR0917  (each refusal tells the model what to ask)
    ctx: ToolContext,
    type: str = "",
    items: list[Any] | None = None,
    delivery_area: str = "",
    address: str = "",
    payment: str = "",
    customer_name: str = "",
    phone: str = "",
) -> dict[str, Any]:
    actor, branch_id = _actor(ctx)
    if type not in ("takeaway", "delivery"):
        return _refused("Ask whether it's takeaway or delivery.")
    if payment not in ("collection", "transfer"):
        return _refused("Ask how they'll pay: on collection (takeaway only) or by transfer.")
    if payment == "collection" and type == "delivery":
        return _refused("Delivery is paid by bank transfer before it's sent.")
    contact = ctx.contact_phone or phone
    if len(pos.phone_digits(contact or "")) < 7:
        return _refused("Ask the customer for their phone number.")
    name = " ".join((customer_name or ctx.contact_name or "").split())[:120]
    if not name:
        return _refused("Ask the customer's name.")
    menu = pos.menu(ctx.db, actor, branch_id)
    lines = _lines(menu, list(items or []))
    if isinstance(lines, str):
        return _refused(lines)
    zone_id = ""
    if type == "delivery":
        zone = _zone_for(pos.zones(ctx.db, actor, branch_id), f"{delivery_area} {address}")
        if zone is None:
            return _refused("That address isn't in a delivery zone; check with delivery_check.")
        zone_id = zone["id"]
        if len(" ".join(address.split())) < 5:
            return _refused("Ask for the full delivery address.")
    receipt_row: ChatbotMessage | None = None
    receipt: chatwoot.Fetched | None = None
    if payment == "transfer" and not ctx.dry_run:
        receipt_row = _receipt(ctx)
        if receipt_row is None:
            return _refused("Ask the customer to send the transfer receipt here first.")
        got = _fetch_receipt(ctx, receipt_row)
        if isinstance(got, str):
            return _refused(got)
        receipt = got
    elif payment == "transfer" and not ctx.receipt_sent:
        return _refused("Ask the customer to send the transfer receipt here first.")
    state = (
        ctx.db.scalars(
            select(ChatbotConversation).where(
                ChatbotConversation.conversation_id == ctx.conversation_id
            )
        ).first()
        if ctx.conversation_id
        else None
    )
    ref = (
        f"chatwoot-{ctx.conversation_id}-{state.orders_placed + 1}"
        if state is not None and not ctx.dry_run
        else f"playground-{uuid.uuid4()}"
    )
    body = {
        "id": ref,
        "branch_id": str(branch_id),
        "type": type,
        "zone_id": zone_id,
        "address": address,
        "customer_name": name,
        "phone": contact,
        "lines": lines,
        "payment": payment,
    }
    try:
        placed = pos.send_order(ctx.db, actor, body, dry_run=ctx.dry_run)
    except ValidationFailed as exc:
        return _refused(next(iter((exc.field_errors or {}).values()), exc.message))
    except Conflict as exc:
        return _refused(exc.message)
    if not ctx.dry_run:
        if state is not None:
            state.orders_placed += 1
        if receipt is not None and receipt_row is not None:
            pos.attach_receipt(
                ctx.db,
                actor,
                ref,
                filename=receipt.filename,
                mime=receipt.content_type,
                data=receipt.data,
            )
            receipt_row.attachments = [{**a, "used": True} for a in receipt_row.attachments or []]
    out = {
        "placed": not ctx.dry_run,
        "number": placed.number or "BOT-(Playground)",
        "type": type,
        "payment": "Bank transfer, receipt sent" if payment == "transfer" else "Pay on collection",
        "lines": [
            {
                "name": x["name"] + (f" ({x['options']})" if x["options"] else ""),
                "quantity": int(Decimal(x["quantity"])),
                "price": float(Decimal(x["unit"])),
                "amount": float(Decimal(x["amount"])),
            }
            for x in placed.lines
        ],
        "goods": float(placed.goods),
        "service_charge": float(placed.service_charge),
        "consumption_tax": float(placed.consumption_tax),
        "delivery_fee": float(placed.delivery_fee),
        "total": float(placed.total),
        "total_display": naira(placed.total),
        "next": "Tell the customer the order number and that the restaurant will confirm it "
        "here once they accept it.",
    }
    ctx.placed.append({**out, "address": address, "customer": name, "phone": contact})
    return out


REGISTRY: dict[str, Callable[..., dict[str, Any]]] = {
    "menu_lookup": menu_lookup,
    "order_status": order_status,
    "delivery_check": delivery_check,
    "opening_status": opening_status,
    "place_order": place_order,
    "choose_branch": choose_branch,
}


def run(ctx: ToolContext, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Run one tool call. Unknown tools and failures come back as an error the model reads;
    the call is kept on the context for the turn's record and the price check."""
    started = timer.perf_counter()
    clean = {
        k: v if isinstance(v, list) else str(v)[:300]
        for k, v in (args or {}).items()
        if k in ALLOWED_ARGS.get(name, set())
    }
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
