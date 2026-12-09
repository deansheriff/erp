"""Point of sale selling routes (ADR 0037, stage 15b): tills and shifts, the till, its
catalogue and sales (JSON for the till's script), customers at the till, the finished
sale with its receipt, the blind count, the supervisor's review, and the sales pages."""

import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.authz.declarations import public, requires, requires_login, screen
from app.core import clock
from app.core.db import get_db
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.schemas import Actor
from app.modules.finance import service as finance
from app.modules.pos import (
    approvals,
    bot,
    catalogue,
    common,
    delivery,
    kitchen,
    loyalty,
    offline,
    orders,
    receipts,
    refunds,
    restaurant,
    selling,
    setup,
)
from app.modules.pos.models import DENOMINATIONS, Register
from app.modules.pos.selling import LineInput, PaymentInput, SaleFilters, SaleInput
from app.org import service as org
from app.web.access import require_actor
from app.web.forms import all_fields, parse_day
from app.web.shell import build_shell
from app.web.templating import templates

router = APIRouter(include_in_schema=False)

Db = Annotated[Session, Depends(get_db)]
CurrentActor = Annotated[Actor, Depends(require_actor)]
Fields = Annotated[dict[str, str], Depends(all_fields)]
Problem = (ValidationFailed, Conflict, PermissionDenied)
NOTICES = {
    "opened": "Shift opened. You can sell on this till now.",
    "counted": "Count submitted. A supervisor checks the difference before the shift posts.",
    "posted": "Count submitted. It matched, so the shift has posted.",
    "approved": "Shift approved and posted.",
    "recount": "Sent back to the cashier for a recount.",
    "emailed": "Receipt emailed.",
    "texted": "Text receipt queued. It sends once an SMS provider is set up.",
    "refunded": "Refund given.",
}


async def json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


Json = Annotated[dict[str, Any], Depends(json_body)]


def _render(
    request: Request, template: str, context: dict[str, Any], status: int = 200
) -> HTMLResponse:
    return templates.TemplateResponse(request, template, context, status_code=status)


def _errors(exc: ValidationFailed | Conflict | PermissionDenied) -> dict[str, str]:
    return getattr(exc, "field_errors", None) or {"form": exc.message}


def _shell(db: Session, actor: Actor, section: str, *crumbs: str, label: str = "") -> Any:
    return build_shell(
        db,
        actor,
        active_module="pos",
        active_section=section,
        crumbs=["Point of sale", label or section, *crumbs],
    )


def _see_other(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


def _labels() -> dict[str, Any]:
    return {
        "status_labels": selling.STATUS_LABELS,
        "status_tones": selling.STATUS_TONES,
        "denominations": DENOMINATIONS,
    }


def _problem_json(exc: ValidationFailed | Conflict | PermissionDenied) -> JSONResponse:
    status = (
        403
        if isinstance(exc, PermissionDenied)
        else 422
        if isinstance(exc, ValidationFailed)
        else 409
    )
    return JSONResponse({"errors": _errors(exc)}, status_code=status)


# ------------------------------------------------------------------ tills and shifts


def _home_context(db: Session, actor: Actor, **extra: Any) -> dict[str, Any]:
    can_sell = common.can(db, actor, selling.SELL)
    home = selling.home_branch(db, actor)
    branch_names = {b.id: b.name for b in setup.branches(db, active_only=False)}
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Tills and shifts"),
        "cards": selling.tills(db, actor) if can_sell else [],
        "can_sell": can_sell,
        "any_branch": selling.any_branch(db, actor),
        "home": branch_names.get(home) if home else None,
        "rows": selling.shifts(db, actor),
        "errors": {},
        "notice": None,
        "page_title": "Tills and shifts",
        **_labels(),
    }
    context.update(extra)
    return context


@router.get("/pos", response_class=HTMLResponse)
@requires_login
@screen("pos.home")
def home(request: Request, db: Db, actor: CurrentActor, notice: str = "") -> Response:
    if not (common.can(db, actor, selling.SELL) or common.can(db, actor, selling.REPORTS)):
        if common.can(db, actor, orders.TAKE):  # waiters start on the floor
            return _see_other("/pos/floor")
        if common.can(db, actor, kitchen.USE):  # kitchen staff on the kitchen screen
            return _see_other("/pos/kitchen")
        raise PermissionDenied()
    return _render(request, "pos/home.html", _home_context(db, actor, notice=NOTICES.get(notice)))


