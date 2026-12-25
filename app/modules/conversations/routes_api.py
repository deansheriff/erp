"""Customer conversations for the phone app (ADR 0042, 19e): the list, a chat with its
reply box, WhatsApp's templates, assigning and resolving, and the customer. The same
services as the web do the work, so the same rules apply: who sees which chat, replying
under your own Chatwoot name, and the 24-hour window. A chat's photos and files come from
the web's address (`/conversations/{chat}/files/…`) with the phone's token."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.authz.declarations import requires, requires_login
from app.core.db import get_db
from app.core.errors import ValidationFailed
from app.files.web import ReceivedUpload, upload_body
from app.identity.schemas import Actor
from app.modules.conversations import chats, common, customer, replies, whatsapp
from app.web.access import require_actor

api = APIRouter(prefix="/api/v1/conversations", tags=["conversations"])

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
ReplyUpload = Annotated[ReceivedUpload, Depends(upload_body(replies.MAX_FILE))]


# ------------------------------------------------------------------ the list


@api.get("/summary")
@requires_login
def summary(db: Db, actor: CurrentActor) -> dict[str, Any]:
    """Whether the Chat tab shows customers, and how many wait for this person."""
    if not common.can_read(db, actor.user_id):
        return {"can_read": False, "waiting": 0}
    return {"can_read": True, "waiting": chats.waiting(db, actor)}


@api.get("")
@requires_login
def listing(
    db: Db,
    actor: CurrentActor,
    tab: str = "open",
    q: str = "",
    branch: str = "",
    channel: str = "",
    assigned: str = "anyone",
    page: str = "1",
) -> dict[str, Any]:
    f = chats.clean(tab, q, branch=branch, channel=channel, assigned=assigned, page=page)
    found = chats.listing(db, actor, f)
    return {
        "chats": [
            {
                "id": str(r.id),
                "name": r.name,
                "initials": r.initials,
                "channel": r.channel,
                "channel_label": r.channel_label,
                "preview": r.preview,
                "when": r.when,
                "unread": r.unread,
                "branch": r.branch,
                "assignee": r.assignee,
                "mine": r.mine,
                "status": r.status,
            }
            for r in found.rows
        ],
        "counts": found.counts,
        "more": found.more,
        "branches": [{"id": str(b), "name": n} for b, n in found.branches],
        "channels": [{"key": c, "label": label} for c, label in found.channels],
        "set_up": bool(common.shown_inbox_ids(db)),
    }


# ------------------------------------------------------------------ one chat


def _bubble(chat_id: uuid.UUID, b: chats.Bubble) -> dict[str, Any]:
    return {
        "id": str(b.id),
        "kind": b.kind,
        "sender": b.sender,
        "content": b.content,
        "time": b.time,
        "day": b.day,
        "failed": b.failed,
        "files": [
            {
                "url": f"/conversations/{chat_id}/files/{b.id}/{f['n']}",
                "type": str(f.get("type") or "file"),
                "name": str(f.get("name") or "File"),
            }
            for f in b.files
        ],
    }


def _chat(
    db: Session, actor: Actor, chat_id: uuid.UUID, seen: str = "", warning: str | None = None
) -> dict[str, Any]:
    """The chat as it is now, or only that nothing changed since `seen`."""
    chat = chats.chat(db, actor, chat_id)
    box = replies.box(db, actor, chat_id)
    version = f"{chats.version(chat)}{'-closed' if box.window_closed else ''}"
    if seen == version:
        return {"changed": False, "version": version}
    return {
        "changed": True,
        "version": version,
        "id": str(chat.id),
        "name": chat.name,
        "channel": chat.channel,
        "channel_label": chat.channel_label,
        "status": chat.status,
        "status_label": chat.status_label,
        "branch": chat.branch,
        "assignee": chat.assignee,
        "messages": [_bubble(chat.id, b) for b in chat.bubbles],
        "earlier": chat.earlier,
        "warning": warning,
        "reply": {
            "may_reply": box.may_reply,
            "has_token": box.has_token,
            "sender": box.sender,
            "window_closed": box.window_closed,
            "bot_answering": box.bot_answering,
            # Pending on the bot's inbox hands the chat back to it.
            "bot_inbox": box.bot_inbox,
            "resolved": box.resolved,
            "max_length": replies.MAX_LENGTH,
            "assignee_id": str(box.assignee_user) if box.assignee_user else None,
            "people": [
                {"id": str(p.user_id), "name": p.name, "me": p.user_id == actor.user_id}
                for p in box.people
            ],
        },
    }


@api.get("/{chat_id}")
@requires_login
def chat(db: Db, actor: CurrentActor, chat_id: uuid.UUID, seen: str = "") -> dict[str, Any]:
    """An open chat asks again every few seconds with the `version` it has as `seen`."""
    return _chat(db, actor, chat_id, seen)


@api.post("/{chat_id}/reply")
@requires("conversations.chat.reply")
def reply(db: Db, actor: CurrentActor, chat_id: uuid.UUID, upload: ReplyUpload) -> dict[str, Any]:
    """Multipart: `content`, `mode` (reply or note), and optionally one file."""
    if upload.errors:
        raise ValidationFailed(field_errors={"file": next(iter(upload.errors.values()))})
    file = replies.Upload(upload.filename, upload.data) if upload.data else None
    private = upload.fields.get("mode") == "note"
    content = upload.fields.get("content", "")
    warning = replies.send(db, actor, chat_id, content, private=private, upload=file)
    return _chat(db, actor, chat_id, warning=warning)


def _pieces(template: whatsapp.Template, part: str) -> list[dict[str, str | None]]:
    """The text cut at its blanks, so the phone shows the finished message as it's typed."""
    return [
        {"text": text, "field": blank.field if blank else None}
        for text, blank in template.pieces(part)
    ]


