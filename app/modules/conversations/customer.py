"""The customer panel beside a chat (ADR 0042, 19d): which ERP customer the chat is with,
their latest POS orders and invoices, and what the bot remembers about them.

Matching (agreed 2026-12-24):
- on WhatsApp, a number that belongs to exactly one active customer links by itself. It is
  worked out each time, not kept, so a number two customers now share stops linking;
- anywhere else, or when several customers match, staff choose from suggestions: website
  visitors type their own details and could give someone else's.

A link a person makes belongs to the Chatwoot contact, so it holds for all their chats. A
link a person removes isn't made again by itself."""

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import Conflict, ValidationFailed
from app.identity.models import User
from app.identity.schemas import Actor
from app.modules.chatbot import service as bot
from app.modules.conversations import chats, common
from app.modules.conversations.models import ConversationChat, ConversationContactLink
from app.modules.finance import service as finance
from app.modules.pos import service as pos

INVOICES = "finance.sales.read"
LATEST = 5  # orders, and invoices
PAST_CHATS = 2
FOUND = 8
SALE_STATUS = {
    "completed": ("success", "Paid"),
    "part_refunded": ("warning", "Part refunded"),
    "refunded": ("neutral", "Refunded"),
}
INVOICE_STATUS = {
    "paid": ("success", "Paid"),
    "overdue": ("danger", "Overdue"),
    "part_paid": ("warning", "Part paid"),
    "issued": ("info", "Unpaid"),
}


@dataclass(frozen=True, slots=True)
class Linked:
    name: str
    code: str
    how: str  # "Linked by WhatsApp number", "Linked by Amaka Obi"


@dataclass(frozen=True, slots=True)
class Choice:
    """A customer staff may link."""

    id: uuid.UUID
    name: str
    code: str
    why: str


@dataclass(frozen=True, slots=True)
class Line:
    """An order or an invoice."""

    number: str
    total: Decimal
    detail: str  # "20 Dec · Lagos Lekki", "Due 10 Dec"
    tone: str
    status: str
    url: str | None = None


@dataclass(frozen=True, slots=True)
class Remembered:
    facts: list[str]
    chats: list[str]


@dataclass(frozen=True, slots=True)
class Panel:
    chat_id: uuid.UUID
    card: chats.Customer
    linked: Linked | None
    may_link: bool
    suggestions: list[Choice] = field(default_factory=list)
    caution: str = ""
    orders: list[Line] = field(default_factory=list)
    invoices: list[Line] | None = None  # None: this person may not see them
    owes: Decimal = Decimal(0)
    memory: Remembered | None = None


# ------------------------------------------------------------------ matching


def _kept(db: Session, chat: ConversationChat) -> ConversationContactLink | None:
    if chat.contact_id is None:
        return None
    return db.scalars(
        select(ConversationContactLink)
        .where(ConversationContactLink.contact_id == chat.contact_id)
        .execution_options(populate_existing=True)
    ).first()


def _linked(db: Session, chat: ConversationChat, channel: str) -> tuple[uuid.UUID, Linked] | None:
    """The customer, and how they were linked."""
    kept = _kept(db, chat)
    if kept is not None:
        found = finance.lookup_customer(db, kept.customer_id) if kept.customer_id else None
        if found is None:
            return None
        user = db.get(User, kept.set_by) if kept.set_by else None
        who = (user.full_name or user.email) if user else "a former colleague"
        return found.id, Linked(found.name, found.code, f"Linked by {who}")
    if channel != "whatsapp" or not chat.contact_phone:
        return None
    matches = finance.customers_with_phone(db, chat.contact_phone)
    if len(matches) != 1:
        return None
    only = matches[0]
    return only.id, Linked(only.name, only.code, "Linked by WhatsApp number")


def _suggestions(db: Session, chat: ConversationChat) -> list[Choice]:
    phone = finance.customers_with_phone(db, chat.contact_phone or "")
    email = finance.customers_with_email(db, chat.contact_email or "")
    by_phone, by_email = {c.id for c in phone}, {c.id for c in email}
    out: dict[uuid.UUID, Choice] = {}
    for c in [*phone, *email]:
        if c.id in by_phone and c.id in by_email:
            why = "Same phone number and email"
        else:
            why = "Same phone number" if c.id in by_phone else "Same email"
        out.setdefault(c.id, Choice(c.id, c.name, c.code, why))
    return sorted(out.values(), key=lambda c: c.why != "Same phone number and email")[:FOUND]


def _caution(channel: str, count: int) -> str:
    if channel == "whatsapp":
        if count > 1:
            return "More than one customer matches. Check before linking."
        return "Check before linking."
    if channel == "website":
        return "Website visitors type their own details. Check before linking."
    return "These details may not be their own. Check before linking."


# ------------------------------------------------------------------ the panel


def _day(day: date, today: date) -> str:
    return f"{day.day} {day.strftime('%b' if day.year == today.year else '%b %Y')}"


def _orders(db: Session, customer_id: uuid.UUID, today: date) -> list[Line]:
    out = []
    for s in pos.customer_sales(db, customer_id, limit=LATEST):
        tone, label = SALE_STATUS[s.status]
        day = _day(chats.local_day(s.sold_at), today)
        out.append(Line(s.number, s.total, f"{day} · {s.branch}", tone, label))
    return out


