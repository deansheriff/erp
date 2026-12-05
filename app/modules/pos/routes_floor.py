"""Point of sale restaurant routes (ADR 0037, stage 15d): the floor, a tab (adding rounds,
sending them to the kitchen, the bill, voids with a supervisor's PIN), the kitchen screen,
and short stock. Routes translate forms and render; the services do the work."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authz.declarations import requires, screen
from app.core import clock
from app.core.db import get_db
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.schemas import Actor
from app.modules.pos import (
    approvals,
    catalogue,
    common,
    kitchen,
    orders,
    restaurant,
    selling,
    setup,
    shortfalls,
)
from app.modules.pos.models import BranchPrice, Product
from app.org import service as org
from app.web.access import require_actor
from app.web.forms import all_fields
from app.web.shell import build_shell
from app.web.templating import templates

router = APIRouter(include_in_schema=False)

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
Fields = Annotated[dict[str, str], Depends(all_fields)]
Problem = (ValidationFailed, Conflict, PermissionDenied)
NOTICES = {
    "opened": "Tab opened.",
    "added": "Added to the tab.",
    "sent": "Sent to the kitchen.",
    "voided": "Voided.",
    "served": "Marked served.",
    "taken": "Stock taken out and posted.",
    "dismissed": "Shortfall dismissed.",
}


async def form_lists(request: Request) -> dict[str, list[str]]:
    form = await request.form()
    out: dict[str, list[str]] = {}
    for key, value in form.multi_items():
        if isinstance(value, str):
            out.setdefault(key, []).append(value)
    return out


Lists = Annotated[dict[str, list[str]], Depends(form_lists)]


def _render(
    request: Request, template: str, context: dict[str, Any], status: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(request, template, context, status_code=status)


def _errors(exc: ValidationFailed | Conflict | PermissionDenied) -> dict[str, str]:
    return getattr(exc, "field_errors", None) or {"form": exc.message}


def _see_other(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _branches(db: Session, actor: Actor) -> list[tuple[uuid.UUID, str]]:
    """Restaurant branches the actor can switch between (a POS Manager's)."""
    if not selling.any_branch(db, actor):
        return []
    names = {b.id: b.name for b in setup.branches(db)}
    return [(b, names[b]) for b in orders.restaurant_branches(db) if b in names]


# ------------------------------------------------------------------ the floor


def _floor_context(
    db: Session, actor: Actor, branch_id: uuid.UUID | None, **extra: Any
) -> dict[str, Any]:
    chosen = orders.branch_for(db, actor, branch_id)
    view = orders.floor(db, actor, chosen) if chosen else None
    context: dict[str, Any] = {
        "view": view,
        "branch": view.branch if view else "",
        "branch_id": chosen,
        "branches": _branches(db, actor),
        "restaurant": bool(chosen and restaurant.is_restaurant(db, chosen)),
        "can_kitchen": common.can(db, actor, kitchen.USE),
        "now": clock.now(),
        "status_labels": orders.STATUS_LABELS,
        "order_type_labels": common.ORDER_TYPE_LABELS,
        "errors": {},
        "notice": None,
        "open_table": None,
        "page_title": "Floor",
    }
    context.update(extra)
    wanted = context["open_table"]
    context["open_card"] = next(
        (
            c
            for cards in (view.areas.values() if view else [])
            for c in cards
            if c.table.id == wanted
        ),
        None,
    )
    return context


@router.get("/pos/floor", response_class=HTMLResponse)
@requires("pos.order.take")
@screen("pos.floor")
def floor_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    branch: str = "",
    table: str = "",
    notice: str = "",
) -> HTMLResponse:
    context = _floor_context(
        db,
        actor,
        common.uuid_or_none(branch),
        open_table=common.uuid_or_none(table),
        notice=NOTICES.get(notice),
    )
    return _render(request, "pos/floor.html", context)


@router.post("/pos/floor/tables/{table_id:uuid}/open", response_class=HTMLResponse)
@requires("pos.order.take")
@screen("pos.floor")
def open_tab(
    request: Request, db: Db, actor: CurrentActor, table_id: uuid.UUID, f: Fields
) -> Response:
    try:
        with db.begin_nested():
            order_id = orders.open_tab(
                db, actor, table_id, covers=f.get("covers", ""), name=f.get("name", "")
            )
    except Problem as exc:
        context = _floor_context(
            db,
            actor,
            common.uuid_or_none(f.get("branch", "")),
            open_table=table_id,
            errors=_errors(exc),
        )
        return _render(request, "pos/floor.html", context, 422)
    return _see_other(f"/pos/orders/{order_id}?notice=opened")