@router.post("/pos/tills/{register_id:uuid}/open", response_class=HTMLResponse)
@requires("pos.sale.create")
@screen("pos.home")
def open_shift(
    request: Request, db: Db, actor: CurrentActor, register_id: uuid.UUID, f: Fields
) -> Response:
    try:
        with db.begin_nested():
            selling.open_shift(db, actor, register_id, opening_float=f.get("opening_float", ""))
    except Problem as exc:
        errors = {f"float_{register_id}": next(iter(_errors(exc).values()))}
        return _render(
            request, "pos/home.html", _home_context(db, actor, errors=errors, values=f), 422
        )
    return _see_other(f"/pos/till/{register_id}")


# ------------------------------------------------------------------ the till


def _paper(db: Session, register: Register) -> dict[str, Any]:
    """What an offline receipt prints at the top and bottom (ADR 0037, 15e)."""
    organisation = org.get_organization(db)
    return {
        "business": organisation.display_name if organisation else "Kxmeleon",
        "address": (organisation.address if organisation else None) or "",
        "tin": (organisation.tin if organisation else None) or "",
        "footer": common.settings(db).receipt_footer or "",
        "width": register.receipt_width,
    }


def _till_context(db: Session, actor: Actor, register_id: uuid.UUID) -> dict[str, Any]:
    register = db.get(Register, register_id)
    if register is None:
        raise NotFound()
    shift = selling.live_shift(db, register_id)
    if shift is None or shift.status != "open" or shift.cashier_id != actor.user_id:
        raise Conflict("Open a shift on this till first.")
    branch = next(
        (b for b in setup.branches(db, active_only=False) if b.id == register.branch_id), None
    )
    return {
        "register": register,
        "branch": branch.name if branch else "",
        "shift": shift,
        "cashier": actor.full_name,
        "sections": catalogue.sections(db, active_only=True),
        "tenders": setup.tenders(db, active_only=True),
        "restaurant": restaurant.is_restaurant(db, register.branch_id)
        and common.can(db, actor, orders.TAKE),
        "csrf": actor.csrf_token,
        "paper": _paper(db, register),
        "incoming": bot.incoming_count(db, register.branch_id),
        "page_title": f"{register.code} till",
    }


@router.get("/pos/till/{register_id:uuid}", response_class=HTMLResponse)
@requires("pos.sale.create")
@screen("pos.till")
def till(
    request: Request, db: Db, actor: CurrentActor, register_id: uuid.UUID, tab: str = ""
) -> Response:
    try:
        context = _till_context(db, actor, register_id)
    except Conflict:
        return _see_other("/pos")
    context["open_tab"] = str(common.uuid_or_none(tab) or "")
    return _render(request, "pos/till.html", context)


@router.get("/pos/till/{register_id:uuid}/catalogue.json", response_class=JSONResponse)
@requires("pos.sale.create")
def till_catalogue(db: Db, actor: CurrentActor, register_id: uuid.UUID) -> JSONResponse:
    products = selling.till_catalogue(db, actor, register_id)
    return JSONResponse(
        {
            "products": [
                {
                    "id": str(p.id),
                    "code": p.code,
                    "name": p.name,
                    "section": str(p.section_id) if p.section_id else "",
                    "price": f"{p.price:.2f}",
                    "barcodes": p.barcodes,
                    "available": p.available,
                    "vat": p.vat_code,
                    "kind": p.kind,
                    "kitchen": p.kitchen,
                    "groups": [str(g) for g in p.groups],
                }
                for p in products
            ],
            "groups": [
                {
                    "id": str(g.group.id),
                    "name": g.group.name,
                    "min": g.group.min_choices,
                    "max": g.group.max_choices,
                    "rule": g.rule,
                    "modifiers": [
                        {"id": str(m.id), "name": m.name, "price": f"{m.price:.2f}"}
                        for m in g.modifiers
                    ],
                }
                for g in restaurant.groups(db, active_only=True)
            ],
            "charges": restaurant.charge_settings(db, _branch_of(db, register_id)),
            "zones": [
                {
                    "id": str(z.id),
                    "name": z.name,
                    "fee": f"{z.fee:.2f}",
                    "minimum": f"{z.minimum:.2f}",
                }
                for z in delivery.zones(db, _branch_of(db, register_id), active_only=True)
            ],
            "vat_rate": f"{rate:f}" if (rate := finance.vat_rate_on(db, clock.today())) else "0",
            "tenders": [
                {
                    "id": str(t.tender.id),
                    "name": t.tender.name,
                    "kind": t.tender.kind,
                    "offline": t.tender.allowed_offline,
                }
                for t in setup.tenders(db, active_only=True)
            ],
            "discounts": [
                {
                    "id": str(d.id),
                    "name": d.name,
                    "basis": d.basis,
                    "value": f"{d.value.normalize():f}",
                    "scope": d.scope,
                }
                for d in setup.discounts(db)
                if d.is_active
            ],
        }
    )


