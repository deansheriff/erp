"""Chat for the phone app (Phase 14f, ADR 0036): conversations, messages with mentions,
reactions, pins, attachments and read receipts, new direct messages and groups, and a
conversation's details. The chat services do the work and keep the same rules as the
web; `/ws/chat` (with the device token) tells the app when to fetch again."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.authz.declarations import requires
from app.core.db import get_db
from app.core.errors import NotFound, ValidationFailed
from app.files import service as files
from app.files.web import ReceivedUpload, upload_body
from app.identity.schemas import Actor
from app.modules.chat import common, conversations, messages, service
from app.modules.chat.files import CHAT_ATTACHMENT
from app.modules.chat.models import BODY_LIMIT, REACTIONS
from app.web.access import require_actor

api = APIRouter(prefix="/api/v1/chat", tags=["chat"])

USE = common.USE
Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
MessageUpload = Annotated[ReceivedUpload, Depends(upload_body(CHAT_ATTACHMENT.max_bytes))]


def _message(v: messages.MessageView) -> dict[str, Any]:
    m = v.message
    deleted = m.deleted_at is not None
    return {
        "id": str(m.id),
        "sender": v.sender,
        "sender_id": str(m.sender_id) if m.sender_id else None,
        "mine": v.mine,
        "body": "" if deleted else m.body,
        "segments": [{"text": s.text, "mention": s.mention, "me": s.me} for s in v.segments],
        "created_at": m.created_at.isoformat(),
        "edited": m.edited_at is not None,
        "deleted": deleted,
        "attachments": [
            {"url": f"/files/{a.file_id}", "name": a.name, "size_bytes": a.size_bytes}
            for a in v.attachments
        ],
        "reactions": [
            {"emoji": r.emoji, "count": r.count, "mine": r.mine, "names": r.names}
            for r in v.reactions
        ],
        "pinned_by": v.pinned_by,
        "can_edit": v.can_edit,
        "can_delete": v.can_delete,
        "mentions_me": v.mentions_me,
        "card": None if deleted else m.card,  # from an AI agent (ADR 0041 18d)
    }


@api.get("")
@requires(USE)
def conversation_list(db: Db, actor: CurrentActor) -> dict[str, Any]:
    rows = conversations.list_for(db, actor)
    return {
        "conversations": [
            {
                "id": str(r.conversation.id),
                "kind": r.conversation.kind,
                "title": r.title,
                "unread": r.unread,
                "preview": r.preview,
                "last_at": r.last_at.isoformat() if r.last_at else None,
                "read_only": r.conversation.read_only,
            }
            for r in rows
        ],
        "unread": sum(r.unread for r in rows),
        "reactions": list(REACTIONS),
    }


@api.get("/people")
@requires(USE)
def people(db: Db, actor: CurrentActor) -> dict[str, Any]:
    """Who can be messaged or added to a group."""
    return {
        "people": [
            {"user_id": str(u), "name": n, "email": e}
            for u, n, e in conversations.people(db, actor)
        ],
        # AI agents this person may message (ADR 0041 18d): direct messages only.
        "agents": [
            {"user_id": str(u), "name": n, "job": j} for u, n, j in service.listed_bots(db, actor)
        ],
    }


class Direct(BaseModel):
    user_id: str = Field(max_length=64)


class Group(BaseModel):
    title: str = Field(default="", max_length=conversations.TITLE_LIMIT)
    member_ids: list[str] = Field(default_factory=list, max_length=200)


@api.post("/direct")
@requires(USE)
def open_direct(db: Db, actor: CurrentActor, body: Direct) -> dict[str, str]:
    """The direct conversation with someone, started the first time."""
    return {"id": str(conversations.open_direct(db, actor, body.user_id))}


@api.post("/groups")
@requires(USE)
def create_group(db: Db, actor: CurrentActor, body: Group) -> dict[str, str]:
    return {"id": str(conversations.create_group(db, actor, body.title, body.member_ids))}


@api.get("/{conversation_id}/messages")
@requires(USE)
def message_page(
    db: Db,
    actor: CurrentActor,
    conversation_id: uuid.UUID,
    before: uuid.UUID | None = None,
    after: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Up to 50 messages, oldest first: the latest, or those before or after one."""
    found = messages.page(db, actor, conversation_id, before=before, after=after)
    seen = messages.receipt(db, actor, conversation_id)
    return {
        "messages": [_message(v) for v in found.messages],
        "more_before": found.more_before,
        "read_only": found.access.conversation.read_only,
        "receipt": (
            {
                "names": seen.names,
                "count": seen.count,
                "of": seen.of,
                "show_names": seen.show_names,
                "mine": seen.mine,
            }
            if seen
            else None
        ),
    }