@api.get("/{chat_id}/templates")
@requires("conversations.chat.reply")
def templates(db: Db, actor: CurrentActor, chat_id: uuid.UUID) -> dict[str, Any]:
    return {
        "templates": [
            {
                "id": str(t.id),
                "title": t.title,
                "category": t.category,
                "language": t.language,
                "body": t.body,
                "header": _pieces(t, "header"),
                "pieces": _pieces(t, "body"),
                "footer": t.footer,
                "buttons": t.buttons,
                "blanks": [
                    {
                        "field": b.field,
                        "label": b.label,
                        "example": b.example,
                        "around": b.around,
                    }
                    for b in t.blanks
                ],
            }
            for t in replies.templates(db, actor, chat_id)
        ]
    }


class TemplateReply(BaseModel):
    template_id: uuid.UUID
    values: dict[str, str] = Field(default_factory=dict, max_length=60)


@api.post("/{chat_id}/template")
@requires("conversations.chat.reply")
def send_template(
    db: Db, actor: CurrentActor, chat_id: uuid.UUID, body: TemplateReply
) -> dict[str, Any]:
    warning = replies.send_template(db, actor, chat_id, body.template_id, body.values)
    return _chat(db, actor, chat_id, warning=warning)


class Assign(BaseModel):
    user_id: uuid.UUID | None = None


@api.post("/{chat_id}/assign")
@requires("conversations.chat.reply")
def assign(db: Db, actor: CurrentActor, chat_id: uuid.UUID, body: Assign) -> dict[str, Any]:
    replies.assign(db, actor, chat_id, body.user_id)
    return _chat(db, actor, chat_id)


class Status(BaseModel):
    status: str = Field(max_length=10)


@api.post("/{chat_id}/status")
@requires("conversations.chat.reply")
def set_status(db: Db, actor: CurrentActor, chat_id: uuid.UUID, body: Status) -> dict[str, Any]:
    replies.set_status(db, actor, chat_id, body.status)
    return _chat(db, actor, chat_id)


class Token(BaseModel):
    token: str = Field(max_length=400)


@api.post("/{chat_id}/token")
@requires("conversations.chat.reply")
def save_token(db: Db, actor: CurrentActor, chat_id: uuid.UUID, body: Token) -> dict[str, Any]:
    """The person's own Chatwoot access token, checked with Chatwoot and kept encrypted."""
    replies.save_token(db, actor, body.token)
    return _chat(db, actor, chat_id)


# ------------------------------------------------------------------ the customer


def _line(line: customer.Line) -> dict[str, str]:
    return {
        "number": line.number,
        "total": str(line.total),
        "detail": line.detail,
        "tone": line.tone,
        "status": line.status,
    }


def _choice(c: customer.Choice) -> dict[str, str]:
    return {"id": str(c.id), "name": c.name, "code": c.code, "why": c.why}


def _panel(db: Session, actor: Actor, chat_id: uuid.UUID) -> dict[str, Any]:
    p = customer.panel(db, actor, chat_id)
    card = p.card
    return {
        "name": card.name,
        "initials": card.initials,
        "phone": card.phone,
        "email": card.email,
        "channel": card.channel,
        "channel_label": card.channel_label,
        "first_contact": card.first_contact.isoformat() if card.first_contact else None,
        "last_branch": card.last_branch,
        "linked": (
            {"name": p.linked.name, "code": p.linked.code, "how": p.linked.how}
            if p.linked
            else None
        ),
        "may_link": p.may_link,
        "suggestions": [_choice(c) for c in p.suggestions],
        "caution": p.caution,
        "orders": [_line(o) for o in p.orders],
        # None: this person may not see invoices.
        "invoices": None if p.invoices is None else [_line(i) for i in p.invoices],
        "owes": None if p.invoices is None else str(p.owes),
        "memory": {"facts": p.memory.facts, "chats": p.memory.chats} if p.memory else None,
    }


@api.get("/{chat_id}/customer")
@requires_login
def customer_panel(db: Db, actor: CurrentActor, chat_id: uuid.UUID) -> dict[str, Any]:
    return _panel(db, actor, chat_id)


@api.get("/{chat_id}/customer/search")
@requires("conversations.chat.reply")
def customer_search(db: Db, actor: CurrentActor, chat_id: uuid.UUID, q: str = "") -> dict[str, Any]:
    found = customer.search(db, actor, chat_id, q) if q.strip() else []
    return {"customers": [_choice(c) for c in found]}


class Link(BaseModel):
    customer_id: uuid.UUID


@api.post("/{chat_id}/customer/link")
@requires("conversations.chat.reply")
def link_customer(db: Db, actor: CurrentActor, chat_id: uuid.UUID, body: Link) -> dict[str, Any]:
    customer.link(db, actor, chat_id, body.customer_id)
    return _panel(db, actor, chat_id)


@api.post("/{chat_id}/customer/unlink")
@requires("conversations.chat.reply")
def unlink_customer(db: Db, actor: CurrentActor, chat_id: uuid.UUID) -> dict[str, Any]:
    customer.remove_link(db, actor, chat_id)
    return _panel(db, actor, chat_id)


class NewCustomer(BaseModel):
    name: str = Field(default="", max_length=200)
    phone: str = Field(default="", max_length=60)
    email: str = Field(default="", max_length=254)


@api.post("/{chat_id}/customer/add")
@requires("conversations.chat.reply")
def add_customer(
    db: Db, actor: CurrentActor, chat_id: uuid.UUID, body: NewCustomer
) -> dict[str, Any]:
    customer.add(db, actor, chat_id, name=body.name, phone=body.phone, email=body.email)
    return _panel(db, actor, chat_id)