def _branch_of(db: Session, register_id: uuid.UUID) -> uuid.UUID:
    register = db.get(Register, register_id)
    if register is None:
        raise NotFound()
    return register.branch_id


@router.get("/pos/till/{register_id:uuid}/tabs.json", response_class=JSONResponse)
@requires("pos.sale.create")
def till_tabs(db: Db, actor: CurrentActor, register_id: uuid.UUID) -> JSONResponse:
    """The branch's open tabs, for the cashier to pay."""
    selling.till_catalogue(db, actor, register_id)  # the actor's open shift on this till
    tabs = orders.till_tabs(db, _branch_of(db, register_id))
    return JSONResponse(
        {
            "tabs": [
                {
                    "id": str(t.order.id),
                    "label": f"Table {t.table}"
                    if t.table
                    else f"Order #{t.order.display_no}"
                    + (f" · {t.order.name}" if t.order.name else ""),
                    "number": t.order.display_no,
                    "covers": t.order.covers,
                    "status": orders.STATUS_LABELS[t.order.status],
                    "total": f"{t.total:.2f}",
                    "type": t.order.order_type,
                    "lines": [
                        {
                            "order_line_id": str(x.line.id),
                            "product_id": str(x.line.product_id),
                            "name": x.name,
                            "modifiers": x.modifiers,
                            "note": x.line.note or "",
                            "quantity": f"{x.line.quantity.normalize():f}",
                            "unit": f"{x.unit:.2f}",
                        }
                        for x in t.lines
                    ],
                }
                for t in tabs
            ]
        }
    )


def _incoming_context(
    db: Session, actor: Actor, register_id: uuid.UUID, chosen: str, **extra: Any
) -> dict[str, Any]:
    context = _till_context(db, actor, register_id)
    rows, accepted = bot.queue(db, actor, register_id)
    context.update(
        {
            "rows": rows,
            "chosen": next(
                (r for r in rows if str(r.order.id) == chosen), rows[0] if rows else None
            ),
            "accepted": accepted,
            "receipts": bot.receipts(db, [r.order for r in rows]),
            "accepted_labels": bot.accepted_labels(db, accepted),
            "payment_label": bot.payment_label,
            "type_labels": bot.TYPE_LABELS,
            "errors": {},
            "values": {},
            "notice": None,
            "page_title": "Incoming orders",
        }
    )
    context.update(extra)
    return context


@router.get("/pos/till/{register_id:uuid}/incoming", response_class=HTMLResponse)
@requires("pos.sale.create")
@screen("pos.incoming")
def incoming(
    request: Request,
    db: Db,
    actor: CurrentActor,
    register_id: uuid.UUID,
    order: str = "",
    notice: str = "",
) -> Response:
    try:
        context = _incoming_context(
            db, actor, register_id, order, notice=INCOMING_NOTICES.get(notice)
        )
    except Conflict:
        return _see_other("/pos")
    return _render(request, "pos/incoming.html", context)


INCOMING_NOTICES = {
    "accepted": "Accepted and sent to the kitchen.",
    "rejected": "Rejected. The bot will tell the customer why.",
}