@api.post("/{conversation_id}/messages")
@requires(USE)
def send(
    db: Db, actor: CurrentActor, conversation_id: uuid.UUID, upload: MessageUpload
) -> dict[str, Any]:
    """Multipart: `body`, and optionally one file."""
    if upload.errors:
        raise ValidationFailed(field_errors={"file": next(iter(upload.errors.values()))})
    attached = (
        messages.Upload(upload.filename, upload.content_type, upload.data) if upload.data else None
    )
    message_id = messages.send(db, actor, conversation_id, upload.fields.get("body", ""), attached)
    if attached:
        files.request_scan()
    return _message(messages.one(db, actor, conversation_id, message_id))


class Change(BaseModel):
    body: str = Field(default="", max_length=BODY_LIMIT)
    emoji: str = Field(default="", max_length=16)


@api.post("/{conversation_id}/messages/{message_id}/{action}")
@requires(USE)
def message_action(
    db: Db,
    actor: CurrentActor,
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    action: str,
    body: Change,
) -> dict[str, Any]:
    """`react` (toggle `emoji`), `edit` (`body`), `delete` or `pin` (toggle)."""
    if action == "react":
        messages.react(db, actor, conversation_id, message_id, body.emoji)
    elif action == "edit":
        messages.edit(db, actor, conversation_id, message_id, body.body)
    elif action == "delete":
        messages.delete_message(db, actor, conversation_id, message_id)
    elif action == "pin":
        messages.pin(db, actor, conversation_id, message_id)
    else:
        raise NotFound()
    return _message(messages.one(db, actor, conversation_id, message_id))


@api.post("/{conversation_id}/read")
@requires(USE)
def mark_read(db: Db, actor: CurrentActor, conversation_id: uuid.UUID) -> dict[str, str]:
    messages.mark_read(db, actor, conversation_id)
    return {"status": "read"}


@api.get("/{conversation_id}")
@requires(USE)
def details(db: Db, actor: CurrentActor, conversation_id: uuid.UUID) -> dict[str, Any]:
    """Members, pinned messages and files, and what the person may change."""
    d = conversations.details(db, actor, conversation_id)
    conversation = d.access.conversation
    return {
        "id": str(conversation.id),
        "kind": conversation.kind,
        "title": d.title,
        "read_only": conversation.read_only,
        "is_admin": d.is_admin,
        "members": [{"user_id": str(m.user_id), "name": m.name, "role": m.role} for m in d.members],
        "moderators": d.moderators,
        "pins": [
            {
                "message_id": str(m.id),
                "sender": name,
                "body": m.body,
                "pinned_at": p.pinned_at.isoformat(),
            }
            for p, m, name in d.pins
        ],
        "files": [
            {
                "url": f"/files/{a.file_id}",
                "name": a.name,
                "size_bytes": a.size_bytes,
                "sender": name,
                "sent_at": m.created_at.isoformat(),
            }
            for a, m, name in d.files
        ],
    }


class DetailsChange(BaseModel):
    title: str = Field(default="", max_length=conversations.TITLE_LIMIT)
    user_ids: list[str] = Field(default_factory=list, max_length=200)
    user_id: str = Field(default="", max_length=64)


@api.post("/{conversation_id}/{action}")
@requires(USE)
def details_action(
    db: Db, actor: CurrentActor, conversation_id: uuid.UUID, action: str, body: DetailsChange
) -> dict[str, Any]:
    """`rename` (`title`), `add` (`user_ids`), `remove` or `admin` (`user_id`), `leave`."""
    if action == "rename":
        conversations.set_title(db, actor, conversation_id, body.title)
    elif action == "add":
        conversations.add_members(db, actor, conversation_id, body.user_ids)
    elif action == "remove":
        conversations.remove_member(db, actor, conversation_id, body.user_id)
    elif action == "admin":
        conversations.make_admin(db, actor, conversation_id, body.user_id)
    elif action == "leave":
        conversations.leave(db, actor, conversation_id)
        return {"status": "left"}
    else:
        raise NotFound()
    return {"status": action}
