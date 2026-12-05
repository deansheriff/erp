"""Point of sale selling routes (ADR 0037, stage 15b): tills and shifts, the till, its
catalogue and sales (JSON for the till's script), customers at the till, the finished
sale with its receipt, the blind count, the supervisor's review, and the sales pages."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from app.authz.declarations import requires, requires_login, screen
from app.core import clock
from app.core.db import get_db
from app.core.errors import Conflict, NotFound, PermissionDenied, ValidationFailed
from app.identity.schemas import Actor
from app.modules.finance import service as finance
from app.modules.pos import catalogue, common, receipts, selling, setup
from app.modules.pos.models import DENOMINATIONS, Register
from app.modules.pos.selling import LineInput, PaymentInput, SaleFilters, SaleInput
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
def home(request: Request, db: Db, actor: CurrentActor, notice: str = "") -> HTMLResponse:
    if not (common.can(db, actor, selling.SELL) or common.can(db, actor, selling.REPORTS)):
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
        "csrf": actor.csrf_token,
        "page_title": f"{register.code} till",
    }


@router.get("/pos/till/{register_id:uuid}", response_class=HTMLResponse)
@requires("pos.sale.create")
@screen("pos.till")
def till(request: Request, db: Db, actor: CurrentActor, register_id: uuid.UUID) -> Response:
    try:
        context = _till_context(db, actor, register_id)
    except Conflict:
        return _see_other("/pos")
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
                }
                for p in products
            ],
            "vat_rate": f"{rate:f}" if (rate := finance.vat_rate_on(db, clock.today())) else "0",
            "tenders": [
                {"id": str(t.tender.id), "name": t.tender.name, "kind": t.tender.kind}
                for t in setup.tenders(db, active_only=True)
            ],
        }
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
            LineInput(str(x.get("product_id", "")), str(x.get("quantity", "")))
            for x in lines
            if isinstance(x, dict)
        ],
        payments=[
            PaymentInput(
                str(x.get("tender_id", "")), str(x.get("amount", "")), str(x.get("reference", ""))
            )
            for x in payments
            if isinstance(x, dict)
        ],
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
    context: dict[str, Any] = {
        "shell": _shell(db, actor, "Sales", view.sale.number),
        "view": view,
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
    request: Request, db: Db, actor: CurrentActor, sale_id: uuid.UUID, notice: str = ""
) -> HTMLResponse:
    return _render(
        request, "pos/sale.html", _sale_context(db, actor, sale_id, notice=NOTICES.get(notice))
    )