@router.post(
    "/pos/till/{register_id:uuid}/incoming/{bot_order_id:uuid}/{action}",
    response_class=HTMLResponse,
)
@requires("pos.sale.create")
@screen("pos.incoming")
def decide_incoming(
    request: Request,
    db: Db,
    actor: CurrentActor,
    register_id: uuid.UUID,
    bot_order_id: uuid.UUID,
    action: str,
    f: Fields,
) -> Response:
    if action not in ("accept", "reject"):
        raise NotFound()
    try:
        with db.begin_nested():
            if action == "accept":
                bot.accept(db, actor, register_id, bot_order_id, reference=f.get("reference", ""))
            else:
                bot.reject(db, actor, register_id, bot_order_id, reason=f.get("reject_reason", ""))
    except Problem as exc:
        context = _incoming_context(
            db, actor, register_id, str(bot_order_id), errors=_errors(exc), values=f
        )
        return _render(request, "pos/incoming.html", context, 422)
    done = "accepted" if action == "accept" else "rejected"
    return _see_other(f"/pos/till/{register_id}/incoming?notice={done}")


@router.post("/pos/till/{register_id:uuid}/offline-sales", response_class=JSONResponse)
@requires("pos.sale.create")
def send_offline_sale(
    db: Db, actor: CurrentActor, register_id: uuid.UUID, body: Json
) -> JSONResponse:
    """One sale the till kept offline (15e): recorded, or held for a POS Manager. Either
    way the till can drop it from its queue; a resend gets the same answer."""
    try:
        with db.begin_nested():
            got = offline.receive(db, actor, register_id, body)
    except Problem as exc:
        return _problem_json(exc)
    return JSONResponse(
        {
            "sale_id": str(got.sale_id) if got.sale_id else None,
            "number": got.number,
            "held": got.held,
            "late": got.late,
        }
    )


SERVICE_WORKER = Path(__file__).parent / "static" / "pos-sw.js"


@router.get("/pos/sw.js")
@public
def service_worker() -> Response:
    """The till's service worker (15e). Served under /pos/ so it can keep the till's page
    and catalogue for offline use; it holds no data of its own."""
    return Response(
        SERVICE_WORKER.read_text(encoding="utf-8"),
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache"},
    )


def _list(value: Any) -> list[dict[str, Any]]:
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


@router.post("/pos/till/{register_id:uuid}/sales", response_class=JSONResponse)
@requires("pos.sale.create")
def complete_sale(db: Db, actor: CurrentActor, register_id: uuid.UUID, body: Json) -> JSONResponse:
    lines = _list(body.get("lines"))
    payments = _list(body.get("payments"))
    data = SaleInput(
        client_ref=str(body.get("client_ref", "")),
        customer_id=str(body.get("customer_id") or ""),
        lines=[
            LineInput(
                str(x.get("product_id", "")),
                str(x.get("quantity", "")),
                str(x.get("override_approval") or ""),
                str(x.get("discount_approval") or ""),
                modifiers=[str(m) for m in x.get("modifiers") or [] if isinstance(m, str)],
                note=str(x.get("note") or ""),
                order_line_id=str(x.get("order_line_id") or ""),
            )
            for x in lines
        ],
        payments=[
            PaymentInput(
                str(x.get("tender_id", "")), str(x.get("amount", "")), str(x.get("reference", ""))
            )
            for x in payments
        ],
        sale_discount_approval=str(body.get("sale_discount_approval") or ""),
        redeem_points=str(body.get("redeem_points") or ""),
        order_id=str(body.get("order_id") or ""),
        order_type=str(body.get("order_type") or "counter"),
        zone_id=str(body.get("zone_id") or ""),
        delivery_address=str(body.get("delivery_address") or ""),
        contact_name=str(body.get("contact_name") or ""),
        contact_phone=str(body.get("contact_phone") or ""),
        platform_ref=str(body.get("platform_ref") or ""),
    )
    try:
        with db.begin_nested():
            done = selling.complete_sale(db, actor, register_id, data)
    except Problem as exc:
        return _problem_json(exc)
    return JSONResponse(
        {
            "sale_id": str(done.sale_id),
            "number": done.number,
            "change": f"{done.change:.2f}",
            "url": f"/pos/sales/{done.sale_id}/done",
            "display_no": done.display_no,
        }
    )


@router.get("/pos/customers.json", response_class=JSONResponse)
@requires("pos.sale.create")
def find_customers(db: Db, actor: CurrentActor, q: str = "") -> JSONResponse:
    return JSONResponse(
        {
            "customers": [
                {"id": str(c.id), "name": c.name, "detail": c.phone or c.email or c.code}
                for c in finance.search_customers(db, q)
            ]
        }
    )