@router.post("/pos/tickets/{ticket_id:uuid}/served", response_class=HTMLResponse)
@requires("pos.order.take")
@screen("pos.floor")
def serve(db: Db, actor: CurrentActor, ticket_id: uuid.UUID, f: Fields) -> Response:
    with db.begin_nested():
        kitchen.serve(db, actor, ticket_id)
    back = f.get("back", "")
    if back.startswith("/pos/orders/"):
        return _see_other(back)
    return _see_other(f"/pos/floor?branch={f.get('branch', '')}&notice=served")


# ------------------------------------------------------------------ a tab


def _menu(db: Session, branch_id: uuid.UUID, section: uuid.UUID | None) -> list[dict[str, Any]]:
    """Active products at the branch price, with whether they can be ordered now."""
    query = select(Product).where(Product.is_active).order_by(Product.name)
    if section:
        query = query.where(Product.section_id == section)
    products = list(db.scalars(query))
    own = {
        p.product_id: p
        for p in db.scalars(select(BranchPrice).where(BranchPrice.branch_id == branch_id))
    }
    groups = restaurant.groups_of(db, [p.id for p in products])
    return [
        {
            "product": p,
            "price": own[p.id].price if p.id in own and own[p.id].price is not None else p.price,
            "state": catalogue.availability(db, p, branch_id, own.get(p.id)),
            "has_options": bool(groups.get(p.id)),
        }
        for p in products
    ]


def _pay_till(db: Session, actor: Actor, branch_id: uuid.UUID) -> uuid.UUID | None:
    """The till where the actor has an open shift at this branch: they can take the
    payment from the tab."""
    shift = selling.my_shift(db, actor)
    if shift is None or shift.status != "open" or shift.branch_id != branch_id:
        return None
    return shift.register_id


def _tab_context(
    db: Session,
    actor: Actor,
    order_id: uuid.UUID,
    *,
    section: str = "",
    add: str = "",
    void: str = "",
    **extra: Any,
) -> dict[str, Any]:
    view = orders.tab_view(db, actor, order_id)
    section_id = common.uuid_or_none(section)
    adding = None
    if add:
        product = db.get(Product, common.uuid_or_none(add) or uuid.uuid4())
        if product is not None:
            wanted = restaurant.groups_of(db, [product.id]).get(product.id, [])
            adding = {
                "product": product,
                "groups": [
                    g for g in restaurant.groups(db, active_only=True) if g.group.id in wanted
                ],
            }
    voiding = None
    if void:
        line = next((x for x in view.lines if str(x.line.id) == void), None)
        voiding = {
            "line": line,
            "needs_pin": (line.line.status == "sent") if line else view.sent,
            "label": f"{line.line.quantity.normalize():f} {line.name}"
            if line
            else "the whole order",
        }
    context: dict[str, Any] = {
        "view": view,
        "branch_id": view.order.branch_id,
        "branch": view.branch,
        "sections": catalogue.sections(db, active_only=True),
        "section_id": section_id,
        "menu": _menu(db, view.order.branch_id, section_id),
        "adding": adding,
        "voiding": voiding,
        "supervisors": approvals.supervisors(db, view.order.branch_id, not_user=actor.user_id),
        "status_labels": orders.STATUS_LABELS,
        "line_labels": orders.LINE_LABELS,
        "ticket_labels": kitchen.STATUS_LABELS,
        "can_kitchen": common.can(db, actor, kitchen.USE),
        "pay_till": _pay_till(db, actor, view.order.branch_id),
        "errors": {},
        "values": {},
        "notice": None,
        "now": clock.now(),
        "page_title": f"Table {view.table.name}"
        if view.table
        else f"Order #{view.order.display_no}",
    }
    context.update(extra)
    return context


@router.get("/pos/orders/{order_id:uuid}", response_class=HTMLResponse)
@requires("pos.order.take")
@screen("pos.tab")
def tab_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    order_id: uuid.UUID,
    section: str = "",
    add: str = "",
    void: str = "",
    notice: str = "",
) -> HTMLResponse:
    context = _tab_context(
        db, actor, order_id, section=section, add=add, void=void, notice=NOTICES.get(notice)
    )
    return _render(request, "pos/tab.html", context)


@router.post("/pos/orders/{order_id:uuid}/lines", response_class=HTMLResponse)
@requires("pos.order.take")
@screen("pos.tab")
def add_line(
    request: Request,
    db: Db,
    actor: CurrentActor,
    order_id: uuid.UUID,
    f: Fields,
    lists: Lists,
) -> Response:
    try:
        with db.begin_nested():
            orders.add_line(
                db,
                actor,
                order_id,
                product_id=f.get("product_id", ""),
                quantity=f.get("quantity", "1"),
                modifier_ids=lists.get("modifier", []),
                note=f.get("note", ""),
            )
    except Problem as exc:
        context = _tab_context(
            db,
            actor,
            order_id,
            section=f.get("section", ""),
            add=f.get("product_id", "") if f.get("options") else "",
            errors=_errors(exc),
            values={"note": f.get("note", ""), "modifiers": lists.get("modifier", [])},
        )
        return _render(request, "pos/tab.html", context, 422)
    return _see_other(f"/pos/orders/{order_id}?section={f.get('section', '')}")


