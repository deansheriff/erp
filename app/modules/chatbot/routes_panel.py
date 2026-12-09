"""The chat bot's panel inside Chatwoot (ADR 0038, 16d). The page and its script are
public: Chatwoot frames them, and they carry no data. Everything else needs the panel's
bearer token (and, to change anything, its CSRF header), checked in `panel.actor_for`.
Only this page may be framed, and only by Chatwoot's browser address."""

from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from sqlalchemy.orm import Session

from app.authz.declarations import public, screen
from app.core.db import get_db
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.schemas import Actor
from app.modules.assistant import service as assistant
from app.modules.chatbot import common, panel, spend
from app.web.forms import all_fields
from app.web.middleware import CONTENT_SECURITY_POLICY
from app.web.templating import templates

router = APIRouter(include_in_schema=False)
Db = Annotated[Session, Depends(get_db)]
Fields = Annotated[dict[str, str], Depends(all_fields)]
SCRIPT = Path(__file__).parent / "static" / "panel.js"
LANGUAGES = {"en": "English", "pcm": "Pidgin", "yo": "Yoruba"}


def _origin(url: str | None) -> str | None:
    parts = urlsplit(url or "")
    return (
        f"{parts.scheme}://{parts.netloc}"
        if parts.scheme in ("http", "https") and parts.netloc
        else None
    )