@router.post("/pos/customers.json", response_class=JSONResponse)
@requires("pos.sale.create")
def add_customer(db: Db, actor: CurrentActor, body: Json) -> JSONResponse:
    try:
        with db.begin_nested():
            c = finance.quick_add_customer(
                db,
                actor,
                name=str(body.get("name", "")),
                phone=str(body.get("phone", "")),
                email=str(body.get("email", "")),
            )
    except Problem as exc:
        return _problem_json(exc)
    return JSONResponse({"id": str(c.id), "name": c.name, "detail": c.phone or c.email or c.code})


@router.get("/pos/till/{register_id:uuid}/supervisors.json", response_class=JSONResponse)
@requires("pos.sale.create")
def till_supervisors(db: Db, actor: CurrentActor, register_id: uuid.UUID) -> JSONResponse:
    register = db.get(Register, register_id)
    if register is None:
        raise NotFound()
    found = approvals.supervisors(db, register.branch_id, not_user=actor.user_id)
    return JSONResponse({"supervisors": [{"id": str(u), "name": n} for u, n in found]})


@router.post("/pos/till/{register_id:uuid}/approvals", response_class=JSONResponse)
@requires("pos.sale.create")
def ask_approval(db: Db, actor: CurrentActor, register_id: uuid.UUID, body: Json) -> JSONResponse:
    ask = approvals.Ask(
        kind=str(body.get("kind", "")),
        supervisor_id=str(body.get("supervisor_id", "")),
        pin=str(body.get("pin", "")),
        product_id=str(body.get("product_id") or ""),
        basis=str(body.get("basis") or ""),
        value=str(body.get("value") or ""),
        preset_id=str(body.get("preset_id") or ""),
    )
    try:
        with db.begin_nested():
            answer = approvals.request(db, actor, register_id, ask)
    except Problem as exc:
        return _problem_json(exc)
    if not answer.ok:  # a wrong PIN is kept: this returns, so the request commits
        return JSONResponse({"errors": {"pin": answer.message}}, status_code=403)
    return JSONResponse({"approval_id": str(answer.approval_id)})


@router.get("/pos/customers/{customer_id:uuid}/loyalty.json", response_class=JSONResponse)
@requires("pos.sale.create")
def customer_loyalty(db: Db, actor: CurrentActor, customer_id: uuid.UUID) -> JSONResponse:
    if finance.find_customer(db, customer_id) is None:
        raise NotFound()
    s = loyalty.standing(db, customer_id)
    return JSONResponse(
        {
            "on": s.on,
            "points": s.points,
            "worth": f"{s.worth:.2f}",
            "point_value": f"{s.point_value:.2f}",
            "spend_per_point": f"{common.settings(db).loyalty_spend_per_point:.2f}",
            "next_expiry": {"points": s.next_expiry[0], "on": f"{s.next_expiry[1]:%d %b %Y}"}
            if s.next_expiry
            else None,
        }
    )


# ------------------------------------------------------------------ the finished sale


def _done_context(db: Session, actor: Actor, sale_id: uuid.UUID, **extra: Any) -> dict[str, Any]:
    receipt = receipts.receipt(db, actor, sale_id)
    view = selling.sale_view(db, actor, sale_id)
    shift = view.shift
    context: dict[str, Any] = {
        "r": receipt,
        "view": view,
        "on_till": shift.cashier_id == actor.user_id and shift.status == "open",
        "register": view.register,
        "branch": view.branch,
        "shift": shift,
        "cashier": view.cashier,
        "errors": {},
        "notice": None,
        "page_title": f"Sale {receipt.number}",
    }
    context.update(extra)
    return context


@router.get("/pos/sales/{sale_id:uuid}/done", response_class=HTMLResponse)
@requires_login
@screen("pos.sale_complete")
def sale_done(
    request: Request, db: Db, actor: CurrentActor, sale_id: uuid.UUID, notice: str = ""
) -> HTMLResponse:
    return _render(
        request, "pos/sale_done.html", _done_context(db, actor, sale_id, notice=NOTICES.get(notice))
    )


@router.get("/pos/sales/{sale_id:uuid}/receipt", response_class=HTMLResponse)
@requires_login
@screen("pos.sale_complete")
def receipt_print(
    request: Request, db: Db, actor: CurrentActor, sale_id: uuid.UUID
) -> HTMLResponse:
    r = receipts.receipt(db, actor, sale_id)
    return _render(request, "pos/receipt.html", {"r": r, "page_title": f"Receipt {r.number}"})


