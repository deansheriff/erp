"""JSON API for identity, version 1.

Callable with a browser session, an API key (`Authorization: Bearer kx_…`) or the phone
app's device token (`Authorization: Bearer kxd_…`, ADR 0036). The phone app signs in
here with the same email, password and two-step verification as the web.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.authz.declarations import pending_login, public, requires_login
from app.core.db import get_db
from app.core.errors import ValidationFailed
from app.files import service as files
from app.identity import service as identity
from app.identity.schemas import Actor
from app.org import service as org
from app.web.access import client_ip, require_actor

router = APIRouter(prefix="/api/v1", tags=["identity"])

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]


class SignIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1000)
    device_name: str = Field(default="Phone", max_length=100)


class TwoStep(BaseModel):
    code: str = Field(max_length=64)
    recovery: bool = False


class PushToken(BaseModel):
    token: str | None = Field(default=None, max_length=200)


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


@router.get("/organisation")
@public
def organisation(db: Db) -> dict[str, Any]:
    """The name shown on the app's sign-in screen."""
    row = org.get_organization(db)
    return {"name": row.display_name if row else "Kxmeleon"}


@router.get("/organisation/logo", response_model=None)
@public
def organisation_logo(db: Db) -> Response:
    """The organisation's logo for the app's sign-in screen (404 without one; the app
    shows the initials instead)."""
    org_id = org.organization_id(db)
    logo = (
        files.open_public_image(db, purpose_key="organization_logo", entity_id=str(org_id))
        if org_id
        else None
    )
    if logo is None:
        return _error(404, "not_found", "No logo.")
    headers = {
        "Content-Length": str(logo.size),
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "public, max-age=3600",
    }
    return StreamingResponse(logo.chunks, media_type=logo.mime, headers=headers)


@router.post("/auth/sign-in", response_model=None)
@public
def sign_in(request: Request, db: Db, body: SignIn) -> dict[str, Any] | JSONResponse:
    result = identity.authenticate(db, body.email, body.password, ip=client_ip(request))
    if result.status == "locked":
        return _error(
            423,
            "locked",
            f"Too many attempts. Your account is locked for {result.locked_minutes} minutes.",
        )
    if result.status == "rate_limited":
        return _error(429, "rate_limited", "Too many sign-in attempts. Wait a few minutes.")
    if result.status != "ok" or result.user_id is None:
        return _error(401, "invalid_credentials", "That email and password don't match.")
    actor = identity.actor_for_user(db, result.user_id)
    if actor is None:
        return _error(401, "invalid_credentials", "That email and password don't match.")
    if actor.mfa_required and not actor.mfa_enabled:
        return _error(
            403,
            "two_step_setup_required",
            "Your role needs two-step verification. Set it up on the web first, then sign in.",
        )
    needs_two_step = identity.session_needs_mfa(db, result.user_id)
    token = identity.create_device_session(
        db,
        result.user_id,
        device_name=body.device_name,
        mfa_satisfied=not needs_two_step,
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    return {"status": "two_step_required" if needs_two_step else "signed_in", "token": token}


@router.post("/auth/two-step")
@pending_login
def two_step(db: Db, actor: CurrentActor, body: TwoStep) -> dict[str, str]:
    ok = (
        identity.verify_recovery_code(db, actor, body.code)
        if body.recovery
        else identity.verify_mfa(db, actor, body.code)
    )
    if not ok:
        message = (
            "That recovery code isn't valid or was already used."
            if body.recovery
            else "That code didn't work. Enter the newest 6-digit code from your app."
        )
        raise ValidationFailed(field_errors={"code": message})
    return {"status": "signed_in"}


@router.post("/auth/sign-out")
@pending_login
def sign_out(db: Db, actor: CurrentActor) -> dict[str, str]:
    identity.logout(db, actor)
    return {"status": "signed_out"}


@router.get("/me")
@requires_login
def me(actor: CurrentActor) -> dict[str, str]:
    """Who am I? Useful to check an API key or device token works."""
    return {
        "id": str(actor.user_id),
        "email": actor.email,
        "full_name": actor.full_name,
        "authenticated_with": actor.via,
    }


@router.get("/me/sessions")
@requires_login
def my_sessions(db: Db, actor: CurrentActor) -> dict[str, Any]:
    overview = identity.security_overview(db, actor)
    return {
        "two_step_enabled": overview.mfa_enabled_at is not None,
        "sessions": [
            {
                "id": str(s.id),
                "name": s.browser,
                "kind": s.device,
                "last_seen_at": s.last_seen_at.isoformat(),
                "current": s.is_current,
            }
            for s in overview.sessions
        ],
    }


@router.post("/me/sessions/{session_id}/revoke")
@requires_login
def revoke_session(db: Db, actor: CurrentActor, session_id: uuid.UUID) -> dict[str, str]:
    identity.revoke_my_session(db, actor, session_id)
    return {"status": "revoked"}


@router.post("/me/sessions/revoke-others")
@requires_login
def revoke_others(db: Db, actor: CurrentActor) -> dict[str, int]:
    return {"revoked": identity.revoke_other_sessions(db, actor)}


@router.put("/me/push-token")
@requires_login
def push_token(db: Db, actor: CurrentActor, body: PushToken) -> dict[str, str]:
    """The phone app registers its Expo push token (or clears it with null)."""
    identity.set_push_token(db, actor, body.token)
    return {"status": "saved"}
