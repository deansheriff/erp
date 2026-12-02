"""The policy assistant for the phone app (Phase 14f, ADR 0036): ask a question about the
organisation's policies and read the answer with its checked quotes, as on the web."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.authz.declarations import requires
from app.core.db import get_db
from app.core.errors import NotFound
from app.identity.schemas import Actor
from app.modules.assistant import common, features, history, library
from app.modules.assistant.models import AssistantRequest
from app.web.access import require_actor

api = APIRouter(prefix="/api/v1/assistant", tags=["assistant"])

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]


def _answer(row: AssistantRequest) -> dict[str, Any]:
    reply = row.reply or {}
    return {
        "id": str(row.id),
        "question": row.title,
        "status": row.status,  # ok, unverified or refused
        "created_at": row.created_at.isoformat(),
        "answer": reply.get("answer", ""),
        "found": reply.get("found", True),
        "message": reply.get("message"),
        "citations": [
            {"label": c.get("label"), "quote": c.get("quote"), "link": c.get("link")}
            for c in reply.get("citations", [])
        ],
        "dropped": reply.get("dropped", 0),
    }


@api.get("")
@requires("assistant.policy.ask")
def overview(db: Db, actor: CurrentActor) -> dict[str, Any]:
    """Whether it can answer now, this month's use, and my recent questions."""
    return {
        "unavailable": common.available(db, "policy"),
        "used": common.used_this_month(db, actor.user_id),
        "cap": common.settings(db).monthly_cap,
        "policies": sum(1 for r in library.library(db, actor) if r.current),
        "recent": [
            {"id": str(r.id), "question": r.title, "created_at": r.created_at.isoformat()}
            for r in history.mine(db, actor, feature="policy", limit=20)
        ],
    }


class Question(BaseModel):
    question: str = Field(max_length=2000)


@api.post("")
@requires("assistant.policy.ask")
def ask(db: Db, actor: CurrentActor, body: Question) -> dict[str, Any]:
    """The answer, or `found: false` when no policy covers the question (nothing is sent
    to the provider then)."""
    request_id = features.ask_policy(db, actor, body.question)
    if request_id is None:
        return {"id": None, "found": False, "question": body.question}
    return _answer(history.get(db, actor, request_id))


@api.get("/{request_id}")
@requires("assistant.policy.ask")
def answer(db: Db, actor: CurrentActor, request_id: uuid.UUID) -> dict[str, Any]:
    row = history.get(db, actor, request_id)
    if row.feature != "policy":
        raise NotFound()
    return _answer(row)