@router.get("/pos/sales/{sale_id:uuid}/receipt.pdf")
@requires_login
def receipt_pdf(db: Db, actor: CurrentActor, sale_id: uuid.UUID) -> Response:
    name, data = receipts.pdf(db, actor, sale_id)
    return Response(
        data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{name}"'},
    )


@router.post("/pos/sales/{sale_id:uuid}/email", response_class=HTMLResponse)
@requires_login
@screen("pos.sale_complete")
def receipt_email(
    request: Request, db: Db, actor: CurrentActor, sale_id: uuid.UUID, f: Fields
) -> Response:
    back = f.get("back", "done")
    try:
        with db.begin_nested():
            receipts.email(db, actor, sale_id, to=f.get("email", ""))
    except Problem as exc:
        if back == "sale":
            context = _sale_context(db, actor, sale_id, errors=_errors(exc), values=f)
            return _render(request, "pos/sale.html", context, 422)
        context = _done_context(db, actor, sale_id, errors=_errors(exc), values=f)
        return _render(request, "pos/sale_done.html", context, 422)
    target = "" if back == "sale" else "/done"
    return _see_other(f"/pos/sales/{sale_id}{target}?notice=emailed")


# ------------------------------------------------------------------ closing and deciding a shift


def _shift_context(db: Session, actor: Actor, shift_id: uuid.UUID, **extra: Any) -> dict[str, Any]:
    view = selling.shift_view(db, actor, shift_id)
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Tills and shifts", view.register.code, label="Shifts"),
        "view": view,
        "errors": {},
        "values": {},
        "notice": None,
        "page_title": f"Shift {view.register.code}",
        "csrf": actor.csrf_token,
        **_labels(),
    }
    context.update(extra)
    return context


@router.get("/pos/shifts/{shift_id:uuid}/close", response_class=HTMLResponse)
@requires("pos.sale.create")
@screen("pos.shift_close")
def close_page(request: Request, db: Db, actor: CurrentActor, shift_id: uuid.UUID) -> Response:
    context = _shift_context(db, actor, shift_id)
    if not context["view"].can_count:
        return _see_other(f"/pos/shifts/{shift_id}")
    return _render(request, "pos/shift_close.html", context)


@router.post("/pos/shifts/{shift_id:uuid}/close", response_class=HTMLResponse)
@requires("pos.sale.create")
@screen("pos.shift_close")
def submit_count(
    request: Request, db: Db, actor: CurrentActor, shift_id: uuid.UUID, f: Fields
) -> Response:
    values = {k.removeprefix("count_"): v for k, v in f.items() if k.startswith("count_")}
    try:
        with db.begin_nested():
            status = selling.submit_count(db, actor, shift_id, values)
    except Problem as exc:
        context = _shift_context(db, actor, shift_id, errors=_errors(exc), values=f)
        return _render(request, "pos/shift_close.html", context, 422)
    return _see_other(
        f"/pos/shifts/{shift_id}?notice={'posted' if status == 'posted' else 'counted'}"
    )


@router.get("/pos/shifts/{shift_id:uuid}", response_class=HTMLResponse)
@requires_login
@screen("pos.shift")
def shift_page(
    request: Request, db: Db, actor: CurrentActor, shift_id: uuid.UUID, notice: str = ""
) -> HTMLResponse:
    return _render(
        request, "pos/shift.html", _shift_context(db, actor, shift_id, notice=NOTICES.get(notice))
    )


@router.post("/pos/shifts/{shift_id:uuid}/{action}", response_class=HTMLResponse)
@requires("pos.till.supervise")
@screen("pos.shift")
def decide_shift(
    request: Request, db: Db, actor: CurrentActor, shift_id: uuid.UUID, action: str, f: Fields
) -> Response:
    if action not in ("approve", "recount"):
        raise NotFound()
    note = f.get("note", "")
    try:
        with db.begin_nested():
            if action == "approve":
                selling.approve(db, actor, shift_id, note=note)
            else:
                selling.ask_recount(db, actor, shift_id, note=note)
    except Problem as exc:
        context = _shift_context(db, actor, shift_id, errors=_errors(exc), values=f)
        return _render(request, "pos/shift.html", context, 422)
    return _see_other(
        f"/pos/shifts/{shift_id}?notice={'approved' if action == 'approve' else 'recount'}"
    )


