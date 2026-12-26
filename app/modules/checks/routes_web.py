"""Checks web routes (ADR 0043): the warnings, one warning (explain, decide, reopen), and
the settings."""

import uuid
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.authz.declarations import requires, requires_login, screen
from app.core.db import get_db
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.schemas import Actor
from app.modules.checks import common, explain, review, setup, sweep
from app.web.access import require_actor
from app.web.forms import all_fields
from app.web.shell import build_shell
from app.web.templating import templates

router = APIRouter(include_in_schema=False)

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
Fields = Annotated[dict[str, str], Depends(all_fields)]
Problem = ValidationFailed | Conflict | PermissionDenied
NOTICES = {
    "fine": "Marked as fine.",
    "problem": "Marked as a real problem.",
    "reopened": "Reopened.",
    "saved": "Saved.",
    "on": "Checks are on. The first warnings can take a few minutes to appear.",
    "off": "Checks are off. Warnings already found stay here.",
}


def _render(
    request: Request, template: str, context: dict[str, Any], status: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(request, template, context, status_code=status)


def _errors(exc: Problem) -> dict[str, str]:
    return getattr(exc, "field_errors", None) or {"form": exc.message}


def _see_other(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _shell(db: Session, actor: Actor, section: str, *crumbs: str) -> Any:
    return build_shell(
        db, actor, active_module="checks", active_section=section, crumbs=["Checks", *crumbs]
    )


# ------------------------------------------------------------------ warnings


@router.get("/checks", response_class=HTMLResponse)
@requires_login  # reviewers, and managers for their own projects (review._seen)
@screen("checks.list")
def warnings_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    tab: str = "open",
    check: str = "",
    q: str = "",
    page: int = 1,
) -> HTMLResponse:
    tab = tab if tab in common.STATUS_LABELS else "open"
    found = review.listing(db, actor, status=tab, check=check, q=q[:100], page=page)
    filters = {k: v for k, v in (("check", check), ("q", q)) if v}
    context = {
        "shell": _shell(db, actor, "Warnings"),
        "found": found,
        "tab": tab,
        "tabs": [
            (key, label, found.counts[key], f"/checks?{urlencode({'tab': key, **filters})}")
            for key, label in common.STATUS_LABELS.items()
        ],
        "checks": [(c, common.LABELS[c]) for c in common.reviewable(db, actor)],
        "check": check,
        "q": q,
        "pager": f"/checks?{urlencode({'tab': tab, **filters})}&page=",
        "enabled": common.settings(db).enabled,
        "can_set": common.can(db, actor, common.SETTINGS),
        "page_title": "Checks",
    }
    return _render(request, "checks/list.html", context)


def _warning_context(
    db: Session, actor: Actor, warning_id: uuid.UUID, **extra: Any
) -> dict[str, Any]:
    view = review.get(db, actor, warning_id)
    decided = view.warning.decided_at
    return {
        "shell": _shell(db, actor, "Warnings", view.label),
        "v": view,
        "w": view.warning,
        "decided": common.when(decided) if decided else None,
        "status_label": common.STATUS_LABELS[view.warning.status],
        "status_tone": common.STATUS_TONES[view.warning.status],
        "own_entry": review.OWN_ENTRY,
        "explain_off": explain.problem(db),
        "values": {},
        "errors": {},
        "notice": None,
        "page_title": view.label,
        **extra,
    }


@router.get("/checks/{warning_id:uuid}", response_class=HTMLResponse)
@requires_login
@screen("checks.warning")
def warning_page(
    request: Request, db: Db, actor: CurrentActor, warning_id: uuid.UUID, notice: str = ""
) -> HTMLResponse:
    context = _warning_context(db, actor, warning_id, notice=NOTICES.get(notice))
    return _render(request, "checks/warning.html", context)


def _act(db: Session, actor: Actor, warning_id: uuid.UUID, action: str, f: dict[str, str]) -> str:
    here = f"/checks/{warning_id}"
    if action == "decide":
        decision = f.get("decision", "")
        review.decide(db, actor, warning_id, decision=decision, note=f.get("note", ""))
        return f"{here}?notice={decision}"
    if action == "reopen":
        review.reopen(db, actor, warning_id)
        return f"{here}?notice=reopened"
    if action == "explain":
        explain.explain(db, actor, warning_id)
        return f"{here}#explain"
    raise NotFound()


@router.post("/checks/{warning_id:uuid}/{action}", response_class=HTMLResponse)
@requires_login
@screen("checks.warning")
def warning_action(
    request: Request, db: Db, actor: CurrentActor, warning_id: uuid.UUID, action: str, f: Fields
) -> Response:
    """decide, reopen or explain."""
    try:
        with db.begin_nested():
            target = _act(db, actor, warning_id, action, f)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        errors = _errors(exc)
        if action == "explain":
            errors = {"explain": exc.message}
        context = _warning_context(db, actor, warning_id, values=f, errors=errors)
        return _render(request, "checks/warning.html", context, 422)
    return _see_other(target)


# ------------------------------------------------------------------ settings


def _tab(value: str) -> str:
    return value if value in setup.TABS else "money"


def _settings_context(db: Session, actor: Actor, tab: str, **extra: Any) -> dict[str, Any]:
    row = common.settings(db)
    return {
        "shell": _shell(db, actor, "Settings", "Settings"),
        "s": row,
        "since": common.day(row.since) if row.enabled and row.since else None,
        "tab": tab,
        "tabs": setup.TABS,
        "values": setup.as_form(db, row),
        "labels": common.LABELS,
        "errors": {},
        "notice": None,
        "page_title": "Check settings",
        **extra,
    }


@router.get("/checks/settings", response_class=HTMLResponse)
@requires("checks.settings.manage")
@screen("checks.settings")
def settings_page(
    request: Request, db: Db, actor: CurrentActor, notice: str = "", tab: str = "money"
) -> HTMLResponse:
    context = _settings_context(db, actor, _tab(tab), notice=NOTICES.get(notice))
    return _render(request, "checks/settings.html", context)


@router.post("/checks/settings", response_class=HTMLResponse)
@requires("checks.settings.manage")
@screen("checks.settings")
def save_settings(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    tab = _tab(f.get("tab", ""))
    try:
        with db.begin_nested():
            notice = setup.save(db, actor, f, tab=tab)
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _settings_context(db, actor, tab, values=f, errors=_errors(exc))
        return _render(request, "checks/settings.html", context, 422)
    if f.get("enabled"):
        sweep.request_look(full=True)
    return _see_other(f"/checks/settings?tab={tab}&notice={notice}")
