"""Forecast web routes (ADR 0043, 20b): the reorder page, the cash forecast, and customers'
credit. Routes translate forms and render; the services do the work."""

import uuid
from typing import Annotated, Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.authz import engine
from app.authz.declarations import requires, screen
from app.core.db import get_db
from app.core.errors import Conflict, PermissionDenied, ValidationFailed
from app.identity.schemas import Actor
from app.modules.checks import service as checks
from app.modules.finance import service as finance
from app.modules.forecasts import cash, chart, common, customers, stock
from app.modules.inventory import service as inventory
from app.modules.procurement import service as procurement
from app.web.access import require_actor
from app.web.forms import all_fields
from app.web.shell import build_shell
from app.web.templating import templates

router = APIRouter(include_in_schema=False)

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
Fields = Annotated[dict[str, str], Depends(all_fields)]
PAGE = 50
TABS = {
    "all": "All",
    "over": "Over the limit",
    "late": "Paying late",
    "none": "No limit set",
}


def _render(
    request: Request, template: str, context: dict[str, Any], status: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(request, template, context, status_code=status)


def _errors(exc: ValidationFailed | Conflict | PermissionDenied) -> dict[str, str]:
    return getattr(exc, "field_errors", None) or {"form": exc.message}


def _see_other(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value) if value else None
    except ValueError:
        return None


# ------------------------------------------------------------------ reorder


def _reorder_context(
    db: Session, actor: Actor, warehouse: str, q: str, **extra: Any
) -> dict[str, Any]:
    found = stock.rows(db, warehouse=_uuid(warehouse), q=q)
    may_start = procurement.may_start(db, actor)
    picks = {
        r.key
        for r in found
        if may_start and not r.from_warehouse_id and not r.requested and r.quantity > 0
    }
    s = common.settings(db)
    return {
        "shell": build_shell(
            db,
            actor,
            active_module="inventory",
            active_section="Reorder",
            crumbs=["Inventory", "Reorder"],
        ),
        "rows": found,
        "picks": picks,
        "quantities": {},
        "warehouses": inventory.forecasts.warehouses(db),
        "warehouse": warehouse,
        "q": q,
        "s": s,
        "may_start": may_start,
        "may_move": bool(engine.check(db, actor.user_id, "inventory.stock.move")),
        "may_open": bool(engine.check(db, actor.user_id, "inventory.item.read")),
        "errors": {},
        "page_title": "Reorder",
        **extra,
    }


@router.get("/inventory/reorder", response_class=HTMLResponse)
@requires("forecasts.stock.read")
@screen("forecasts.reorder")
def reorder_page(
    request: Request, db: Db, actor: CurrentActor, warehouse: str = "", q: str = ""
) -> HTMLResponse:
    context = _reorder_context(db, actor, warehouse, q[:100])
    return _render(request, "forecasts/reorder.html", context)


@router.post("/inventory/reorder", response_class=HTMLResponse)
@requires("forecasts.stock.read")
@screen("forecasts.reorder")
def start_requisition(request: Request, db: Db, actor: CurrentActor, f: Fields) -> Response:
    """A draft purchase requisition from the ticked rows; the service checks who may."""
    picks = [key.removeprefix("pick-") for key in f if key.startswith("pick-")]
    try:
        with db.begin_nested():
            saved = stock.start_requisition(
                db, actor, [(key, f.get(f"quantity-{key}", "")) for key in picks]
            )
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _reorder_context(
            db,
            actor,
            f.get("warehouse", ""),
            f.get("q", ""),
            picks=set(picks),
            quantities={
                key.removeprefix("quantity-"): value
                for key, value in f.items()
                if key.startswith("quantity-")
            },
            errors=_errors(exc),
        )
        return _render(request, "forecasts/reorder.html", context, 422)
    return _see_other(f"/procurement/requisitions/{saved}?notice=saved")


# ------------------------------------------------------------------ cash


@router.get("/finance/cash-forecast", response_class=HTMLResponse)
@requires("forecasts.cash.read")
@screen("forecasts.cash")
def cash_page(request: Request, db: Db, actor: CurrentActor, tills: str = "") -> HTMLResponse:
    """`tills=off` leaves till sales and their restocking out of what's shown."""
    found = cash.forecast(db, tills=tills != "off")
    context = {
        "shell": build_shell(
            db,
            actor,
            active_module="finance",
            active_section="Cash forecast",
            crumbs=["Finance", "Cash forecast"],
        ),
        "f": found,
        "chart": chart.draw(found),
        "page_title": "Cash forecast",
    }
    return _render(request, "forecasts/cash.html", context)


# ------------------------------------------------------------------ customers' credit


def _in_tab(row: customers.Row, tab: str) -> bool:
    if tab == "over":
        return row.over is not None
    if tab == "late":
        return row.late is not None
    if tab == "none":
        return row.limit is None
    return True


def _credit_context(
    db: Session, actor: Actor, *, tab: str, q: str, page: int, **extra: Any
) -> dict[str, Any]:
    tab = tab if tab in TABS else "all"
    text = q.strip().casefold()
    every = [
        r
        for r in customers.rows(db)
        if not text or text in r.name.casefold() or text in r.code.casefold()
    ]
    found = sorted(
        (r for r in every if _in_tab(r, tab)),
        key=lambda r: (r.over is None, r.late is None, r.name.casefold()),
    )
    pages = max(1, -(-len(found) // PAGE))
    page = min(max(1, page), pages)
    filters = {"q": q} if q else {}
    return {
        "shell": build_shell(
            db,
            actor,
            active_module="finance",
            active_section="Customer credit",
            crumbs=["Finance", "Customer credit"],
        ),
        "rows": found[(page - 1) * PAGE : page * PAGE],
        "tab": tab,
        "tabs": [
            (
                key,
                label,
                sum(1 for r in every if _in_tab(r, key)),
                f"/finance/credit?{urlencode({'tab': key, **filters})}",
            )
            for key, label in TABS.items()
        ],
        "q": q,
        "here": f"/finance/credit?{urlencode({'tab': tab, **filters, 'page': page})}",
        "pager": f"/finance/credit?{urlencode({'tab': tab, **filters})}&page=",
        "page": page,
        "pages": pages,
        "s": common.settings(db),
        "may_open": bool(engine.check(db, actor.user_id, "finance.customer.read")),
        "edit": None,
        "typed": None,
        "errors": {},
        "notice": None,
        "page_title": "Customer credit",
        **extra,
    }


@router.get("/finance/credit", response_class=HTMLResponse)
@requires("finance.credit.manage")
@screen("forecasts.credit")
def credit_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    tab: str = "all",
    q: str = "",
    page: int = 1,
    edit: str = "",
    notice: str = "",
) -> HTMLResponse:
    context = _credit_context(
        db,
        actor,
        tab=tab,
        q=q[:100],
        page=page,
        edit=_uuid(edit),
        notice="Limit saved." if notice == "saved" else None,
    )
    return _render(request, "forecasts/credit.html", context)


@router.post("/finance/credit/{customer_id:uuid}", response_class=HTMLResponse)
@requires("finance.credit.manage")
@screen("forecasts.credit")
def save_limit(
    request: Request, db: Db, actor: CurrentActor, customer_id: uuid.UUID, f: Fields
) -> Response:
    """The limit typed, or the suggestion. Blank removes it."""
    tab, q = f.get("tab", "all"), f.get("q", "")[:100]
    page = int(f["page"]) if f.get("page", "").isdecimal() else 1
    try:
        with db.begin_nested():
            finance.credit.set_limit(db, actor, customer_id, f.get("limit", ""))
    except (ValidationFailed, Conflict, PermissionDenied) as exc:
        context = _credit_context(
            db,
            actor,
            tab=tab,
            q=q,
            page=page,
            edit=customer_id,
            typed=f.get("limit", ""),
            errors=_errors(exc),
        )
        return _render(request, "forecasts/credit.html", context, 422)
    checks.request_look()
    if f.get("back") == "customer":
        return _see_other(f"/finance/customers/{customer_id}?notice=saved#credit")
    query = {"tab": tab, "page": str(page), "notice": "saved", **({"q": q} if q else {})}
    return _see_other(f"/finance/credit?{urlencode(query)}")