# ------------------------------------------------------------------ sales


@router.get("/pos/sales", response_class=HTMLResponse)
@requires_login
@screen("pos.sales")
def sales_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    q: str = "",
    branch: str = "",
    till: str = "",
    day: str = "",
) -> HTMLResponse:
    if not (common.can(db, actor, selling.SELL) or common.can(db, actor, selling.REPORTS)):
        raise PermissionDenied()
    filters = SaleFilters(
        q=q,
        branch_id=common.uuid_or_none(branch),
        register_id=common.uuid_or_none(till),
        day=parse_day(day),
    )
    context = {
        "shell": _shell(db, actor, "Sales"),
        "rows": selling.sales(db, actor, filters),
        "filters": filters,
        "day": day,
        "branches": setup.branches(db, active_only=False),
        "registers": [r.register for r in setup.registers(db)],
        "page_title": "Sales",
    }
    return _render(request, "pos/sales.html", context)


def _sale_context(db: Session, actor: Actor, sale_id: uuid.UUID, **extra: Any) -> dict[str, Any]:
    view = selling.sale_view(db, actor, sale_id)
    shift = selling.my_shift(db, actor)
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Sales", view.sale.number),
        "view": view,
        "refunds": refunds.refunds_of(db, view.sale.id),
        "can_refund": view.sale.status != "refunded"
        and shift is not None
        and shift.status == "open"
        and selling.works_at(db, actor, view.sale.branch_id),
        "can_see_short": common.can(db, actor, "pos.shortfall.resolve"),
        "errors": {},
        "values": {},
        "notice": None,
        "page_title": view.sale.number,
        **_labels(),
    }
    context.update(extra)
    return context


@router.get("/pos/sales/{sale_id:uuid}", response_class=HTMLResponse)
@requires_login
@screen("pos.sale")
def sale_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    sale_id: uuid.UUID,
    notice: str = "",
    refund: str = "",
) -> HTMLResponse:
    if notice == "refunded" and refund:
        notice_text = f"Refund {refund[:20]} given. It posts with your shift's journal."
        context = _sale_context(db, actor, sale_id, notice=notice_text)
        return _render(request, "pos/sale.html", context)
    return _render(
        request, "pos/sale.html", _sale_context(db, actor, sale_id, notice=NOTICES.get(notice))
    )


# ------------------------------------------------------------------ text receipts and refunds (15c)


@router.post("/pos/sales/{sale_id:uuid}/text", response_class=HTMLResponse)
@requires_login
@screen("pos.sale_complete")
def receipt_text(
    request: Request, db: Db, actor: CurrentActor, sale_id: uuid.UUID, f: Fields
) -> Response:
    back = f.get("back", "done")
    try:
        with db.begin_nested():
            receipts.text(db, actor, sale_id, to=f.get("phone", ""))
    except Problem as exc:
        if back == "sale":
            return _render(
                request,
                "pos/sale.html",
                _sale_context(db, actor, sale_id, errors=_errors(exc), values=f),
                422,
            )
        return _render(
            request,
            "pos/sale_done.html",
            _done_context(db, actor, sale_id, errors=_errors(exc), values=f),
            422,
        )
    target = "" if back == "sale" else "/done"
    return _see_other(f"/pos/sales/{sale_id}{target}?notice=texted")


def _refund_context(db: Session, actor: Actor, sale_id: uuid.UUID, **extra: Any) -> dict[str, Any]:
    view = selling.sale_view(db, actor, sale_id)
    shift = selling.my_shift(db, actor)
    can = refunds.refundable(db, view.sale)
    register = db.get(Register, shift.register_id) if shift else None
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Sales", view.sale.number, "Refund"),
        "view": view,
        "can": can,
        "shift": shift if shift and shift.status == "open" else None,
        "supervisors": approvals.supervisors(db, view.sale.branch_id, not_user=actor.user_id),
        "register": register,
        "errors": {},
        "values": {},
        "page_title": f"Refund {view.sale.number}",
    }
    context.update(extra)
    return context