@router.post(
    "/pos/orders/{order_id:uuid}/lines/{line_id:uuid}/{change}", response_class=HTMLResponse
)
@requires("pos.order.take")
@screen("pos.tab")
def change_line(
    request: Request,
    db: Db,
    actor: CurrentActor,
    order_id: uuid.UUID,
    line_id: uuid.UUID,
    change: str,
) -> Response:
    if change not in ("more", "less"):
        raise NotFound()
    try:
        with db.begin_nested():
            orders.change_pending(db, actor, line_id, by=1 if change == "more" else -1)
    except Problem as exc:
        context = _tab_context(db, actor, order_id, errors=_errors(exc))
        return _render(request, "pos/tab.html", context, 422)
    return _see_other(f"/pos/orders/{order_id}")


@router.post("/pos/orders/{order_id:uuid}/send", response_class=HTMLResponse)
@requires("pos.order.take")
@screen("pos.tab")
def send(request: Request, db: Db, actor: CurrentActor, order_id: uuid.UUID) -> Response:
    try:
        with db.begin_nested():
            orders.send(db, actor, order_id)
    except Problem as exc:
        context = _tab_context(db, actor, order_id, errors=_errors(exc))
        return _render(request, "pos/tab.html", context, 422)
    return _see_other(f"/pos/orders/{order_id}?notice=sent")


@router.post("/pos/orders/{order_id:uuid}/bill", response_class=HTMLResponse)
@requires("pos.order.take")
@screen("pos.tab")
def print_bill(request: Request, db: Db, actor: CurrentActor, order_id: uuid.UUID) -> Response:
    try:
        with db.begin_nested():
            orders.print_bill(db, actor, order_id)
    except Problem as exc:
        context = _tab_context(db, actor, order_id, errors=_errors(exc))
        return _render(request, "pos/tab.html", context, 422)
    return _see_other(f"/pos/orders/{order_id}/bill")


@router.get("/pos/orders/{order_id:uuid}/bill", response_class=HTMLResponse)
@requires("pos.order.take")
@screen("pos.bill")
def bill_page(request: Request, db: Db, actor: CurrentActor, order_id: uuid.UUID) -> HTMLResponse:
    view = orders.bill_view(db, actor, order_id)
    organisation = org.get_organization(db)
    return _render(
        request,
        "pos/bill.html",
        {
            "view": view,
            "business": organisation.display_name if organisation else "Kxmeleon",
            "address": organisation.address if organisation else None,
            "tin": organisation.tin if organisation else None,
            "now": clock.now(),
            "page_title": "Bill",
        },
    )


@router.post("/pos/orders/{order_id:uuid}/void", response_class=HTMLResponse)
@requires("pos.order.take")
@screen("pos.tab")
def void(request: Request, db: Db, actor: CurrentActor, order_id: uuid.UUID, f: Fields) -> Response:
    """Check the void, then (for what went to the kitchen) the supervisor's PIN outside the
    void's savepoint, so a wrong PIN is kept, then the void itself."""
    line_id = common.uuid_or_none(f.get("line_id", ""))
    target = str(line_id) if line_id else "order"

    def again(errors: dict[str, str]) -> HTMLResponse:
        context = _tab_context(
            db, actor, order_id, void=target, errors=errors, values={**f, "pin": ""}
        )
        return _render(request, "pos/tab.html", context, 422)

    try:
        check = orders.check_void(db, actor, order_id, line_id, f.get("reason", ""))
        row = None
        if check.needs_pin:
            answer, row = approvals.request_void(
                db,
                actor,
                order=check.order,
                product_id=check.line.product_id if check.line else None,
                whole_order=check.line is None,
                reason=check.reason,
                supervisor_id=f.get("supervisor_id", ""),
                pin=f.get("pin", ""),
            )
            if not answer.ok:
                return again({"pin": answer.message or "Not approved."})
        with db.begin_nested():
            orders.void(db, actor, check, row)
    except Problem as exc:
        return again(_errors(exc))
    if line_id is None:
        return _see_other(f"/pos/floor?branch={check.order.branch_id}&notice=voided")
    return _see_other(f"/pos/orders/{order_id}?notice=voided")


# ------------------------------------------------------------------ the kitchen