def _invoices(
    db: Session, actor: Actor, customer_id: uuid.UUID, today: date
) -> tuple[Decimal, list[Line]]:
    owes, found = finance.customer_invoices(db, actor, customer_id, today=today, limit=LATEST)
    out = []
    for i in found:
        tone, label = INVOICE_STATUS[i.status]
        detail = f"{'Paid' if i.status == 'paid' else 'Due'} {_day(i.day, today)}"
        out.append(Line(i.number, i.total, detail, tone, label, f"/finance/sales/{i.id}"))
    return owes, out


def _memory(db: Session, chat: ConversationChat, today: date) -> Remembered | None:
    found = bot.memory_of(db, chat.contact_id) if chat.contact_id else None
    if found is None:
        return None
    facts = [f"Speaks {found.language}"] if found.language else []
    facts += [line.strip() for t in (found.preferences, found.notes) for line in t.splitlines()]
    past = [f"{_day(d, today)}: {text}" if d else text for d, text in found.chats[:PAST_CHATS]]
    return Remembered([f for f in facts if f], past)


def panel(db: Session, actor: Actor, chat_id: uuid.UUID) -> Panel:
    chat = chats.visible_chat(db, actor, chat_id)
    card, today = chats.card(db, chat), clock.today()
    may_link = chat.contact_id is not None and common.can(db, actor.user_id, common.REPLY)
    memory = _memory(db, chat, today)
    linked = _linked(db, chat, card.channel)
    if linked is None:
        choices = _suggestions(db, chat) if may_link else []
        caution = _caution(card.channel, len(choices))
        return Panel(chat.id, card, None, may_link, choices, caution, memory=memory)
    customer_id, how = linked
    owes, invoices = Decimal(0), None
    if common.can(db, actor.user_id, INVOICES):
        owes, invoices = _invoices(db, actor, customer_id, today)
    orders = _orders(db, customer_id, today)
    return Panel(
        chat.id, card, how, may_link, orders=orders, invoices=invoices, owes=owes, memory=memory
    )


# ------------------------------------------------------------------ linking


def _chat(db: Session, actor: Actor, chat_id: uuid.UUID) -> tuple[ConversationChat, int]:
    common.require(db, actor, common.REPLY)
    chat = chats.visible_chat(db, actor, chat_id)
    if chat.contact_id is None:
        raise Conflict("Chatwoot hasn't said who this chat is with yet. Try again shortly.")
    return chat, chat.contact_id


def _keep(db: Session, actor: Actor, contact_id: int, customer_id: uuid.UUID | None) -> None:
    values = {"customer_id": customer_id, "set_by": actor.user_id, "set_at": clock.now()}
    db.execute(
        insert(ConversationContactLink)
        .values(contact_id=contact_id, id=uuid.uuid4(), **values)
        .on_conflict_do_update(index_elements=["contact_id"], set_=values)
    )


def _before(db: Session, chat: ConversationChat) -> str | None:
    linked = _linked(db, chat, chats.card(db, chat).channel)
    return linked[1].code if linked else None


def search(db: Session, actor: Actor, chat_id: uuid.UUID, text: str) -> list[Choice]:
    """Active customers by name, code, phone or email, for someone who may link."""
    _chat(db, actor, chat_id)
    return [
        Choice(
            c.id,
            c.name,
            c.code,
            chats.mask_phone(c.phone) or chats.mask_email(c.email) or "No phone or email",
        )
        for c in finance.search_customers(db, " ".join(text.split())[:80], limit=FOUND)
    ]


def link(db: Session, actor: Actor, chat_id: uuid.UUID, customer_id: uuid.UUID) -> None:
    chat, contact_id = _chat(db, actor, chat_id)
    chosen = finance.find_customer(db, customer_id)
    if chosen is None:
        raise Conflict("That customer isn't active any more. Choose another one.")
    before = _before(db, chat)
    _keep(db, actor, contact_id, chosen.id)
    common.audit(
        db,
        actor,
        "customer_link",
        "conversation_chat",
        chat.id,
        contact_id=contact_id,
        customer={"from": before, "to": chosen.code},
    )


def remove_link(db: Session, actor: Actor, chat_id: uuid.UUID) -> None:
    chat, contact_id = _chat(db, actor, chat_id)
    before = _before(db, chat)
    if before is None:
        return
    _keep(db, actor, contact_id, None)
    common.audit(
        db,
        actor,
        "customer_unlink",
        "conversation_chat",
        chat.id,
        contact_id=contact_id,
        customer={"from": before, "to": None},
    )


def add(
    db: Session, actor: Actor, chat_id: uuid.UUID, *, name: str, phone: str, email: str
) -> None:
    """A new customer, as at the till, linked to the chat. A phone or email left empty is
    the chat's own, which the page only shows partly hidden."""
    chat, _ = _chat(db, actor, chat_id)
    if len(phone.strip()) > 40:
        raise ValidationFailed(field_errors={"customer_phone": "That number is too long."})
    made = finance.quick_add_customer(
        db,
        actor,
        name=name,
        phone=phone.strip() or chat.contact_phone or "",
        email=email.strip() or chat.contact_email or "",
    )
    link(db, actor, chat_id, made.id)