@router.get("/pos/sales/{sale_id:uuid}/refund", response_class=HTMLResponse)
@requires("pos.sale.create")
@screen("pos.refund")
def refund_page(request: Request, db: Db, actor: CurrentActor, sale_id: uuid.UUID) -> HTMLResponse:
    return _render(request, "pos/refund.html", _refund_context(db, actor, sale_id))


@router.post("/pos/sales/{sale_id:uuid}/refund", response_class=HTMLResponse)
@requires("pos.sale.create")
@screen("pos.refund")
def give_refund(
    request: Request, db: Db, actor: CurrentActor, sale_id: uuid.UUID, f: Fields
) -> Response:
    def again(errors: dict[str, str]) -> HTMLResponse:
        context = _refund_context(db, actor, sale_id, errors=errors, values=f)
        return _render(request, "pos/refund.html", context, 422)

    shift = selling.my_shift(db, actor)
    if shift is None or shift.status != "open":
        return again({"form": "Open a shift first: the refund comes out of your drawer."})
    can = refunds.refundable(db, selling.sale_view(db, actor, sale_id).sale)
    lines = [
        refunds.LineBack(
            str(x.line.id), f.get(f"qty_{x.line.id}", ""), bool(f.get(f"restock_{x.line.id}"))
        )
        for x in can.lines
    ]
    money = [
        refunds.MoneyBack(
            str(t.tender.id),
            f.get(f"amount_{t.tender.id}", ""),
            f.get(f"reference_{t.tender.id}", ""),
        )
        for t in can.tenders
    ]
    try:  # what's coming back must add up before a supervisor is asked
        refunds.check(db, actor, sale_id, lines, money)
    except Problem as exc:
        return again(_errors(exc))
    try:
        with db.begin_nested():
            answer = approvals.request(
                db,
                actor,
                shift.register_id,
                approvals.Ask(
                    "refund",
                    f.get("supervisor_id", ""),
                    f.get("pin", ""),
                    reason=f.get("reason", ""),
                ),
            )
    except Problem as exc:
        return again(_errors(exc))
    if not answer.ok:  # the wrong PIN is kept: returning lets the request commit it
        return again({"pin": answer.message or "Wrong PIN."})
    try:
        with db.begin_nested():
            row = refunds.refund(
                db, actor, sale_id, refunds.RefundInput(lines, money, str(answer.approval_id))
            )
    except Problem as exc:
        return again(_errors(exc))
    return _see_other(f"/pos/sales/{sale_id}?notice=refunded&refund={row.number}")


# ------------------------------------------------------------------ the approvals log


def _log_filters(
    q: str, branch: str, kind: str, supervisor: str, start: str, end: str
) -> approvals.LogFilters:
    return approvals.LogFilters(
        q=q,
        branch_id=common.uuid_or_none(branch),
        kind=kind,
        supervisor_id=common.uuid_or_none(supervisor),
        start=parse_day(start),
        end=parse_day(end),
    )


@router.get("/pos/approvals", response_class=HTMLResponse)
@requires("pos.report.read")
@screen("pos.approvals")
def approvals_page(
    request: Request,
    db: Db,
    actor: CurrentActor,
    q: str = "",
    branch: str = "",
    kind: str = "",
    supervisor: str = "",
    start: str = "",
    end: str = "",
) -> HTMLResponse:
    filters = _log_filters(q, branch, kind, supervisor, start, end)
    rows, summary = approvals.log(db, actor, filters)
    context = {
        "shell": _shell(db, actor, "Approvals"),
        "rows": rows,
        "summary": summary,
        "filters": filters,
        "start": start,
        "end": end,
        "kinds": approvals.KIND_LABELS,
        "branches": setup.branches(db, active_only=False),
        "page_title": "Approvals",
        "query": request.url.query,
    }
    return _render(request, "pos/approvals.html", context)


@router.get("/pos/approvals.csv")
@requires("pos.report.read")
def approvals_csv(
    db: Db,
    actor: CurrentActor,
    q: str = "",
    branch: str = "",
    kind: str = "",
    supervisor: str = "",
    start: str = "",
    end: str = "",
) -> Response:
    rows, _ = approvals.log(
        db, actor, _log_filters(q, branch, kind, supervisor, start, end), limit=5000
    )
    return Response(
        approvals.csv_bytes(rows),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="pos-approvals.csv"'},
    )