def _kitchen_context(
    db: Session, actor: Actor, branch_id: uuid.UUID | None, station: str
) -> dict[str, Any]:
    chosen = kitchen.branch_for(db, actor, branch_id)
    view = kitchen.board(db, actor, chosen, common.uuid_or_none(station)) if chosen else None
    return {
        "view": view,
        "branch_id": chosen,
        "branch": view.branch if view else "",
        "branches": _branches(db, actor),
        "status_labels": kitchen.STATUS_LABELS,
        "action_labels": kitchen.ACTION_LABELS,
        "page_title": "Kitchen",
    }


@router.get("/pos/kitchen", response_class=HTMLResponse)
@requires("pos.kitchen.use")
@screen("pos.kitchen")
def kitchen_page(
    request: Request, db: Db, actor: CurrentActor, branch: str = "", station: str = ""
) -> HTMLResponse:
    context = _kitchen_context(db, actor, common.uuid_or_none(branch), station)
    return _render(request, "pos/kitchen.html", context)


@router.get("/pos/kitchen/board", response_class=HTMLResponse)
@requires("pos.kitchen.use")
@screen("pos.kitchen")
def kitchen_board(
    request: Request, db: Db, actor: CurrentActor, branch: str = "", station: str = ""
) -> HTMLResponse:
    """The tickets alone, which the kitchen screen fetches every few seconds."""
    context = _kitchen_context(db, actor, common.uuid_or_none(branch), station)
    return _render(request, "pos/_kitchen_board.html", context)


@router.post("/pos/kitchen/tickets/{ticket_id:uuid}", response_class=HTMLResponse)
@requires("pos.kitchen.use")
@screen("pos.kitchen")
def move_ticket(
    request: Request, db: Db, actor: CurrentActor, ticket_id: uuid.UUID, f: Fields
) -> Response:
    with db.begin_nested():
        kitchen.advance(db, actor, ticket_id, current=f.get("current", ""))
    branch, station = f.get("branch", ""), f.get("station", "")
    if request.headers.get("HX-Request"):
        context = _kitchen_context(db, actor, common.uuid_or_none(branch), station)
        return _render(request, "pos/_kitchen_board.html", context)
    return _see_other(f"/pos/kitchen?branch={branch}&station={station}")


# ------------------------------------------------------------------ short stock


def _short_context(
    db: Session, actor: Actor, status: str, branch: str, **extra: Any
) -> dict[str, Any]:
    filters = shortfalls.Filters(status=status, branch_id=common.uuid_or_none(branch))
    rows, summary = shortfalls.listing(db, actor, filters)
    context: dict[str, Any] = {
        "shell": build_shell(
            db,
            actor,
            active_module="pos",
            active_section="Short stock",
            crumbs=["Point of sale", "Short stock"],
        ),
        "rows": rows,
        "summary": summary,
        "filters": filters,
        "branches": [(b.id, b.name) for b in setup.branches(db)],
        "status_labels": shortfalls.STATUS_LABELS,
        "status_tones": shortfalls.STATUS_TONES,
        "dismissing": None,
        "errors": {},
        "values": {},
        "notice": None,
        "page_title": "Short stock",
    }
    context.update(extra)
    return context


@router.get("/pos/shortfalls", response_class=HTMLResponse)
@requires("pos.shortfall.resolve")
@screen("pos.shortfalls")
def shortfalls_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    status: str = "open",
    branch: str = "",
    dismiss: str = "",
    notice: str = "",
) -> HTMLResponse:
    context = _short_context(
        db,
        actor,
        status,
        branch,
        dismissing=common.uuid_or_none(dismiss),
        notice=NOTICES.get(notice),
    )
    return _render(request, "pos/shortfalls.html", context)


@router.post("/pos/shortfalls/{shortfall_id:uuid}/{action}", response_class=HTMLResponse)
@requires("pos.shortfall.resolve")
@screen("pos.shortfalls")
def resolve_shortfall(
    request: Request, db: Db, actor: CurrentActor, shortfall_id: uuid.UUID, action: str, f: Fields
) -> Response:
    if action not in ("take", "dismiss"):
        raise NotFound()
    try:
        with db.begin_nested():
            if action == "take":
                shortfalls.take_out(db, actor, shortfall_id)
            else:
                shortfalls.dismiss(db, actor, shortfall_id, reason=f.get("reason", ""))
    except Problem as exc:
        context = _short_context(
            db,
            actor,
            "open",
            "",
            dismissing=shortfall_id if action == "dismiss" else None,
            errors=_errors(exc),
            values=f,
        )
        return _render(request, "pos/shortfalls.html", context, 422)
    return _see_other(f"/pos/shortfalls?notice={'taken' if action == 'take' else 'dismissed'}")
