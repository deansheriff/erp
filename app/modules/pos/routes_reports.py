"""Point of sale reports (ADR 0037, stage 15g): Today, and Reports with Sales (grouped),
Tax and Shifts tabs, each downloadable as CSV. Approvals is the existing log."""

from datetime import date, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authz.declarations import requires, screen
from app.core import clock
from app.core.db import get_db
from app.identity.schemas import Actor
from app.modules.pos import common, reports, selling, setup
from app.modules.pos.models import Register
from app.web.access import require_actor
from app.web.forms import parse_day
from app.web.shell import build_shell
from app.web.templating import templates

router = APIRouter(include_in_schema=False)

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
RANGES = {
    "today": "Today",
    "week": "This week",
    "month": "This month",
    "last_month": "Last month",
}


def _shell(db: Session, actor: Actor, section: str) -> Any:
    return build_shell(
        db, actor, active_module="pos", active_section=section, crumbs=["Point of sale", section]
    )


def _range(name: str, start: str, end: str) -> tuple[date, date, str]:
    """A named range, or the dates given; this month by default."""
    today = clock.today()
    first = today.replace(day=1)
    if name == "today":
        return today, today, name
    if name == "week":
        return today - timedelta(days=today.weekday()), today, name
    if name == "last_month":
        last = first - timedelta(days=1)
        return last.replace(day=1), last, name
    low, high = parse_day(start), parse_day(end)
    if low and high and low <= high:
        return low, high, ""
    return first, today, "month"


def _filters(
    db: Session, actor: Actor, range_: str, start: str, end: str, branch: str, till: str, group: str
) -> tuple[reports.Filters, str]:
    low, high, named = _range(range_, start, end)
    own = reports.scope(db, actor)
    return (
        reports.Filters(
            low,
            high,
            own or common.uuid_or_none(branch),
            common.uuid_or_none(till),
            group if group in reports.GROUPS else "day",
        ),
        named,
    )


@router.get("/pos/today", response_class=HTMLResponse)
@requires("pos.report.read")
@screen("pos.today")
def today_page(request: Request, db: Db, actor: CurrentActor, branch: str = "") -> HTMLResponse:
    view = reports.today(db, actor, common.uuid_or_none(branch))
    own = reports.scope(db, actor)
    branches = [] if own else [(b.id, b.name) for b in setup.branches(db)]
    top = max((n for _, n in view.products), default=0)
    peak = max((t for _, t in view.hours), default=0)
    return templates.TemplateResponse(
        request,
        "pos/today.html",
        {
            "shell": _shell(db, actor, "Today"),
            "view": view,
            "branches": branches,
            "branch_name": dict(branches).get(view.branch_id) if view.branch_id else None,
            "top": top,
            "peak": peak,
            "page_title": "Today",
        },
    )


@router.get("/pos/reports", response_class=HTMLResponse)
@requires("pos.report.read")
@screen("pos.reports")
def reports_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    tab: str = "sales",
    range: str = "",
    start: str = "",
    end: str = "",
    branch: str = "",
    till: str = "",
    group: str = "product",
) -> HTMLResponse:
    filters, named = _filters(db, actor, range, start, end, branch, till, group)
    tab = tab if tab in reports.TABS else "sales"
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Reports"),
        "tab": tab,
        "filters": filters,
        "named": named,
        "ranges": RANGES,
        "groups": reports.GROUPS,
        "own_branch": reports.scope(db, actor) is not None,
        "branches": [(b.id, b.name) for b in setup.branches(db)],
        "tills": [(r.id, r.code) for r in db.scalars(select(Register).order_by(Register.code))],
        "status_labels": selling.STATUS_LABELS,
        "page_title": "Reports",
    }
    if tab == "sales":
        context["report"] = reports.sales_report(db, actor, filters)
    elif tab == "tax":
        context["report"] = reports.tax_report(db, actor, filters)
    else:
        context["report"] = reports.shift_report(db, actor, filters)
    return templates.TemplateResponse(request, "pos/reports.html", context)


@router.get("/pos/reports.csv")
@requires("pos.report.read")
def reports_csv(
    db: Db,
    actor: CurrentActor,
    tab: str = "sales",
    range: str = "",
    start: str = "",
    end: str = "",
    branch: str = "",
    till: str = "",
    group: str = "product",
) -> Response:
    filters, _ = _filters(db, actor, range, start, end, branch, till, group)
    if tab == "tax":
        body = reports.tax_csv(reports.tax_report(db, actor, filters))
    elif tab == "shifts":
        body = reports.shifts_csv(reports.shift_report(db, actor, filters))
    else:
        tab = "sales"
        body = reports.sales_csv(reports.sales_report(db, actor, filters))
    name = f"pos-{tab}-{filters.start:%Y%m%d}-{filters.end:%Y%m%d}.csv"
    return Response(
        body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