def _problem(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _bearer(request: Request) -> str:
    value = request.headers.get("authorization") or ""
    return value[7:].strip() if value.lower().startswith("bearer ") else ""


def _actor(db: Session, request: Request, *, writing: bool) -> Actor:
    return panel.actor_for(
        db, _bearer(request), request.headers.get("x-panel-csrf"), writing=writing
    )


@router.get("/chatbot/panel/", response_class=HTMLResponse)
@public
@screen("chatbot.panel")
def panel_page(request: Request, db: Db) -> HTMLResponse:
    """The page Chatwoot frames. It links itself to a person, then loads conversations."""
    row = common.settings(db)
    origin = _origin(row.chatwoot_public_url or row.chatwoot_url)
    response = templates.TemplateResponse(
        request,
        "chatbot/panel.html",
        {
            "chatwoot_origin": origin or "",
            "page_title": "Restaurant bot",
            "connected": bool(origin),
        },
    )
    ancestors = f"frame-ancestors {origin}" if origin else "frame-ancestors 'none'"
    response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY.replace(
        "frame-ancestors 'none'", ancestors
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/chatbot/panel/panel.js")
@public
def panel_script() -> Response:
    return Response(
        SCRIPT.read_text(encoding="utf-8"),
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache"},
    )


@router.post("/chatbot/panel/api/link")
@public
def new_link(request: Request, db: Db) -> JSONResponse:
    try:
        with db.begin_nested():
            link = panel.new_link(db)
    except Conflict as exc:
        return _problem(429, exc.message)
    return JSONResponse(
        {
            "nonce": link.nonce,
            "code": link.code,
            "expires_at": link.expires_at.isoformat(),
            "link_url": str(request.base_url).rstrip("/") + f"/chatbot/panel-link?code={link.code}",
        }
    )


@router.post("/chatbot/panel/api/claim")
@public
def claim(request: Request, db: Db, f: Fields) -> JSONResponse:
    try:
        with db.begin_nested():
            got = panel.claim(db, f.get("nonce", ""), request.headers.get("user-agent"))
    except NotFound:
        return _problem(410, "That code has expired or been used. Ask for a new one.")
    if got is None:
        return JSONResponse({"waiting": True}, status_code=202)
    return JSONResponse({"token": got.token, "csrf": got.csrf})


@router.post("/chatbot/panel/api/logout")
@public
def logout(request: Request, db: Db) -> Response:
    panel.sign_out_token(db, _bearer(request))
    return Response(status_code=204)


def _view(
    request: Request,
    db: Session,
    actor: Actor,
    conversation_id: int,
    *,
    notice: str | None = None,
    errors: dict[str, str] | None = None,
    draft: str = "",
    contact_name: str = "",
    status: int = 200,
) -> HTMLResponse:
    context: dict[str, Any] = {
        "v": panel.view(db, actor, conversation_id, contact_name),
        "languages": LANGUAGES,
        "notice": notice,
        "errors": errors or {},
        "draft": draft,
        "page_title": "Restaurant bot",
    }
    return templates.TemplateResponse(
        request, "chatbot/_panel_view.html", context, status_code=status
    )


@router.get("/chatbot/panel/api/conversations/{conversation_id:int}", response_class=HTMLResponse)
@public
@screen("chatbot.panel")
def conversation(request: Request, db: Db, conversation_id: int, contact: str = "") -> Response:
    try:
        actor = _actor(db, request, writing=False)
        return _view(request, db, actor, conversation_id, contact_name=contact[:255])
    except PermissionDenied as exc:
        return _problem(401 if "panel" in exc.message.lower() else 403, exc.message)
    except Conflict as exc:
        return _problem(409, exc.message)


@router.post("/chatbot/panel/api/conversations/{conversation_id:int}/draft")
@public
def make_draft(request: Request, db: Db, conversation_id: int) -> JSONResponse:
    try:
        actor = _actor(db, request, writing=True)
        with db.begin_nested():
            text = panel.draft(db, actor, conversation_id)
    except PermissionDenied as exc:
        return _problem(401, exc.message)
    except spend.CapReached:
        return _problem(409, "Today's AI spend cap is reached: write the reply yourself.")
    except (Conflict, assistant.ProviderError) as exc:
        return _problem(409, exc.message)
    if not text:
        return _problem(409, "The knowledge and tools don't cover this, so there's no draft.")
    return JSONResponse({"draft": text})


@router.post("/chatbot/panel/api/conversations/{conversation_id:int}/translate")
@public
def translate(request: Request, db: Db, conversation_id: int, f: Fields) -> JSONResponse:
    try:
        actor = _actor(db, request, writing=True)
        with db.begin_nested():
            text = panel.translate(
                db, actor, conversation_id, f.get("text", ""), f.get("target", "")
            )
    except PermissionDenied as exc:
        return _problem(401, exc.message)
    except ValidationFailed as exc:
        return _problem(422, next(iter((exc.field_errors or {}).values()), exc.message))
    except spend.CapReached:
        return _problem(409, "Today's AI spend cap is reached.")
    except (Conflict, assistant.ProviderError) as exc:
        return _problem(409, exc.message)
    return JSONResponse({"translation": text})


ACTIONS = {"take-over", "return", "send", "note", "memory"}
NOTICES = {
    "take-over": "You've taken over. The bot stays quiet.",
    "return": "Returned to the bot. It answers the next message.",
    "send": "Sent to the customer, as you.",
    "note": "Note added.",
    "memory": "Memory saved.",
}


@router.post(
    "/chatbot/panel/api/conversations/{conversation_id:int}/{action}", response_class=HTMLResponse
)
@public
@screen("chatbot.panel")
def act(request: Request, db: Db, conversation_id: int, action: str, f: Fields) -> Response:
    """take-over, return, send, note or memory; answers with the refreshed panel."""
    if action not in ACTIONS:
        raise NotFound()
    try:
        actor = _actor(db, request, writing=True)
    except PermissionDenied as exc:
        return _problem(401, exc.message)
    try:
        with db.begin_nested():
            if action == "take-over":
                panel.set_status(db, actor, conversation_id, "open")
            elif action == "return":
                panel.set_status(db, actor, conversation_id, "pending")
            elif action in ("send", "note"):
                panel.send(
                    db, actor, conversation_id, f.get("content", ""), private=action == "note"
                )
            else:
                panel.save_memory(db, actor, conversation_id, f)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        errors = getattr(exc, "field_errors", None) or {"form": exc.message}
        try:
            return _view(
                request,
                db,
                actor,
                conversation_id,
                errors=errors,
                draft=f.get("content", ""),
                status=422,
            )
        except (PermissionDenied, Conflict):
            return _problem(403, exc.message)
    return _view(request, db, actor, conversation_id, notice=NOTICES[action])
